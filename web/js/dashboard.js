// PARALLAX laptop dashboard: live telemetry, processing stages, charts, simulation and tuning.
import { Link } from './link.js';

const $ = (id) => document.getElementById(id);
const link = new Link('dashboard');
let cfg = null, schema = [], tel = null;
const buf = [];               // recent telemetry samples for the charts
const fired = [];             // gesture fire times (server clock)
const STATE_COL = { DORMANT: '#1d2026', ARMED: '#1c2a40', AWAKENING: '#3d2a0c', ACTIVE: '#173320', CLOSING: '#3a1a24' };

const getPath = (obj, path) => path.split('.').reduce((o, k) => (o == null ? o : o[k]), obj);
const fmt = (v, d = 3) => (typeof v === 'number' ? v.toFixed(d) : v === true ? 'yes' : v === false ? 'no' : v ?? '–');
const clock = (wall) => new Date(wall * 1000).toLocaleTimeString([], { hour12: false });

// ------------------------------------------------------------------ connection
link.on('open', () => { $('conn').textContent = 'online'; $('conn').className = 'good'; });
link.on('close', () => { $('conn').textContent = 'offline'; $('conn').className = 'bad'; });
link.on('hello', (m) => {
  cfg = m.config; schema = m.schema;
  buildFocus(m.stages);
  buildParams();
  renderHistory(m.history);
  $('events').innerHTML = '';
  m.events.forEach(addEvent);
  syncControls();
});
link.on('config', (m) => { cfg = m.config; syncParams(); syncControls(); });
link.on('notice', (m) => { $('notice').textContent = m.text; });
link.on('clients', (m) => { $('projCount').textContent = m.roles.projector || 0; });
link.on('event', (m) => {
  addEvent(m.event);
  renderHistory(m.history);
  if (m.event.name === 'activation_gesture_detected' || m.event.name === 'deactivation_gesture_detected') fired.push(m.event.t);
});
link.on('frame', (m) => {
  tel = m;
  buf.push({ t: m.t, x: m.led.x, y: m.led.y, det: m.led.detected, conf: m.led.confidence, g: m.gesture.confidence, state: m.state });
  while (buf.length && buf[0].t < m.t - 10) buf.shift();
});

// ------------------------------------------------------------------ streams
function buildFocus(stages) {
  const sel = $('focusSel');
  sel.innerHTML = stages.map(([k, label]) => `<option value="${k}">${label}</option>`).join('');
  sel.value = 'overlay';
  sel.onchange = () => { $('focus').src = `/stream/${sel.value}`; };
  $('mosaic').onclick = (e) => {
    const r = e.target.getBoundingClientRect();
    const c = Math.floor((e.clientX - r.left) / r.width * 3), row = Math.floor((e.clientY - r.top) / r.height * 3);
    const k = stages[row * 3 + c];
    if (k) { sel.value = k[0]; sel.onchange(); }
  };
}

// ------------------------------------------------------------------ parameters
const throttles = new Map();
function sendSet(path, value, now = false) {
  clearTimeout(throttles.get(path));
  if (now) { link.set(path, value); return; }
  throttles.set(path, setTimeout(() => link.set(path, value), 60));
}

function buildParams() {
  const root = $('params');
  root.innerHTML = '';
  const groups = {};
  for (const s of schema) (groups[s.group] ||= []).push(s);
  for (const [g, items] of Object.entries(groups)) {
    const det = document.createElement('details');
    det.innerHTML = `<summary>${g}</summary>`;
    for (const s of items) {
      const row = document.createElement('div');
      row.className = 'param';
      row.dataset.path = s.path;
      if (s.type === 'number') {
        row.innerHTML = `<span>${s.label}</span><input type="range" min="${s.min}" max="${s.max}" step="${s.step}"><output></output>`;
        const inp = row.querySelector('input'), out = row.querySelector('output');
        inp.oninput = () => { out.textContent = inp.value; sendSet(s.path, +inp.value); };
        inp.onchange = () => sendSet(s.path, +inp.value, true);
      } else if (s.type === 'bool') {
        row.innerHTML = `<span>${s.label}</span><input type="checkbox"><output></output>`;
        const inp = row.querySelector('input');
        inp.onchange = () => sendSet(s.path, inp.checked, true);
      } else {
        row.innerHTML = `<span>${s.label}</span><select>${s.options.map((o) => `<option>${o}</option>`).join('')}</select><output></output>`;
        const inp = row.querySelector('select');
        inp.onchange = () => sendSet(s.path, inp.value, true);
      }
      det.appendChild(row);
    }
    root.appendChild(det);
  }
  syncParams();
}

