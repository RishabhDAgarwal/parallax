// Procedural voxel cave: carving, face-culled mesh with per-vertex ambient occlusion,
// voxel DDA raycasting, and props (mine supports, chests, crystals, water).
//
// World units are metres. The projected image is the plane z = 0 (centre at the origin),
// the viewer stands at z > 0 and the cave extends behind the wall (z < 0).
import * as THREE from 'three';
import { T, tileUV, tileTexture, mulberry32 } from './textures.js';

export const B = 0.25;                 // block size (m)
export const NX = 56, NY = 28, NZ = 60;
export const X0 = -NX * B / 2, Y0 = -2.5, Z0 = -NZ * B;

export const AIR = 0, STONE = 1, COBBLE = 2, MOSSY = 3, DIRT = 4, GRAVEL = 5, PLANKS = 6, LOG = 7,
  GOLD = 8, DIAMOND = 9, REDSTONE = 10, EMERALD = 11, AMETHYST = 12, DEEPSLATE = 13, LAPIS = 14;

const BLOCK_TILE = {
  [STONE]: T.STONE, [COBBLE]: T.COBBLE, [MOSSY]: T.MOSSY, [DIRT]: T.DIRT, [GRAVEL]: T.GRAVEL,
  [PLANKS]: T.PLANKS, [LOG]: T.LOG_SIDE, [GOLD]: T.GOLD, [DIAMOND]: T.DIAMOND, [REDSTONE]: T.REDSTONE,
  [EMERALD]: T.EMERALD, [AMETHYST]: T.AMETHYST, [DEEPSLATE]: T.DEEPSLATE, [LAPIS]: T.LAPIS,
};

// ------------------------------------------------------------------ noise
function makeNoise(seed) {
  const rnd = mulberry32(seed);
  const perm = new Uint8Array(512);
  const p = Array.from({ length: 256 }, (_, i) => i);
  for (let i = 255; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [p[i], p[j]] = [p[j], p[i]]; }
  for (let i = 0; i < 512; i++) perm[i] = p[i & 255];
  const val = new Float32Array(256).map(() => rnd() * 2 - 1);
  const h = (i, j, k) => val[perm[(perm[(perm[i & 255] + j) & 255] + k) & 255]];
  const fade = (t) => t * t * (3 - 2 * t);
  const lerp = (a, b, t) => a + (b - a) * t;
  function n3(x, y, z) {
    const xi = Math.floor(x), yi = Math.floor(y), zi = Math.floor(z);
    const u = fade(x - xi), v = fade(y - yi), w = fade(z - zi);
    return lerp(
      lerp(lerp(h(xi, yi, zi), h(xi + 1, yi, zi), u), lerp(h(xi, yi + 1, zi), h(xi + 1, yi + 1, zi), u), v),
      lerp(lerp(h(xi, yi, zi + 1), h(xi + 1, yi, zi + 1), u), lerp(h(xi, yi + 1, zi + 1), h(xi + 1, yi + 1, zi + 1), u), v),
      w);
  }
  function fbm(x, y, z, oct = 3) {
    let s = 0, a = 0.5, f = 1, norm = 0;
    for (let o = 0; o < oct; o++) { s += a * n3(x * f, y * f, z * f); norm += a; f *= 2.03; a *= 0.5; }
    return s / norm;
  }
  return { n3, fbm };
}

const sq = (v) => v * v;
const smooth01 = (t) => { t = Math.max(0, Math.min(1, t)); return t * t * (3 - 2 * t); };

function segDist(px, py, pz, a, b) {
  const abx = b[0] - a[0], aby = b[1] - a[1], abz = b[2] - a[2];
  const apx = px - a[0], apy = py - a[1], apz = pz - a[2];
  const t = Math.max(0, Math.min(1, (apx * abx + apy * aby + apz * abz) / (abx * abx + aby * aby + abz * abz)));
  return Math.hypot(apx - abx * t, apy - aby * t, apz - abz * t);
}

// ------------------------------------------------------------------ layout
export const mainCx = (d) => 0.8 * Math.sin(d * 0.3) * smooth01((d - 1.5) / 4.5);
export const mainCy = (d) => 0.05 + 0.22 * Math.sin(d * 0.23 + 1.0);
const mainRx = (d) => Math.max(1.5, 3.1 - 0.1 * d + 0.35 * Math.sin(d * 0.55));
const mainRy = (d) => 1.75 + 0.25 * Math.sin(d * 0.4 + 2.0);
const FLOOR = -1.3;

