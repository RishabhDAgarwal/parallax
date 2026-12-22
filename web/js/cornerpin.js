// cornerpin.js: reusable corner-pin (projection area) mapping for any web page.
//
// Warps one element (a canvas, video, image or div) so that its four corners land on four
// points of the projector image that you drag into place. Everything outside stays black.
// Perspective-correct (a true homography), so it works with a projector at an angle.
// No dependencies: copy this file into any project.
//
//   import { CornerPin } from './cornerpin.js';
//   const pin = new CornerPin(myCanvas, { storageKey: 'my-project' });
//   pin.onChange(() => { const { width, height } = pin.contentSize(); /* resize your renderer */ });
//
// Press M to edit:  drag the corner dots (or drag inside the area to move all of it),
//                   1-4 / Tab pick a corner, arrow keys nudge (Shift = x10),
//                   R full screen, Enter or M save, Esc cancel.
//
// Corners are stored as fractions of the screen ([x, y] in 0..1, order TL, TR, BR, BL), so the
// same numbers fit any project shown full screen on the same projector, as long as the
// projector and the surface have not moved.

const ORDER = ['TL', 'TR', 'BR', 'BL'];

/** Homography mapping the unit square (0,0),(1,0),(1,1),(0,1) onto quad q (pixels, TL TR BR BL). */
export function squareToQuad(q) {
  const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = q;
  const dx1 = x1 - x2, dx2 = x3 - x2, dx3 = x0 - x1 + x2 - x3;
  const dy1 = y1 - y2, dy2 = y3 - y2, dy3 = y0 - y1 + y2 - y3;
  let g = 0, h = 0;
  if (Math.abs(dx3) > 1e-9 || Math.abs(dy3) > 1e-9) {
    const den = dx1 * dy2 - dx2 * dy1;
    g = (dx3 * dy2 - dx2 * dy3) / den;
    h = (dx1 * dy3 - dx3 * dy1) / den;
  }
  return { a: x1 - x0 + g * x1, b: x3 - x0 + h * x3, c: x0, d: y1 - y0 + g * y1, e: y3 - y0 + h * y3, f: y0, g, h };
}

/** CSS matrix3d() that maps an element of size w x h (transform-origin 0 0) onto quad q. */
export function quadMatrix3d(q, w, h) {
  const H = squareToQuad(q);
  const m = [H.a / w, H.d / w, 0, H.g / w, H.b / h, H.e / h, 0, H.h / h, 0, 0, 1, 0, H.c, H.f, 0, 1];
  return `matrix3d(${m.map((v) => +v.toFixed(10)).join(',')})`;
}

/** True when quad q (TL TR BR BL) is convex, wound consistently and not too thin. */
export function isConvex(q, minArea = 400) {
  let sign = 0, area = 0;
  for (let i = 0; i < 4; i++) {
    const [ax, ay] = q[i], [bx, by] = q[(i + 1) % 4], [cx, cy] = q[(i + 2) % 4];
    const cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx);
    if (Math.abs(cross) < 1e-6) return false;
    const s = Math.sign(cross);
    if (sign && s !== sign) return false;
    sign = s;
    area += ax * by - bx * ay;
  }
  return Math.abs(area) / 2 >= minArea;
}

function insideConvex(q, x, y) {
  let sign = 0;
  for (let i = 0; i < 4; i++) {
    const [ax, ay] = q[i], [bx, by] = q[(i + 1) % 4];
    const s = Math.sign((bx - ax) * (y - ay) - (by - ay) * (x - ax));
    if (s === 0) continue;
    if (sign && s !== sign) return false;
    sign = s;
  }
  return true;
}

const FULL = () => [[0, 0], [1, 0], [1, 1], [0, 1]];
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function validCorners(c) {
  return Array.isArray(c) && c.length === 4 &&
    c.every((p) => Array.isArray(p) && p.length === 2 && p.every((v) => Number.isFinite(+v)));
}