function syncParams() {
  if (!cfg) return;
  for (const row of document.querySelectorAll('.param')) {
    const v = getPath(cfg, row.dataset.path);
    const inp = row.querySelector('input, select');
    if (document.activeElement === inp) continue;
    if (inp.type === 'checkbox') inp.checked = !!v;
    else inp.value = v;
    const out = row.querySelector('output');
    if (out && inp.type === 'range') out.textContent = v;
  }
}

function syncControls() {
  if (!cfg) return;
  const a = $('awakenDur'), c = $('closeDur');
  if (document.activeElement !== a) a.value = cfg.fsm.awaken_duration;
  if (document.activeElement !== c) c.value = cfg.fsm.close_duration;
  $('awakenDurV').textContent = (+cfg.fsm.awaken_duration).toFixed(1);
  $('closeDurV').textContent = (+cfg.fsm.close_duration).toFixed(1);
  $('headSim').checked = cfg.head.simulate;
  $('headZ').value = cfg.head.sim_eye[2];
  $('headZV').textContent = (+cfg.head.sim_eye[2]).toFixed(2);
  if (document.activeElement !== $('srcInput')) $('srcInput').value = cfg.camera.source;
}

// ------------------------------------------------------------------ controls
document.querySelectorAll('[data-cmd]').forEach((b) => (b.onclick = () => link.cmd(b.dataset.cmd)));
document.querySelectorAll('[data-script]').forEach((b) => (b.onclick = () => link.cmd('sim', { action: 'script', name: b.dataset.script })));
document.querySelectorAll('[data-loss]').forEach((b) => (b.onclick = () => link.cmd('sim', { action: 'loss', seconds: +b.dataset.loss })));
document.querySelectorAll('[data-src]').forEach((b) => (b.onclick = () => link.cmd('set_source', { source: b.dataset.src })));
$('srcApply').onclick = () => link.cmd('set_source', { source: $('srcInput').value.trim() || 'synthetic' });
$('simLed').onclick = () => link.cmd('sim', { action: 'led', on: !(tel && tel.sim.led) });
$('simRefl').onclick = () => link.cmd('sim', { action: 'reflection', on: !(tel && tel.sim.reflection) });
$('simHot').onclick = () => link.cmd('sim', { action: 'hot_pixels', on: !(tel && tel.sim.hot_pixels) });
$('simSize').oninput = (e) => link.cmd('sim', { action: 'size', scale: +e.target.value });
$('testCycle').onclick = () => link.cmd('test_cycle', { hold: 4 });
$('saveCfg').onclick = () => link.send({ type: 'save' });
$('areaEdit').onclick = () => link.send({ type: 'projector', action: 'edit' });
$('areaReset').onclick = () => link.send({ type: 'projector', action: 'reset' });
function syncArea() {
  const c = cfg && cfg.projector && cfg.projector.corners;
  $('areaMsg').textContent = c
    ? 'Mapped: ' + c.map((p, i) => `${['TL', 'TR', 'BR', 'BL'][i]} ${Math.round(p[0] * 100)}%,${Math.round(p[1] * 100)}%`).join('  ')
    : 'Full screen (no mapping).';
}
link.on('hello', syncArea);
link.on('config', syncArea);
$('awakenDur').oninput = (e) => { $('awakenDurV').textContent = (+e.target.value).toFixed(1); sendSet('fsm.awaken_duration', +e.target.value); };
$('closeDur').oninput = (e) => { $('closeDurV').textContent = (+e.target.value).toFixed(1); sendSet('fsm.close_duration', +e.target.value); };
$('headSim').onchange = (e) => sendSet('head.simulate', e.target.checked, true);
$('headZ').oninput = (e) => {
  $('headZV').textContent = (+e.target.value).toFixed(2);
  if (cfg) sendSet('head.sim_eye', [cfg.head.sim_eye[0], cfg.head.sim_eye[1], +e.target.value]);
};

function pad(canvas, onMove) {
  let down = false, lastSend = 0;
  const handle = (e) => {
    const r = canvas.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
    const y = Math.max(0, Math.min(1, (e.clientY - r.top) / r.height));
    const now = performance.now();
    if (now - lastSend > 33 || e.type === 'pointerup') { lastSend = now; onMove(x, y); }
  };
  canvas.addEventListener('pointerdown', (e) => { down = true; canvas.setPointerCapture(e.pointerId); handle(e); });
  canvas.addEventListener('pointermove', (e) => down && handle(e));
  canvas.addEventListener('pointerup', (e) => { if (down) handle(e); down = false; });
}
pad($('ledPad'), (x, y) => link.cmd('sim', { action: 'move', x, y }));
pad($('headPad'), (x, y) => {
  if (!cfg) return;
  const eye = [(x - 0.5) * 3.0, (0.5 - y) * 2.0, cfg.head.sim_eye[2]];
  cfg.head.sim_eye = eye;
  sendSet('head.sim_eye', eye);
});