export const LAYOUT = (() => {
  const back = [mainCx(11.5), 0.3, -11.5];
  return {
    back, backR: 2.7,
    pool: { x: back[0] + 0.9, z: -12.1, r: 1.15, level: -1.42 },
    caps: [
      { name: 'left', a: [-2.0, -0.65, -3.7], b: [-3.9, -0.65, -2.7], r: 0.95 },     // hidden treasure alcove
      { name: 'right', a: [2.2, -0.3, -4.3], b: [3.8, -0.15, -3.5], r: 0.85 },       // diamond alcove
      { name: 'chimney', a: [mainCx(6) + 0.4, 1.3, -6.0], b: [0.9, 3.4, -6.6], r: 0.72 }, // crystal chimney
      { name: 'deep', a: [back[0] - 0.8, -0.4, -12.6], b: [-1.6, -0.55, -15.2], r: 1.05 }, // tunnel into darkness
    ],
  };
})();

// ------------------------------------------------------------------ world
export class VoxelWorld {
  constructor(seed = 7) {
    this.seed = seed;
    this.noise = makeNoise(seed);
    this.rnd = mulberry32(seed + 11);
    this.grid = new Uint8Array(NX * NY * NZ).fill(STONE);
    this.generate();
  }

  idx(i, j, k) { return i + NX * (j + NY * k); }
  inside(i, j, k) { return i >= 0 && j >= 0 && k >= 0 && i < NX && j < NY && k < NZ; }
  get(i, j, k) { return this.inside(i, j, k) ? this.grid[this.idx(i, j, k)] : STONE; }
  set(i, j, k, v) { if (this.inside(i, j, k)) this.grid[this.idx(i, j, k)] = v; }
  solid(i, j, k) { return this.get(i, j, k) !== AIR; }
  iOf(x) { return Math.floor((x - X0) / B); }
  jOf(y) { return Math.floor((y - Y0) / B); }
  kOf(z) { return Math.floor((z - Z0) / B); }
  cx(i) { return X0 + (i + 0.5) * B; }
  cy(j) { return Y0 + (j + 0.5) * B; }
  cz(k) { return Z0 + (k + 0.5) * B; }

  floorAt(x, z) {
    const { pool } = LAYOUT;
    if (Math.hypot(x - pool.x, z - pool.z) < pool.r) return -1.85;
    return FLOOR + 0.1 * this.noise.fbm(x * 0.7, 3.3, z * 0.7);
  }

  isAir(x, y, z) {
    const d = -z;
    if (y < this.floorAt(x, z)) return false;
    const n = this.noise.fbm(x * 0.55, y * 0.55, z * 0.55);
    if (d <= 13.0) {
      const e = sq((x - mainCx(d)) / mainRx(d)) + sq((y - mainCy(d)) / mainRy(d)) + n * 0.38;
      if (e < 1) return true;
    }
    const { back, backR, caps } = LAYOUT;
    if (Math.hypot(x - back[0], (y - back[1]) * 1.25, z - back[2]) / backR + n * 0.2 < 1) return true;
    for (const c of caps) if (segDist(x, y, z, c.a, c.b) / c.r + n * 0.25 < 1) return true;
    return false;
  }