export class CornerPin {
  /**
   * @param {HTMLElement} target  the element to warp (it is made position:fixed at the top left)
   * @param {object} opts
   *   storageKey  localStorage key suffix ('' or null = do not use localStorage)
   *   toggleKey   key that toggles edit mode (default 'm'; null = only through edit())
   *   aspect      fixed width/height of the content (e.g. 16/9); 0 = estimate from the corners
   *   onSave      fn(corners|null) called when an edit is saved
   */
  constructor(target, opts = {}) {
    this.el = target;
    this.opts = { storageKey: 'default', toggleKey: 'm', aspect: 0, onSave: null, ...opts };
    this.corners = null;            // null = full screen, no warp
    this.editing = false;
    this.sel = 0;
    this._listeners = [];
    this._drag = null;
    this._before = null;
    Object.assign(target.style, { position: 'fixed', left: '0px', top: '0px', transformOrigin: '0 0' });

    const stored = this._loadLocal();
    if (stored) this.corners = stored;
    this._buildUI();

    addEventListener('resize', () => this._apply());
    addEventListener('keydown', (e) => this._onKey(e), true);
    addEventListener('pointerdown', (e) => this._onDown(e), true);
    addEventListener('pointermove', (e) => this._onMove(e), true);
    addEventListener('pointerup', () => { this._drag = null; }, true);
    requestAnimationFrame(() => this._apply());
  }

  // ------------------------------------------------------------------ public API
  /** Register fn() to be called whenever the mapping or the content size changes. */
  onChange(fn) { this._listeners.push(fn); return this; }

  /** Current corners (copy) or null for full screen. */
  getCorners() { return this.corners ? this.corners.map((p) => [...p]) : null; }

  /** Set corners (TL TR BR BL, fractions of the screen) or null for full screen. */
  setCorners(c, { persist = false } = {}) {
    this.corners = validCorners(c) ? c.map((p) => [+p[0], +p[1]]) : null;
    if (persist) this._saveLocal();
    this._apply();
  }

  /** Width/height (CSS px) to render the content at: matches the mapped area's shape. */
  contentSize() {
    const W = innerWidth, H = innerHeight;
    if (!this.corners) return { width: W, height: H };
    const q = this._px();
    const d = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
    const top = d(q[0], q[1]), bot = d(q[3], q[2]), left = d(q[0], q[3]), right = d(q[1], q[2]);
    const aspect = this.opts.aspect > 0 ? this.opts.aspect : (top + bot) / Math.max(1, left + right);
    let w = Math.max(top, bot, Math.max(left, right) * aspect);   // about one content pixel per screen pixel
    w = clamp(w, 64, 4096);
    return { width: Math.round(w), height: Math.max(64, Math.round(w / aspect)) };
  }

  /** Enter (true), leave and save (false) or toggle (undefined) edit mode. */
  edit(on) {
    on = on === undefined ? !this.editing : !!on;
    if (on === this.editing) return;
    if (on) {
      this._before = this.getCorners();
      if (!this.corners) this.corners = FULL();
    } else {
      if (this.corners && this._isFull()) this.corners = null;   // untouched full screen = no warp
      this._saveLocal();
      this.opts.onSave?.(this.getCorners());
    }
    this.editing = on;
    this._apply();
  }

  /** Leave edit mode without saving. */
  cancel() {
    if (!this.editing) return;
    this.corners = this._before;
    this.editing = false;
    this._apply();
  }

  /** Back to full screen (still in edit mode if editing). */
  reset() {
    this.corners = this.editing ? FULL() : null;
    if (!this.editing) { this._saveLocal(); this.opts.onSave?.(null); }
    this._apply();
  }

  // ------------------------------------------------------------------ internals
  _isFull() {
    return this.corners.every((p, i) => Math.abs(p[0] - FULL()[i][0]) < 1e-4 && Math.abs(p[1] - FULL()[i][1]) < 1e-4);
  }

  _px() { return this.corners.map(([x, y]) => [x * innerWidth, y * innerHeight]); }