// ------------------------------------------------------------------ logs
function addEvent(ev) {
  const li = document.createElement('li');
  const data = ev.data && Object.keys(ev.data).length ? JSON.stringify(ev.data) : '';
  li.innerHTML = `<span class="t">${clock(ev.wall)}</span>${ev.name} <span class="t">${data}</span>`;
  const ol = $('events');
  ol.prepend(li);
  while (ol.children.length > 60) ol.lastChild.remove();
}

function renderHistory(h) {
  $('history').innerHTML = (h || []).slice().reverse().slice(0, 30)
    .map((e) => `<li><span class="t">${e.t.toFixed(1)}</span>${e.from} → <b>${e.to}</b> <span class="t">${e.reason}</span></li>`).join('');
}

// ------------------------------------------------------------------ tables
function table(id, rows) {
  $(id).innerHTML = rows.map(([k, v, cls]) => `<tr><td>${k}</td><td class="${cls || ''}">${v}</td></tr>`).join('');
}

function updatePanels() {
  if (!tel) return;
  const st = $('state');
  st.textContent = tel.state;
  st.className = 'state ' + tel.state;
  $('stateTime').textContent = `${tel.elapsed.toFixed(1)} s${tel.duration ? ' / ' + tel.duration.toFixed(1) : ''}`;
  $('camFps').textContent = tel.camera.fps.toFixed(0);
  $('procMs').textContent = tel.perf.proc_ms.toFixed(1);
  $('renderFps').textContent = tel.perf.render && tel.perf.render.fps != null ? tel.perf.render.fps : '–';

  const g = tel.gesture, m = g.metrics, f = new Set(m.failed);
  $('gConfBar').style.width = `${Math.round(g.confidence * 100)}%`;
  $('gConf').textContent = g.confidence.toFixed(2);
  const gc = cfg ? cfg.gesture : {};
  const cls = (name) => (m.ok ? 'ok' : f.has(name) ? 'fail' : '');
  table('gTable', [
    ['upward displacement', `${fmt(m.displacement, 2)} / ${fmt(gc.min_displacement, 2)}`, cls('displacement')],
    ['duration', `${fmt(m.duration, 2)} s  [${gc.min_duration}–${gc.max_duration}]`, cls('duration')],
    ['final hold', `${fmt(m.hold, 2)} / ${gc.hold_s} s`, cls('hold')],
    ['straightness', `${fmt(m.straightness, 2)} ≥ ${gc.min_straightness}`, cls('straightness')],
    ['lateral ratio', `${fmt(m.lateral, 2)} ≤ ${gc.max_lateral_ratio}`, cls('lateral')],
    ['tracked ratio', `${fmt(m.tracked, 2)} ≥ ${gc.min_tracked_ratio}`, cls('tracking')],
    ['mean LED confidence', fmt(m.mean_conf, 2), cls('confidence')],
    ['speed', `${fmt(m.speed, 2)} h/s`],
    ['cooldown left', `${fmt(g.cooldown, 1)} s`, g.cooldown > 0 ? 'fail' : ''],
  ]);
  $('gFailed').textContent = m.failed.length ? 'failing: ' + m.failed.join(', ') : 'all criteria met';

  const l = tel.led;
  table('ledTable', [
    ['detected', fmt(l.detected), l.detected ? 'ok' : 'fail'], ['tracking', fmt(l.tracking)],
    ['position', `${fmt(l.x)}, ${fmt(l.y)}`], ['velocity', `${fmt(l.vx, 2)}, ${fmt(l.vy, 2)}`],
    ['confidence', fmt(l.confidence, 2)], ['area / circ.', `${l.area} / ${fmt(l.circularity, 2)}`],
    ['colour support', fmt(l.support, 2)], ['components', l.components], ['candidates', l.candidates],
    ['static lights', l.static_points], ['profile', tel.profile], ['torch u,v', `${fmt(tel.torch.u, 2)}, ${fmt(tel.torch.v, 2)}`],
  ]);

  const h = tel.head;
  $('hConfBar').style.width = `${Math.round(h.confidence * 100)}%`;
  $('hConf').textContent = h.confidence.toFixed(2);
  table('headTable', [
    ['valid', fmt(h.valid), h.valid ? 'ok' : ''], ['eye (m)', h.eye.map((v) => v.toFixed(2)).join(', ')],
    ['score', fmt(h.score, 2)], ['faces', h.faces], ['detect rate', fmt(h.rate, 2)],
    ['face light / contrast', `${h.face_brightness.toFixed(0)} / ${h.face_contrast.toFixed(0)}`],
    ['frame light', h.frame_brightness.toFixed(0)], ['simulated', fmt(h.simulated)],
  ]);
  $('headWarn').textContent = (h.warnings || []).join(' · ');

  const c = tel.calib;
  $('calibMsg').textContent = c.active ? `Step ${c.step + 1}/4 – ${c.message} (auto-captures after holding still 1.2 s)`
    : (c.message || (cfg && cfg.torch.homography ? 'Calibrated (homography active).' : 'Using input rectangle (no homography).'));
  const cam = tel.camera;
  $('camStatus').textContent = `${cam.ok ? 'connected' : 'NOT CONNECTED'} · ${cam.source} · ${cam.status}` +
    (cam.props && cam.props.applied ? ' · exposure profile applied' : '');
  $('simLed').classList.toggle('on', tel.sim.led);
  $('simRefl').classList.toggle('on', tel.sim.reflection);
  $('simHot').classList.toggle('on', tel.sim.hot_pixels);
}

