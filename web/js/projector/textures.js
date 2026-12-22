// Procedural 16x16 pixel-art texture atlas (original art, generated at start-up).
// A second "glint" atlas marks mineral pixels that sparkle when the torch hits them.
import * as THREE from 'three';

export const TILE = 16;
export const COLS = 8;
export const ATLAS = TILE * COLS; // 128 x 128

export const T = {
  STONE: 0, COBBLE: 1, MOSSY: 2, DIRT: 3, GRAVEL: 4, PLANKS: 5, LOG_SIDE: 6, LOG_TOP: 7,
  GOLD: 8, DIAMOND: 9, REDSTONE: 10, EMERALD: 11, AMETHYST: 12, DEEPSLATE: 13, LAPIS: 14,
  CHEST_FRONT: 15, CHEST_SIDE: 16, CHEST_TOP: 17,
};

export function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const clamp = (v) => Math.max(0, Math.min(255, v | 0));

class Painter {
  constructor(ctx, gctx, tile, rnd) {
    this.ctx = ctx; this.g = gctx; this.rnd = rnd;
    this.ox = (tile % COLS) * TILE; this.oy = Math.floor(tile / COLS) * TILE;
  }
  px(x, y, r, g, b) {
    this.ctx.fillStyle = `rgb(${clamp(r)},${clamp(g)},${clamp(b)})`;
    this.ctx.fillRect(this.ox + x, this.oy + y, 1, 1);
  }
  glint(x, y, r, g, b) {
    this.g.fillStyle = `rgb(${clamp(r)},${clamp(g)},${clamp(b)})`;
    this.g.fillRect(this.ox + x, this.oy + y, 1, 1);
  }
  each(fn) { for (let y = 0; y < TILE; y++) for (let x = 0; x < TILE; x++) fn(x, y); }
}

function stone(p, base = 122, spread = 22) {
  p.each((x, y) => {
    let v = base + (p.rnd() - 0.5) * spread;
    if (p.rnd() < 0.1) v -= 28;
    if (p.rnd() < 0.05) v += 18;
    p.px(x, y, v, v, v + 3);
  });
}

function voronoiCells(p, n) {
  const pts = Array.from({ length: n }, () => [p.rnd() * TILE, p.rnd() * TILE, 0.75 + p.rnd() * 0.4]);
  return (x, y) => {
    let d1 = 1e9, d2 = 1e9, idx = 0;
    for (let i = 0; i < pts.length; i++) {
      for (const ox of [-TILE, 0, TILE]) for (const oy of [-TILE, 0, TILE]) {
        const dx = x + 0.5 - (pts[i][0] + ox), dy = y + 0.5 - (pts[i][1] + oy);
        const d = dx * dx + dy * dy;
        if (d < d1) { d2 = d1; d1 = d; idx = i; } else if (d < d2) d2 = d;
      }
    }
    return { edge: Math.sqrt(d2) - Math.sqrt(d1) < 1.1, shade: pts[idx][2] };
  };
}

function cobble(p, moss = false) {
  const cell = voronoiCells(p, 7);
  p.each((x, y) => {
    const c = cell(x, y);
    let v = c.edge ? 58 + p.rnd() * 14 : 128 * c.shade + (p.rnd() - 0.5) * 18;
    let r = v, g = v, b = v + 2;
    if (moss && (p.rnd() < 0.35 || (c.edge && p.rnd() < 0.7))) {
      r = 62 + p.rnd() * 25; g = 98 + p.rnd() * 35; b = 44 + p.rnd() * 15;
    }
    p.px(x, y, r, g, b);
  });
}

function dirt(p) {
  p.each((x, y) => {
    const k = (p.rnd() - 0.5) * 26 - (p.rnd() < 0.12 ? 22 : 0);
    p.px(x, y, 122 + k, 86 + k * 0.8, 58 + k * 0.6);
  });
}

function gravel(p) {
  const pal = [[132, 126, 122], [98, 94, 92], [150, 142, 134], [112, 102, 94], [80, 78, 80]];
  p.each((x, y) => {
    const c = pal[Math.floor(p.rnd() * pal.length)];
    const k = (p.rnd() - 0.5) * 10;
    p.px(x, y, c[0] + k, c[1] + k, c[2] + k);
  });
}

function planks(p, r0 = 162, g0 = 122, b0 = 72) {
  const rowShade = [0, -10, 6, -4];
  const joints = [3 + (p.rnd() * 10 | 0), 1 + (p.rnd() * 12 | 0), 5 + (p.rnd() * 8 | 0), 2 + (p.rnd() * 11 | 0)];
  p.each((x, y) => {
    const row = y >> 2;
    let k = rowShade[row] + (p.rnd() - 0.5) * 12;
    if (p.rnd() < 0.08) k -= 18;
    if ((y & 3) === 3 || x === joints[row]) { p.px(x, y, 92, 66, 40); return; }
    p.px(x, y, r0 + k, g0 + k * 0.8, b0 + k * 0.5);
  });
}

function logSide(p) {
  p.each((x, y) => {
    const stripe = (x % 4 === 0 || (x + (y >> 3)) % 7 === 0) ? -22 : 0;
    const k = stripe + (p.rnd() - 0.5) * 14;
    p.px(x, y, 98 + k, 72 + k * 0.8, 46 + k * 0.6);
  });
}