  _apply() {
    const { width, height } = this.contentSize();
    this.el.style.width = width + 'px';      // a WebGL renderer resizing itself in onChange gives the same values
    this.el.style.height = height + 'px';
    for (const fn of this._listeners) { try { fn(); } catch (e) { console.error('[cornerpin]', e); } }
    const tf = this.corners ? quadMatrix3d(this._px(), width, height) : 'none';
    this.el.style.transform = tf;

    const ui = this._ui;
    ui.root.style.display = this.editing ? 'block' : 'none';
    document.body.style.cursor = this.editing ? 'crosshair' : '';
    if (!this.editing) return;
    const g = ui.grid;
    if (g.width !== width || g.height !== height) { g.width = width; g.height = height; }
    Object.assign(g.style, { width: width + 'px', height: height + 'px', transform: tf });
    this._drawGrid(width, height);
    const q = this._px();
    ui.handles.forEach((h, i) => {
      h.style.left = q[i][0] + 'px';
      h.style.top = q[i][1] + 'px';
      h.classList.toggle('sel', i === this.sel);
    });
    const cx = (q[0][0] + q[1][0] + q[2][0] + q[3][0]) / 4, cy = (q[0][1] + q[1][1] + q[2][1] + q[3][1]) / 4;
    ui.help.style.left = clamp(cx, 220, innerWidth - 220) + 'px';
    ui.help.style.top = clamp(cy, 80, innerHeight - 80) + 'px';
    ui.size.textContent = `${width} x ${height}  ·  corner ${ORDER[this.sel]}`;
  }

  _drawGrid(w, h) {
    const ctx = this._ui.grid.getContext('2d');
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = 'rgba(0, 60, 80, 0.35)';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = 'rgba(120, 230, 255, 0.55)';
    ctx.lineWidth = 1;
    const n = 8;
    ctx.beginPath();
    for (let i = 1; i < n; i++) {
      ctx.moveTo((w * i) / n, 0); ctx.lineTo((w * i) / n, h);
      ctx.moveTo(0, (h * i) / n); ctx.lineTo(w, (h * i) / n);
    }
    ctx.stroke();
    ctx.strokeStyle = 'rgba(255, 210, 120, 0.7)';
    ctx.beginPath();
    ctx.moveTo(0, 0); ctx.lineTo(w, h); ctx.moveTo(w, 0); ctx.lineTo(0, h);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(w / 2, h / 2, Math.min(w, h) * 0.3, 0, Math.PI * 2);   // stays a circle when the mapping is right
    ctx.stroke();
    ctx.strokeStyle = '#7fe8ff';
    ctx.lineWidth = Math.max(3, Math.min(w, h) * 0.008);
    ctx.strokeRect(ctx.lineWidth / 2, ctx.lineWidth / 2, w - ctx.lineWidth, h - ctx.lineWidth);
  }

  _buildUI() {
    const css = document.createElement('style');
    css.textContent = `
      .cpin-root { position: fixed; inset: 0; z-index: 2147483000; display: none; pointer-events: none; }
      .cpin-grid { position: fixed; left: 0; top: 0; transform-origin: 0 0; }
      .cpin-h { position: fixed; width: 34px; height: 34px; margin: -17px 0 0 -17px; border-radius: 50%;
        border: 2px solid #7fe8ff; background: rgba(0, 40, 60, 0.6); color: #dff; box-sizing: border-box;
        font: bold 12px/30px system-ui, sans-serif; text-align: center; }
      .cpin-h.sel { border-color: #ffcf6e; background: rgba(90, 60, 0, 0.75); color: #fff; }
      .cpin-help { position: fixed; transform: translate(-50%, -50%); background: rgba(0, 0, 0, 0.8);
        color: #cfefff; font: 13px/1.5 system-ui, sans-serif; padding: 10px 14px; border-radius: 8px;
        border: 1px solid #2c5866; white-space: nowrap; text-align: center; }
      .cpin-help b { color: #fff; } .cpin-help .cpin-size { color: #ffcf6e; margin-top: 4px; }`;
    document.head.appendChild(css);
    const root = document.createElement('div');
    root.className = 'cpin-root';
    const grid = document.createElement('canvas');
    grid.className = 'cpin-grid';
    root.appendChild(grid);
    const handles = ORDER.map((name, i) => {
      const h = document.createElement('div');
      h.className = 'cpin-h';
      h.textContent = i + 1;
      h.title = name;
      root.appendChild(h);
      return h;
    });
    const help = document.createElement('div');
    help.className = 'cpin-help';
    help.innerHTML = '<b>Projection area</b>: drag the 4 dots onto the corners of your surface<br>' +
      'drag inside to move it all · 1-4 / Tab pick a corner · arrows nudge (Shift x10)<br>' +
      '<b>R</b> full screen · <b>Enter</b> or <b>M</b> save · <b>Esc</b> cancel<div class="cpin-size"></div>';
    root.appendChild(help);
    document.body.appendChild(root);
    this._ui = { root, grid, handles, help, size: help.querySelector('.cpin-size') };
  }