// ------------------------------------------------------------------ charts
function drawTraj() {
  const cv = $('traj'), ctx = cv.getContext('2d');
  const W = cv.width, H = cv.height;
  ctx.fillStyle = '#0a0b0d'; ctx.fillRect(0, 0, W, H);
  const fw = Math.min(W, H * 4 / 3), fh = fw * 3 / 4, ox = (W - fw) / 2, oy = (H - fh) / 2;
  ctx.strokeStyle = '#2a2f37'; ctx.strokeRect(ox, oy, fw, fh);
  ctx.strokeStyle = '#1c2026';
  for (let i = 1; i < 4; i++) {
    ctx.beginPath(); ctx.moveTo(ox + fw * i / 4, oy); ctx.lineTo(ox + fw * i / 4, oy + fh); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(ox, oy + fh * i / 4); ctx.lineTo(ox + fw, oy + fh * i / 4); ctx.stroke();
  }
  if (cfg && !cfg.torch.homography) {          // torch input rectangle
    const [x0, y0, x1, y1] = cfg.torch.input_rect;
    ctx.setLineDash([4, 4]); ctx.strokeStyle = '#4a3a20';
    ctx.strokeRect(ox + x0 * fw, oy + y0 * fh, (x1 - x0) * fw, (y1 - y0) * fh);
    ctx.setLineDash([]);
  }
  if (!buf.length) return;
  const tEnd = buf[buf.length - 1].t;
  let prev = null;
  for (const s of buf) {
    if (s.t < tEnd - 4) continue;
    const a = 1 - (tEnd - s.t) / 4;
    const px = ox + s.x * fw, py = oy + s.y * fh;
    if (prev && s.det && prev.det) {
      ctx.strokeStyle = `rgba(95,211,255,${a})`; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(prev.px, prev.py); ctx.lineTo(px, py); ctx.stroke();
    }
    prev = { px, py, det: s.det };
  }
  const last = buf[buf.length - 1];
  ctx.fillStyle = last.det ? '#5ad17a' : '#ff6b6b';
  ctx.beginPath(); ctx.arc(ox + last.x * fw, oy + last.y * fh, 6, 0, Math.PI * 2); ctx.fill();
  if (tel && tel.sim.led) {
    ctx.strokeStyle = '#b07cff'; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(ox + tel.sim.x * fw, oy + tel.sim.y * fh, 9, 0, Math.PI * 2); ctx.stroke();
  }
}