  generate() {
    for (let k = 0; k < NZ; k++) for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) {
      if (this.isAir(this.cx(i), this.cy(j), this.cz(k))) this.grid[this.idx(i, j, k)] = AIR;
    }
    this.materials();
    this.walkway();
    this.supports();
  }

  firstAirUp(i, k, j0 = 0) {
    for (let j = j0; j < NY; j++) if (!this.solid(i, j, k)) return j;
    return -1;
  }

  // Mine-shaft supports: two log posts and a plank beam across the tunnel.
  supports() {
    for (const d of [2.4, 5.8, 9.2]) {
      const k = this.kOf(-d), ic = this.iOf(mainCx(d));
      const jF = this.firstAirUp(ic, k);
      if (jF < 0) continue;
      const jProbe = jF + 2;
      let iL = ic, iR = ic;
      while (iL > 0 && !this.solid(iL - 1, jProbe, k)) iL--;
      while (iR < NX - 1 && !this.solid(iR + 1, jProbe, k)) iR++;
      const pL = iL + 1, pR = iR - 1;
      if (pR - pL < 5 || pR - pL > 24) continue;
      const ceilOf = (i) => { const j0 = this.firstAirUp(i, k); let j = j0; while (j < NY && !this.solid(i, j, k)) j++; return [j0, j]; };
      const [fL, cL] = ceilOf(pL), [fR, cR] = ceilOf(pR);
      const top = Math.min(cL, cR) - 2;
      if (top - Math.max(fL, fR) < 4) continue;
      for (let j = fL; j <= top; j++) this.set(pL, j, k, LOG);
      for (let j = fR; j <= top; j++) this.set(pR, j, k, LOG);
      for (let i = pL; i <= pR; i++) if (!this.solid(i, top + 1, k)) this.set(i, top + 1, k, PLANKS);
    }
  }

  walkway() {
    for (let d = 0.3; d < 8.6; d += B) {
      const k = this.kOf(-d), cx = mainCx(d);
      for (let x = cx - 0.5; x <= cx + 0.5; x += B) {
        const i = this.iOf(x), j = this.firstAirUp(i, k);
        if (j > 0) this.set(i, j - 1, k, PLANKS);
      }
    }
  }

  zone(x, y, z) {
    for (const c of LAYOUT.caps) if (segDist(x, y, z, c.a, c.b) < c.r + 0.6) return c.name;
    const b = LAYOUT.back;
    if (Math.hypot(x - b[0], y - b[1], z - b[2]) < LAYOUT.backR + 0.6) return 'back';
    return '';
  }

  materials() {
    const N = this.noise, out = new Uint8Array(this.grid);
    const { pool } = LAYOUT;
    for (let k = 0; k < NZ; k++) for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) {
      if (this.grid[this.idx(i, j, k)] === AIR) continue;
      const exposed = !this.solid(i + 1, j, k) || !this.solid(i - 1, j, k) || !this.solid(i, j + 1, k) ||
        !this.solid(i, j - 1, k) || !this.solid(i, j, k + 1) || !this.solid(i, j, k - 1);
      if (!exposed) continue;
      const x = this.cx(i), y = this.cy(j), z = this.cz(k);
      const n1 = N.fbm(x * 0.9 + 31, y * 0.9, z * 0.9), n2 = N.fbm(x * 0.5, y * 0.5 + 17, z * 0.5);
      let m = STONE;
      const floorTop = !this.solid(i, j + 1, k) && y < -0.9;
      const nearPool = Math.hypot(x - pool.x, z - pool.z) < pool.r + 1.2 && y < -0.6;
      if (floorTop) {
        m = n1 > 0.22 ? GRAVEL : n1 < -0.28 ? DIRT : (this.rnd() < 0.3 ? COBBLE : STONE);
        if (nearPool) m = this.rnd() < 0.6 ? MOSSY : GRAVEL;
      } else {
        m = (y < -0.5 && n2 > 0.05) ? DEEPSLATE : STONE;
        if (n1 > 0.33) m = COBBLE;
        if (nearPool && this.rnd() < 0.55) m = MOSSY;
        const o = N.fbm(x * 1.9 + 200, y * 1.9, z * 1.9);
        const zone = this.zone(x, y, z);
        const q = N.fbm(x * 0.35 + 500, y * 0.35, z * 0.35);
        if (zone === 'left' && o > 0.12) m = GOLD;
        else if (zone === 'right' && o > 0.08) m = DIAMOND;
        else if (zone === 'chimney' && o > -0.05) m = AMETHYST;
        else if (zone === 'back' && o > 0.3) m = q > 0 ? AMETHYST : EMERALD;
        else if (o > 0.4) m = q < -0.15 ? REDSTONE : q < 0.12 ? GOLD : q < 0.3 ? LAPIS : (y < 0.3 ? DIAMOND : GOLD);
      }
      out[this.idx(i, j, k)] = m;
    }
    this.grid = out;
  }

  // Surface point below (x, y, z): top face of the first solid block downward.
  surfaceBelow(x, y, z) {
    const i = this.iOf(x), k = this.kOf(z);
    for (let j = this.jOf(y); j >= 0; j--) if (this.solid(i, j, k)) return Y0 + (j + 1) * B;
    return FLOOR;
  }

  // Amanatides & Woo voxel traversal. dir must be normalised. Returns {dist, point, normal} or null.
  raycast(ox, oy, oz, dx, dy, dz, maxDist = 40) {
    const g = [(ox - X0) / B, (oy - Y0) / B, (oz - Z0) / B];
    const d = [dx, dy, dz], n = [NX, NY, NZ];
    let tmin = 0, tmax = maxDist / B;
    for (let a = 0; a < 3; a++) {
      if (Math.abs(d[a]) < 1e-9) {
        if (g[a] < 0 || g[a] > n[a]) return null;
      } else {
        let t1 = (0 - g[a]) / d[a], t2 = (n[a] - g[a]) / d[a];
        if (t1 > t2) [t1, t2] = [t2, t1];
        tmin = Math.max(tmin, t1); tmax = Math.min(tmax, t2);
      }
    }
    if (tmin > tmax) return null;
    let t = tmin + 1e-5;
    const p = [g[0] + d[0] * t, g[1] + d[1] * t, g[2] + d[2] * t];
    const c = p.map((v, a) => Math.min(n[a] - 1, Math.max(0, Math.floor(v))));
    const step = d.map((v) => (v > 0 ? 1 : -1));
    const tDelta = d.map((v) => (Math.abs(v) < 1e-9 ? 1e30 : Math.abs(1 / v)));
    const tMax = d.map((v, a) => (Math.abs(v) < 1e-9 ? 1e30 : t + (v > 0 ? c[a] + 1 - p[a] : p[a] - c[a]) * tDelta[a]));
    let axis = -1;
    for (let iter = 0; iter < 512; iter++) {
      if (this.grid[this.idx(c[0], c[1], c[2])] !== AIR) {
        const nrm = [0, 0, 0];
        if (axis >= 0) nrm[axis] = -step[axis];
        const dist = t * B;
        return { dist, point: new THREE.Vector3(ox + dx * dist, oy + dy * dist, oz + dz * dist), normal: new THREE.Vector3(...nrm) };
      }
      axis = tMax[0] < tMax[1] ? (tMax[0] < tMax[2] ? 0 : 2) : (tMax[1] < tMax[2] ? 1 : 2);
      t = tMax[axis];
      if (t > tmax) return null;
      c[axis] += step[axis];
      if (c[axis] < 0 || c[axis] >= n[axis]) return null;
      tMax[axis] += tDelta[axis];
    }
    return null;
  }
}