  _try(next) {
    const q = next.map(([x, y]) => [x * innerWidth, y * innerHeight]);
    if (!isConvex(q)) return false;
    this.corners = next;
    this._apply();
    return true;
  }

  _onKey(e) {
    if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    const k = e.key.toLowerCase();
    const tk = this.opts.toggleKey;
    if (!this.editing) {
      if (tk && k === tk && !e.ctrlKey && !e.altKey && !e.metaKey) { this.edit(true); e.preventDefault(); e.stopImmediatePropagation(); }
      return;
    }
    let handled = true;
    if (k === 'enter' || (tk && k === tk)) this.edit(false);
    else if (k === 'escape') this.cancel();
    else if (k === 'r') this.reset();
    else if (k === 'tab') this.sel = (this.sel + (e.shiftKey ? 3 : 1)) % 4, this._apply();
    else if (k >= '1' && k <= '4') this.sel = +k - 1, this._apply();
    else if (k.startsWith('arrow')) {
      const step = e.shiftKey ? 10 : 1;
      const dx = k === 'arrowleft' ? -step : k === 'arrowright' ? step : 0;
      const dy = k === 'arrowup' ? -step : k === 'arrowdown' ? step : 0;
      const next = this.getCorners();
      next[this.sel] = [clamp(next[this.sel][0] + dx / innerWidth, 0, 1), clamp(next[this.sel][1] + dy / innerHeight, 0, 1)];
      this._try(next);
    } else handled = !(k === 'f' || /^f\d+$/.test(k));   // swallow other keys while editing, but let F / F11 through
    if (handled) { e.preventDefault(); e.stopImmediatePropagation(); }
  }

  _onDown(e) {
    if (!this.editing || e.button !== 0) return;
    const q = this._px();
    let best = -1, bestD = 60;
    q.forEach(([x, y], i) => { const d = Math.hypot(e.clientX - x, e.clientY - y); if (d < bestD) { bestD = d; best = i; } });
    if (best >= 0) {
      this.sel = best;
      this._drag = { kind: 'corner', i: best, ox: e.clientX - q[best][0], oy: e.clientY - q[best][1] };
    } else if (insideConvex(q, e.clientX, e.clientY)) {
      this._drag = { kind: 'move', x: e.clientX, y: e.clientY, start: this.getCorners() };
    }
    this._apply();
    e.preventDefault();
    e.stopImmediatePropagation();
  }

  _onMove(e) {
    if (!this.editing || !this._drag) return;
    const d = this._drag;
    const next = this.getCorners();
    if (d.kind === 'corner') {
      next[d.i] = [clamp((e.clientX - d.ox) / innerWidth, 0, 1), clamp((e.clientY - d.oy) / innerHeight, 0, 1)];
    } else {
      let dx = (e.clientX - d.x) / innerWidth, dy = (e.clientY - d.y) / innerHeight;
      for (const [x, y] of d.start) { dx = clamp(dx, -x, 1 - x); dy = clamp(dy, -y, 1 - y); }
      d.start.forEach(([x, y], i) => { next[i] = [x + dx, y + dy]; });
    }
    this._try(next);
    e.preventDefault();
  }

  _loadLocal() {
    if (!this.opts.storageKey) return null;
    try {
      const c = JSON.parse(localStorage.getItem('cornerpin:' + this.opts.storageKey) || 'null');
      return validCorners(c) ? c : null;
    } catch { return null; }
  }

  _saveLocal() {
    if (!this.opts.storageKey) return;
    try {
      const k = 'cornerpin:' + this.opts.storageKey;
      if (this.corners) localStorage.setItem(k, JSON.stringify(this.corners));
      else localStorage.removeItem(k);
    } catch { /* storage blocked: the mapping still works for this session */ }
  }
}