function logTop(p) {
  p.each((x, y) => {
    const d = Math.max(Math.abs(x - 7.5), Math.abs(y - 7.5));
    if (d > 6.5) { p.px(x, y, 92, 68, 42); return; }
    const ring = Math.floor(Math.hypot(x - 7.5, y - 7.5)) % 3 === 0 ? -26 : 0;
    const k = ring + (p.rnd() - 0.5) * 8;
    p.px(x, y, 170 + k, 134 + k, 84 + k * 0.6);
  });
}

function ore(p, col, glint, clusters = 5, base = 120) {
  stone(p, base);
  for (let c = 0; c < clusters; c++) {
    const cx = 2 + (p.rnd() * 12 | 0), cy = 2 + (p.rnd() * 12 | 0);
    const n = 2 + (p.rnd() * 3 | 0);
    for (let i = 0; i < n; i++) {
      const x = Math.min(15, Math.max(0, cx + ((p.rnd() * 3) | 0) - 1));
      const y = Math.min(15, Math.max(0, cy + ((p.rnd() * 3) | 0) - 1));
      const k = (p.rnd() - 0.3) * 40;
      p.px(x, y, col[0] + k, col[1] + k, col[2] + k);
      p.glint(x, y, glint[0], glint[1], glint[2]);
    }
  }
}

function amethyst(p) {
  p.each((x, y) => {
    const facet = ((x + y) >> 2) % 3;
    const k = facet * 18 + (p.rnd() - 0.5) * 20;
    p.px(x, y, 112 + k, 70 + k * 0.6, 170 + k);
    if (p.rnd() < 0.12) { p.px(x, y, 215, 175, 255); p.glint(x, y, 190, 120, 255); }
  });
}

function deepslate(p) {
  p.each((x, y) => {
    let v = 66 + (p.rnd() - 0.5) * 14 + ((y % 5 === 0) ? -10 : 0);
    p.px(x, y, v, v, v + 6);
  });
}

function chestFront(p) {
  planks(p, 150, 98, 44);
  p.each((x, y) => {
    if (x === 0 || x === 15 || y === 0 || y === 15 || y === 5) p.px(x, y, 70, 45, 22);
  });
  for (let y = 4; y < 8; y++) for (let x = 7; x < 9; x++) { p.px(x, y, 200, 200, 210); p.glint(x, y, 255, 220, 140); }
}

function chestSide(p) {
  planks(p, 150, 98, 44);
  p.each((x, y) => { if (x === 0 || x === 15 || y === 0 || y === 15 || y === 5) p.px(x, y, 70, 45, 22); });
}

function chestTop(p) {
  planks(p, 156, 104, 48);
  p.each((x, y) => { if (x === 0 || x === 15 || y === 0 || y === 15) p.px(x, y, 70, 45, 22); });
}

export function buildAtlas(seed = 7) {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = ATLAS;
  const glintCanvas = document.createElement('canvas');
  glintCanvas.width = glintCanvas.height = ATLAS;
  const ctx = canvas.getContext('2d');
  const gctx = glintCanvas.getContext('2d');
  gctx.fillStyle = '#000'; gctx.fillRect(0, 0, ATLAS, ATLAS);
  const rnd = mulberry32(seed);
  const P = (tile) => new Painter(ctx, gctx, tile, rnd);
  stone(P(T.STONE));
  cobble(P(T.COBBLE));
  cobble(P(T.MOSSY), true);
  dirt(P(T.DIRT));
  gravel(P(T.GRAVEL));
  planks(P(T.PLANKS));
  logSide(P(T.LOG_SIDE));
  logTop(P(T.LOG_TOP));
  ore(P(T.GOLD), [236, 190, 60], [255, 200, 70]);
  ore(P(T.DIAMOND), [90, 225, 230], [120, 255, 255]);
  ore(P(T.REDSTONE), [210, 30, 30], [255, 60, 40]);
  ore(P(T.EMERALD), [40, 200, 90], [80, 255, 130], 4);
  amethyst(P(T.AMETHYST));
  deepslate(P(T.DEEPSLATE));
  ore(P(T.LAPIS), [40, 70, 200], [90, 130, 255], 5, 110);
  chestFront(P(T.CHEST_FRONT));
  chestSide(P(T.CHEST_SIDE));
  chestTop(P(T.CHEST_TOP));

  const mk = (c, srgb) => {
    const t = new THREE.CanvasTexture(c);
    t.magFilter = THREE.NearestFilter;
    t.minFilter = THREE.NearestFilter;
    t.generateMipmaps = false;
    if (srgb) t.colorSpace = THREE.SRGBColorSpace;
    return t;
  };
  return { map: mk(canvas, true), glint: mk(glintCanvas, true), canvas };
}

// UV rectangle [u0, v0, u1, v1] of a tile (texture flipY: v=1 is the top of the canvas)
export function tileUV(tile) {
  const c = tile % COLS, r = Math.floor(tile / COLS);
  const e = 0.02 / ATLAS;
  return [c * TILE / ATLAS + e, 1 - (r + 1) * TILE / ATLAS + e, (c + 1) * TILE / ATLAS - e, 1 - r * TILE / ATLAS - e];
}

// Small standalone texture for one tile (used by props such as chests).
export function tileTexture(atlas, tile) {
  const c = document.createElement('canvas');
  c.width = c.height = TILE;
  c.getContext('2d').drawImage(atlas.canvas, (tile % COLS) * TILE, Math.floor(tile / COLS) * TILE, TILE, TILE, 0, 0, TILE, TILE);
  const t = new THREE.CanvasTexture(c);
  t.magFilter = t.minFilter = THREE.NearestFilter;
  t.generateMipmaps = false;
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}