// ------------------------------------------------------------------ meshing
// Each face: normal, 4 corners (CCW from outside: BL, BR, TR, TL) of the unit cube.
const FACES = [
  { n: [1, 0, 0], c: [[1, 0, 1], [1, 0, 0], [1, 1, 0], [1, 1, 1]], shade: 0.9 },
  { n: [-1, 0, 0], c: [[0, 0, 0], [0, 0, 1], [0, 1, 1], [0, 1, 0]], shade: 0.9 },
  { n: [0, 1, 0], c: [[0, 1, 1], [1, 1, 1], [1, 1, 0], [0, 1, 0]], shade: 1.0 },
  { n: [0, -1, 0], c: [[0, 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1]], shade: 0.8 },
  { n: [0, 0, 1], c: [[0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], shade: 0.95 },
  { n: [0, 0, -1], c: [[1, 0, 0], [0, 0, 0], [0, 1, 0], [1, 1, 0]], shade: 0.95 },
];
const UVC = [[0, 0], [1, 0], [1, 1], [0, 1]];
const AO_LEVEL = [0.38, 0.6, 0.8, 1.0];

function faceTile(block, f) {
  if (block === LOG && (f === 2 || f === 3)) return T.LOG_TOP;
  return BLOCK_TILE[block] ?? T.STONE;
}

export function buildWorldMesh(world, atlas, material) {
  const pos = [], nrm = [], uv = [], col = [], idx = [];
  const hash = (i, j, k) => { let h = (i * 374761393 + j * 668265263 + k * 2147483647) | 0; h = (h ^ (h >>> 13)) * 1274126177; return ((h ^ (h >>> 16)) >>> 0) / 4294967296; };
  let v = 0;
  for (let k = 0; k < NZ; k++) for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) {
    const blk = world.grid[world.idx(i, j, k)];
    if (blk === AIR) continue;
    const tint = 0.86 + 0.14 * hash(i, j, k);
    for (let f = 0; f < 6; f++) {
      const F = FACES[f], N = F.n;
      const ni = i + N[0], nj = j + N[1], nk = k + N[2];
      if (!world.inside(ni, nj, nk) || world.grid[world.idx(ni, nj, nk)] !== AIR) continue;
      const tile = tileUV(faceTile(blk, f));
      const ao = [];
      for (let q = 0; q < 4; q++) {
        const c = F.c[q];
        // tangent offsets toward this corner (axes other than the normal axis)
        const s = [0, 0, 0], t2 = [0, 0, 0];
        const axes = [0, 1, 2].filter((a) => N[a] === 0);
        s[axes[0]] = c[axes[0]] * 2 - 1;
        t2[axes[1]] = c[axes[1]] * 2 - 1;
        const s1 = world.solid(ni + s[0], nj + s[1], nk + s[2]) ? 1 : 0;
        const s2 = world.solid(ni + t2[0], nj + t2[1], nk + t2[2]) ? 1 : 0;
        const cc = world.solid(ni + s[0] + t2[0], nj + s[1] + t2[1], nk + s[2] + t2[2]) ? 1 : 0;
        const a = s1 && s2 ? 0 : 3 - (s1 + s2 + cc);
        ao.push(a);
        pos.push(X0 + (i + c[0]) * B, Y0 + (j + c[1]) * B, Z0 + (k + c[2]) * B);
        nrm.push(N[0], N[1], N[2]);
        uv.push(UVC[q][0] ? tile[2] : tile[0], UVC[q][1] ? tile[3] : tile[1]);
        const b = AO_LEVEL[a] * tint * F.shade;
        col.push(b, b, b);
      }
      // flip the quad diagonal to avoid AO interpolation artefacts
      if (ao[0] + ao[2] < ao[1] + ao[3]) idx.push(v + 1, v + 2, v + 3, v + 1, v + 3, v);
      else idx.push(v, v + 1, v + 2, v, v + 2, v + 3);
      v += 4;
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('normal', new THREE.Float32BufferAttribute(nrm, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  geo.setIndex(new THREE.Uint32BufferAttribute(idx, 1));
  geo.computeBoundingSphere();
  const mesh = new THREE.Mesh(geo, material);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  mesh.userData.faces = v / 4;
  return mesh;
}

// ------------------------------------------------------------------ props
export class Chest {
  constructor(atlas, position, rotY = 0) {
    const front = tileTexture(atlas, T.CHEST_FRONT), side = tileTexture(atlas, T.CHEST_SIDE), top = tileTexture(atlas, T.CHEST_TOP);
    const m = (map) => new THREE.MeshStandardMaterial({ map, roughness: 0.8 });
    const mats = [m(side), m(side), m(top), m(top), m(front), m(side)];
    this.group = new THREE.Group();
    this.group.position.copy(position);
    this.group.rotation.y = rotY;
    const W = 0.44, H = 0.3, D = 0.38;
    const body = new THREE.Mesh(new THREE.BoxGeometry(W, H, D), mats);
    body.position.y = H / 2;
    body.castShadow = body.receiveShadow = true;
    this.lidPivot = new THREE.Group();
    this.lidPivot.position.set(0, H, -D / 2);
    const lid = new THREE.Mesh(new THREE.BoxGeometry(W + 0.01, 0.12, D + 0.01), [m(side), m(side), m(top), m(top), m(side), m(side)]);
    lid.position.set(0, 0.06, D / 2);
    lid.castShadow = lid.receiveShadow = true;
    this.lidPivot.add(lid);
    this.goldMat = new THREE.MeshStandardMaterial({ color: 0xffc640, emissive: 0xffa020, emissiveIntensity: 0.0, metalness: 0.9, roughness: 0.25 });
    const latch = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.09, 0.03), this.goldMat);
    latch.position.set(0, 0.0, D + 0.012);
    lid.add(latch);
    const treasure = new THREE.Mesh(new THREE.BoxGeometry(W * 0.8, 0.05, D * 0.75), this.goldMat);
    treasure.position.y = H - 0.02;
    this.light = new THREE.PointLight(0xffb040, 0, 2.2, 2);
    this.light.position.set(0, H + 0.15, 0);
    this.group.add(body, this.lidPivot, treasure, this.light);
    this.litTime = 0;
    this.open = 0;
    this.revealed = false;
    // sparkles
    const n = 40;
    this.sparkSeeds = Array.from({ length: n }, () => [Math.random(), Math.random(), Math.random()]);
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(new Float32Array(n * 3), 3));
    this.sparkles = new THREE.Points(g, new THREE.PointsMaterial({ color: 0xffd27a, size: 0.035, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false }));
    this.group.add(this.sparkles);
    this.worldPos = position.clone().add(new THREE.Vector3(0, H / 2, 0));
  }

  reset() { this.litTime = 0; this.open = 0; this.revealed = false; }

  update(dt, time, litFactor, onReveal) {
    if (litFactor > 0.35) this.litTime += dt; else this.litTime = Math.max(0, this.litTime - dt * 0.3);
    if (!this.revealed && this.litTime > 0.7) { this.revealed = true; onReveal?.(this); }
    const target = this.revealed ? 1 : 0;
    this.open += (target - this.open) * (1 - Math.exp(-dt * 1.6));
    this.lidPivot.rotation.x = -this.open * 1.05;
    this.light.intensity = this.open * 2.2 * (0.85 + 0.15 * Math.sin(time * 9));
    this.goldMat.emissiveIntensity = 0.15 * litFactor + 0.6 * this.open;
    const p = this.sparkles.geometry.attributes.position;
    for (let i = 0; i < this.sparkSeeds.length; i++) {
      const [a, b, c] = this.sparkSeeds[i];
      const life = (time * (0.25 + 0.3 * c) + a) % 1;
      p.setXYZ(i, (b - 0.5) * 0.36, 0.3 + life * 0.55, (a - 0.5) * 0.3);
    }
    p.needsUpdate = true;
    this.sparkles.material.opacity = this.open * 0.9;
  }
}

export function makeCrystalCluster(color, count, rnd, scale = 1) {
  const group = new THREE.Group();
  const mat = new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 0.35, roughness: 0.15, metalness: 0.1, flatShading: true, transparent: true, opacity: 0.92 });
  const geo = new THREE.OctahedronGeometry(0.07 * scale, 0);
  for (let i = 0; i < count; i++) {
    const m = new THREE.Mesh(geo, mat);
    const len = 1.8 + rnd() * 2.6;
    m.scale.set(1, len, 1);
    m.position.set((rnd() - 0.5) * 0.28 * scale, 0.07 * scale * len * 0.6, (rnd() - 0.5) * 0.28 * scale);
    m.rotation.set((rnd() - 0.5) * 0.9, rnd() * Math.PI, (rnd() - 0.5) * 0.9);
    m.castShadow = true;
    group.add(m);
  }
  group.userData.mat = mat;
  return group;
}

export class Water {
  constructor(pool) {
    const size = pool.r * 2 + 0.6;
    this.geo = new THREE.PlaneGeometry(size, size, 36, 36);
    this.geo.rotateX(-Math.PI / 2);
    this.base = Float32Array.from(this.geo.attributes.position.array);
    this.mat = new THREE.MeshStandardMaterial({ color: 0x0c3a55, roughness: 0.06, metalness: 0.1, transparent: true, opacity: 0.8, emissive: 0x04202c, emissiveIntensity: 0.4 });
    this.mesh = new THREE.Mesh(this.geo, this.mat);
    this.mesh.position.set(pool.x, pool.level, pool.z);
    this.mesh.receiveShadow = true;
  }

  update(time) {
    const p = this.geo.attributes.position, b = this.base;
    for (let i = 0; i < p.count; i++) {
      const x = b[i * 3], z = b[i * 3 + 2];
      p.setY(i, 0.012 * Math.sin(x * 7 + time * 1.7) + 0.009 * Math.sin(z * 9 - time * 2.3) + 0.006 * Math.sin((x + z) * 13 + time * 3.1));
    }
    p.needsUpdate = true;
    this.geo.computeVertexNormals();
  }
}