function drawDisp() {
  const cv = $('disp'), ctx = cv.getContext('2d');
  const W = cv.width, H = cv.height, span = 8;
  ctx.fillStyle = '#0a0b0d'; ctx.fillRect(0, 0, W, H);
  if (!buf.length) return;
  const tEnd = buf[buf.length - 1].t;
  const X = (t) => W - (tEnd - t) / span * W;
  for (let i = 0; i < buf.length; i++) {           // state bands
    const s = buf[i], n = buf[i + 1];
    if (s.t < tEnd - span) continue;
    ctx.fillStyle = STATE_COL[s.state] || '#111';
    ctx.fillRect(X(s.t), 0, Math.max(1, X(n ? n.t : tEnd) - X(s.t) + 1), H);
  }
  ctx.strokeStyle = '#ffffff10';
  for (let i = 1; i < 5; i++) { ctx.beginPath(); ctx.moveTo(0, H * i / 5); ctx.lineTo(W, H * i / 5); ctx.stroke(); }
  const line = (key, color, map) => {
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.beginPath();
    let pen = false;
    for (const s of buf) {
      if (s.t < tEnd - span) continue;
      const v = map(s);
      if (v == null) { pen = false; continue; }
      const px = X(s.t), py = H - v * H;
      if (pen) ctx.lineTo(px, py); else ctx.moveTo(px, py);
      pen = true;
    }
    ctx.stroke();
  };
  line('y', '#5fd3ff', (s) => (s.det ? 1 - s.y : null));       // height (1 = top of frame)
  line('g', '#ffb14a', (s) => s.g);
  for (const t of fired) {
    if (t < tEnd - span) continue;
    ctx.strokeStyle = '#5ad17a'; ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.moveTo(X(t), 0); ctx.lineTo(X(t), H); ctx.stroke(); ctx.setLineDash([]);
  }
  ctx.fillStyle = '#7d8590'; ctx.font = '11px system-ui';
  ctx.fillText('height (1 − y)', 6, 13);
  ctx.fillStyle = '#ffb14a'; ctx.fillText('gesture confidence', 90, 13);
  if (cfg) { ctx.fillStyle = '#7d8590'; ctx.fillText(`min Δ ${cfg.gesture.min_displacement}`, W - 70, 13); }
}

function drawPads() {
  const lp = $('ledPad'), c1 = lp.getContext('2d');
  c1.fillStyle = '#07080a'; c1.fillRect(0, 0, lp.width, lp.height);
  c1.strokeStyle = '#1c2026';
  c1.strokeRect(0.5, 0.5, lp.width - 1, lp.height - 1);
  if (tel) {
    if (tel.sim.led) {
      c1.fillStyle = tel.sim.occluded ? '#444' : '#5fd3ff';
      c1.beginPath(); c1.arc(tel.sim.x * lp.width, tel.sim.y * lp.height, 7, 0, Math.PI * 2); c1.fill();
    }
    if (tel.led.tracking) {
      c1.strokeStyle = '#5ad17a'; c1.lineWidth = 2;
      const x = tel.led.x * lp.width, y = tel.led.y * lp.height;
      c1.beginPath(); c1.moveTo(x - 9, y); c1.lineTo(x + 9, y); c1.moveTo(x, y - 9); c1.lineTo(x, y + 9); c1.stroke();
    }
  }
  c1.fillStyle = '#59616c'; c1.font = '10px system-ui';
  c1.fillText('drag = move simulated LED', 6, lp.height - 6);

  const hp = $('headPad'), c2 = hp.getContext('2d');
  c2.fillStyle = '#07080a'; c2.fillRect(0, 0, hp.width, hp.height);
  c2.strokeStyle = '#1c2026'; c2.strokeRect(0.5, 0.5, hp.width - 1, hp.height - 1);
  c2.strokeStyle = '#2a2f37';
  c2.strokeRect(hp.width * (0.5 - 1 / 3), hp.height * (0.5 - 0.28), hp.width * 2 / 3, hp.height * 0.56);
  const toPad = (e) => [(e[0] / 3.0 + 0.5) * hp.width, (0.5 - e[1] / 2.0) * hp.height];
  if (cfg) {
    const [x, y] = toPad(cfg.head.sim_eye);
    c2.fillStyle = cfg.head.simulate ? '#b07cff' : '#3a3050';
    c2.beginPath(); c2.arc(x, y, 6, 0, Math.PI * 2); c2.fill();
  }
  if (tel && tel.head.valid && !tel.head.simulated) {
    const [x, y] = toPad(tel.head.eye);
    c2.strokeStyle = '#5ad17a'; c2.beginPath(); c2.arc(x, y, 8, 0, Math.PI * 2); c2.stroke();
  }
  c2.fillStyle = '#59616c'; c2.font = '10px system-ui';
  c2.fillText('box = projected image (front view)', 6, hp.height - 6);
}

let lastPanel = 0;
function loop(now) {
  requestAnimationFrame(loop);
  if (now - lastPanel > 100) { lastPanel = now; updatePanels(); }
  drawTraj();
  drawDisp();
  drawPads();
}
requestAnimationFrame(loop);
