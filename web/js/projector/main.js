// PARALLAX projector output. No visible UI: black until the portal awakens.
//
// URL options:  ?demo                 run without the server (O open, C close, R reset,
//                                     mouse = torch, arrows/WASD/QE = head)
//               ?demo&state=ACTIVE&p=0.6&u=0.3&v=0.6&eye=0.4,0.1,2.0   frozen frame (testing)
//               ?debug                show a small diagnostics line + errors
//               ?dpr=1                render pixel-ratio cap
// Keys:         F / double-click      fullscreen
//               M                     map the projection area (drag 4 corners; see cornerpin.js)
//
// Future audio can subscribe in the browser:
//   window.parallax.events.addEventListener('portal_opening', e => ...)
import * as THREE from 'three';
import { Link } from '../link.js';
import { CornerPin } from '../cornerpin.js';
import { buildAtlas, mulberry32 } from './textures.js';
import { VoxelWorld, buildWorldMesh, Chest, makeCrystalCluster, Water, LAYOUT } from './world.js';
import { PortalOverlay } from './portal.js';
import { updateOffAxisCamera, portalPoint } from './offaxis.js';
import { Torch, Dust, addGlint } from './torch.js';

const params = new URLSearchParams(location.search);
const DEMO = params.has('demo') || !location.protocol.startsWith('http');
const DEBUG = params.has('debug');
const dbg = document.getElementById('debug');
if (DEBUG) dbg.style.display = 'block';
window.addEventListener('error', (e) => { if (DEBUG) dbg.textContent = 'ERROR: ' + e.message; });

const events = new EventTarget();
window.parallax = { events, version: 1 };
const fire = (name, detail = {}) => events.dispatchEvent(new CustomEvent(name, { detail }));

// Defaults (replaced by the server config on connect)
let cfg = {
  torch: { intensity: 32, angle_deg: 17, penumbra: 0.5, distance: 22, decay: 1.35, color: '#ffae5c', flicker: 0.12,
    response: 14, hand_offset: [0.2, -0.35, 0], lost_dim: 0.35, beam: 0.3 },
  world: { screen_width_m: 2.0, default_eye: [0, 0, 2.2], ambient: 0.05, ambient_boost: 0, exposure: 1.1, dust: 1,
    rim: 0.55, head_response: 9, pov_mode: 'fixed', pov_range_x: 0.9, pov_range_y: 0.45, pov_response: 3 },
  fsm: { armed_hint: true },
  head: { min_confidence: 0.35 },
};

// ------------------------------------------------------------------ renderer & scene
const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, params.has('dpr') ? +params.get('dpr') : 1.5));
renderer.setSize(innerWidth, innerHeight);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.autoClear = false;
renderer.setClearColor(0x000000, 1);
document.body.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.fog = new THREE.FogExp2(0x000000, 0.05);
const camera = new THREE.PerspectiveCamera(50, 1, 0.05, 80);
const atlas = buildAtlas(7);
const world = new VoxelWorld(7);
const worldMat = new THREE.MeshStandardMaterial({ map: atlas.map, vertexColors: true, roughness: 0.93, metalness: 0 });
addGlint(worldMat, atlas.glint);
const worldMesh = buildWorldMesh(world, atlas, worldMat);
scene.add(worldMesh);

const hemi = new THREE.HemisphereLight(0x8a9ac0, 0x2a1c10, 0);
const flash = new THREE.PointLight(0xffa04a, 0, 9, 1.2);
scene.add(hemi, flash);
const torch = new Torch(scene);
const dust = new Dust(scene);
const water = new Water(LAYOUT.pool);
scene.add(water.mesh);

const V = (x, y, z) => new THREE.Vector3(x, y, z);
const chests = [];
{
  const ax = -3.35, az = -3.05;
  chests.push(new Chest(atlas, V(ax, world.surfaceBelow(ax, -0.4, az), az), 0.9));
  const bx = LAYOUT.back[0] - 1.3, bz = -10.9;
  chests.push(new Chest(atlas, V(bx, world.surfaceBelow(bx, 0.0, bz), bz), 0.35));
  chests.forEach((c) => scene.add(c.group));
}

const rnd = mulberry32(99);
const clusters = [];
function placeCluster(from, dir, color, count, scale, light) {
  dir.normalize();
  const hit = world.raycast(from.x, from.y, from.z, dir.x, dir.y, dir.z, 8);
  if (!hit) return;
  const g = makeCrystalCluster(color, count, rnd, scale);
  const n = hit.normal.lengthSq() > 0 ? hit.normal : dir.clone().negate();
  g.position.copy(hit.point);
  g.quaternion.setFromUnitVectors(V(0, 1, 0), n);
  scene.add(g);
  let pl = null;
  if (light) {
    pl = new THREE.PointLight(color, 0, 3.2, 2);
    pl.position.copy(hit.point).addScaledVector(n, 0.3);
    scene.add(pl);
  }
  clusters.push({ group: g, light: pl, pos: hit.point.clone() });
}
{
  const back = LAYOUT.back, pool = LAYOUT.pool;
  placeCluster(V(0.85, 2.6, -6.4), V(0.1, 1, -0.1), 0xb07cff, 9, 1.2, true);   // crystal chimney
  placeCluster(V(0.8, 2.2, -6.3), V(1, 0.1, -0.2), 0xa070ff, 6, 1.0, false);
  placeCluster(V(3.3, -0.3, -3.7), V(1, -0.2, 0.3), 0x6ff0ff, 7, 1.1, true);    // right alcove
  placeCluster(V(back[0], 0.0, -11.5), V(0.8, -0.25, -0.6), 0xb07cff, 10, 1.4, true);
  placeCluster(V(pool.x - 1.0, -0.8, pool.z - 0.3), V(0, -1, 0), 0x7fe8ff, 6, 0.9, false);
}

const overlay = new PortalOverlay();

// Projection area (corner pin): the whole render is warped into 4 corners chosen with M.
// Saved in the server config (projector.corners) and in this browser's localStorage.
let link = null;
const pin = new CornerPin(renderer.domElement, {
  storageKey: 'parallax',
  onSave: (corners) => link?.send({ type: 'set', path: 'projector.corners', value: corners, persist: true }),
});
let viewW = innerWidth, viewH = innerHeight;   // render size = shape of the mapped area
function resize() {
  ({ width: viewW, height: viewH } = pin.contentSize());
  renderer.setSize(viewW, viewH);
  overlay.resize(viewW, viewH);
}
pin.onChange(resize);
window.addEventListener('resize', resize);
resize();
if (params.has('corners')) {     // ?corners=x0,y0,x1,y1,x2,y2,x3,y3 (TL TR BR BL, 0..1) for testing
  const v = params.get('corners').split(',').map(Number);
  if (v.length === 8) pin.setCorners([[v[0], v[1]], [v[2], v[3]], [v[4], v[5]], [v[6], v[7]]]);
}
if (params.has('map')) requestAnimationFrame(() => pin.edit(true));
function applyServerCorners(c) {
  if (pin.editing || c === undefined) return;
  if (c === null && !pin.getCorners()) return;
  if (JSON.stringify(c) !== JSON.stringify(pin.getCorners())) pin.setCorners(c, { persist: true });
}

// ------------------------------------------------------------------ state from the server
let state = 'DORMANT', stateT0 = performance.now(), stateDur = 0, lastData = performance.now();
let tel = null, torchLost = false, gestureConf = 0;
// eyeTarget = head-tracked eye (server) or keyboard eye (demo); used when pov_mode is "head".
const eye = V(...cfg.world.default_eye), eyeTarget = eye.clone(), povEye = eye.clone();
// URL ?pov=torch|head|fixed overrides the config (a frozen ?eye=... frame implies "head")
const povOverride = params.get('pov') || (params.has('eye') ? 'head' : null);
const uv = { u: 0.5, v: 0.55 }, uvTarget = { u: 0.5, v: 0.55 };
let freezeP = null;

function onState(next, prev) {
  if (next === 'AWAKENING') chests.forEach((c) => c.reset());
  fire('visual_state', { state: next, prev });
}

function setState(next, elapsedMs, durMs) {
  const now = performance.now();
  const t0 = now - elapsedMs;
  if (next !== state) { onState(next, state); state = next; stateT0 = t0; }
  else if (Math.abs(t0 - stateT0) > 60) stateT0 = t0;
  stateDur = durMs;
}

if (!DEMO) {
  link = new Link('projector');
  link.on('hello', (m) => { cfg = m.config; applyServerCorners(cfg.projector?.corners); });
  link.on('config', (m) => { cfg = m.config; applyServerCorners(cfg.projector?.corners); });
  link.on('projector', (m) => {               // remote control from the dashboard
    if (m.action === 'edit') pin.edit();
    else if (m.action === 'reset') pin.reset();
  });
  link.on('event', (m) => fire(m.event.name, m.event));
  link.on('frame', (m) => {
    tel = m;
    lastData = performance.now();
    setState(m.state, m.elapsed * 1000, m.duration * 1000);
    if (m.torch.valid) { uvTarget.u = m.torch.u; uvTarget.v = m.torch.v; }
    torchLost = m.torch_lost || !m.torch.valid;
    gestureConf = m.gesture ? m.gesture.confidence : 0;
    const h = m.head;
    if (h && h.valid && h.confidence >= cfg.head.min_confidence) eyeTarget.fromArray(h.eye);
    else eyeTarget.fromArray(cfg.world.default_eye);
  });
  setInterval(() => link.send({ type: 'render_stats', fps: Math.round(fps), width: viewW, height: viewH }), 1000);
} else {
  setupDemo();
}

function setupDemo() {
  const s = params.get('state');
  if (s) {
    state = s;
    stateDur = (s === 'AWAKENING' ? 3.2 : s === 'CLOSING' ? 3.0 : 0) * 1000;
    if (params.has('p')) freezeP = +params.get('p');
  }
  if (params.has('u')) uvTarget.u = uv.u = +params.get('u');
  if (params.has('v')) uvTarget.v = uv.v = +params.get('v');
  if (params.has('eye')) { eyeTarget.fromArray(params.get('eye').split(',').map(Number)); eye.copy(eyeTarget); }
  if (params.has('g')) gestureConf = +params.get('g');
  const go = (st, dur) => { onState(st, state); state = st; stateT0 = performance.now(); stateDur = dur; freezeP = null; };
  addEventListener('keydown', (e) => {
    const k = e.key.toLowerCase();
    if (k === 'o' && (state === 'DORMANT' || state === 'ARMED')) go('AWAKENING', 3200);
    if (k === 'c' && (state === 'ACTIVE' || state === 'AWAKENING')) go('CLOSING', 3000);
    if (k === 'r') go('DORMANT', 0);
    if (k === 'l') torchLost = !torchLost;
    const step = 0.08;
    if (k === 'arrowleft' || k === 'a') eyeTarget.x -= step;
    if (k === 'arrowright' || k === 'd') eyeTarget.x += step;
    if (k === 'arrowup' || k === 'w') eyeTarget.y += step;
    if (k === 'arrowdown' || k === 's') eyeTarget.y -= step;
    if (k === 'q') eyeTarget.z = Math.max(0.5, eyeTarget.z - step);
    if (k === 'e') eyeTarget.z += step;
  });
  addEventListener('mousemove', (e) => { uvTarget.u = e.clientX / innerWidth; uvTarget.v = e.clientY / innerHeight; });
  setInterval(() => {
    if (freezeP === null && state === 'AWAKENING' && performance.now() - stateT0 > stateDur) go('ACTIVE', 0);
    if (freezeP === null && state === 'CLOSING' && performance.now() - stateT0 > stateDur) go('DORMANT', 0);
  }, 50);
}

// fullscreen + hidden cursor
function fullscreen() { document.documentElement.requestFullscreen?.().catch(() => {}); }
addEventListener('dblclick', fullscreen);
addEventListener('keydown', (e) => { if (e.key === 'f' || e.key === 'F') fullscreen(); });

// ------------------------------------------------------------------ choreography
const clamp01 = (x) => Math.max(0, Math.min(1, x));
const sstep = (a, b, x) => { const t = clamp01((x - a) / (b - a)); return t * t * (3 - 2 * t); };
const bump = (x, c, w) => Math.exp(-(((x - c) / w) ** 2));
const easeInOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

// All visual levels as a pure function of (state, progress) so any page reload mid-animation
// resumes at the right place.
function timeline(st, p) {
  const L = { open: 0, crack: 0, rim: 0, black: 0, appear: 0, converge: 0, dissolve: 0, mode: 0, hint: 0,
    hintGather: 0, world: 0, torch: 0, flash: 0, flashDepth: 0 };
  if (st === 'ARMED') {
    L.hint = cfg.fsm.armed_hint ? 1 : 0;
    L.hintGather = clamp01(gestureConf);
  } else if (st === 'AWAKENING') {
    L.appear = sstep(0, 0.16, p) * (1 - sstep(0.8, 1.0, p));                // 1. particles appear on the wall
    L.converge = sstep(0.08, 0.5, p);                                       // 2. converge to the boundary
    L.crack = 1.08 * sstep(0.3, 0.62, p);                                   // 3. glowing cracks spread...
    L.open = easeInOut(sstep(0.5, 0.93, p));                                //    ...and the opening expands
    L.rim = sstep(0.32, 0.5, p) * (1 + 1.2 * (1 - sstep(0.85, 1, p)) + 2.0 * bump(p, 0.74, 0.1));
    L.world = sstep(0.55, 1.0, p);                                          // 4-5. warm light spreads, world appears
    L.flash = bump(p, 0.72, 0.16) * sstep(0.5, 0.6, p);
    L.flashDepth = sstep(0.55, 1.0, p);
    L.torch = sstep(0.72, 1.0, p);                                          // 6. torch takes over
    L.hint = cfg.fsm.armed_hint ? 1 - sstep(0, 0.2, p) : 0;
  } else if (st === 'ACTIVE') {
    L.open = 1; L.crack = 1.08; L.rim = 1; L.world = 1; L.torch = 1;
  } else if (st === 'CLOSING') {
    L.torch = 1 - sstep(0, 0.35, p);                                        // torch dies down
    L.world = 1 - sstep(0.12, 0.72, p);                                     // world fades to darkness
    const d = sstep(0.38, 1.0, p);                                          // boundary dissolves into particles
    L.dissolve = d; L.mode = 1;
    L.open = 1 - d * d * d;
    L.rim = (1 + 1.5 * bump(p, 0.5, 0.15)) * (1 - sstep(0.85, 1.0, p));
    L.crack = 1.08 * (1 - sstep(0.25, 0.55, p));
  }
  return L;
}

// ------------------------------------------------------------------ render loop
const aim = V(0, -0.5, -6), P = V(), dir = V();
let lostLevel = 1, fps = 60, fpsFrames = 0, fpsT = performance.now(), last = performance.now();

function frame(now) {
  requestAnimationFrame(frame);
  const dt = Math.max(0, Math.min(0.1, (now - last) / 1000));   // rAF stamps can precede `last`
  last = now;
  const time = now / 1000;
  fpsFrames++;
  if (now - fpsT > 1000) { fps = fpsFrames * 1000 / (now - fpsT); fpsFrames = 0; fpsT = now; }

  // lost connection to the tracker for long: fade back to darkness rather than freeze
  if (!DEMO && now - lastData > 8000 && state !== 'DORMANT' && state !== 'CLOSING') {
    onState('CLOSING', state); state = 'CLOSING'; stateT0 = now; stateDur = 3000;
  }

  const p = freezeP !== null ? freezeP : stateDur > 0 ? clamp01((now - stateT0) / stateDur) : 0;
  const L = timeline(state, p);

  const kt = 1 - Math.exp(-dt * (cfg.torch.response || 14));
  uv.u += (uvTarget.u - uv.u) * kt;
  uv.v += (uvTarget.v - uv.v) * kt;

  // Viewpoint. "torch": the eye shifts opposite to where the LED points, so pointing left
  // lets you peek into the left of the cave (like leaning to look through a window).
  const W0 = cfg.world, de = W0.default_eye;
  const pov = povOverride || W0.pov_mode || 'fixed';
  if (pov === 'torch') {
    povEye.set(de[0] - (uv.u - 0.5) * 2 * (W0.pov_range_x ?? 0.9),
      de[1] + (uv.v - 0.5) * 2 * (W0.pov_range_y ?? 0.45), de[2]);
    eye.lerp(povEye, 1 - Math.exp(-dt * (W0.pov_response || 3)));
  } else if (pov === 'head') {
    eye.lerp(eyeTarget, 1 - Math.exp(-dt * (W0.head_response || 9)));
  } else {
    eye.lerp(povEye.fromArray(de), 1 - Math.exp(-dt * 3));
  }
  lostLevel += ((torchLost && state === 'ACTIVE' ? cfg.torch.lost_dim : 1) - lostLevel) * (1 - Math.exp(-dt * 3));

  const W = cfg.world.screen_width_m, H = W * viewH / viewW;
  overlay.apply(L, time, cfg.world.rim);
  overlay.showTarget(tel && tel.calib, time);

  renderer.clear();
  if (L.world > 0.001 || L.open > 0.001) {
    updateOffAxisCamera(camera, eye, W, H);
    // aim: the LED's portal point seen from the viewer's eye, extended into the cave
    portalPoint(uv.u, uv.v, W, H, P);
    dir.copy(P).sub(eye).normalize();
    const hit = world.raycast(eye.x, eye.y, eye.z, dir.x, dir.y, dir.z, 40);
    if (hit) aim.copy(hit.point); else aim.copy(eye).addScaledVector(dir, 16);
    torch.update(time, cfg.torch, eye, aim, aim.distanceTo(torch.pos), L.torch * lostLevel);

    hemi.intensity = (cfg.world.ambient + cfg.world.ambient_boost) * L.world;
    flash.intensity = 60 * L.flash;
    flash.distance = 3 + 9 * L.flashDepth;
    flash.position.set(0, 0.2, -0.6 - 6.5 * L.flashDepth);
    for (const c of clusters) {
      const lit = torch.coneFactor(c.pos) * L.torch;
      c.group.userData.mat.emissiveIntensity = 0.3 * L.world + 1.4 * lit;
      if (c.light) c.light.intensity = (0.9 + 0.15 * Math.sin(time * 2 + c.pos.x)) * L.world;
    }
    for (const c of chests) {
      let lit = torch.coneFactor(c.worldPos) * L.torch;
      if (lit > 0.05) {     // occlusion test from the torch to the chest
        const d = c.worldPos.clone().sub(torch.pos);
        const len = d.length();
        d.divideScalar(len);
        const h = world.raycast(torch.pos.x, torch.pos.y, torch.pos.z, d.x, d.y, d.z, len);
        if (h && h.dist < len - 0.35) lit = 0;
      }
      c.update(dt, time, state === 'ACTIVE' ? lit : 0, () => fire('treasure_revealed', { position: c.worldPos.toArray() }));
    }
    dust.update(camera, renderer.domElement.height, cfg.world.dust, L.world);
    water.update(time);
    renderer.toneMappingExposure = cfg.world.exposure;
    renderer.render(scene, camera);
  }
  renderer.render(overlay.scene, overlay.camera);

  if (DEBUG) {
    dbg.textContent = `${state} p=${p.toFixed(2)} fps=${fps.toFixed(0)} eye=(${eye.x.toFixed(2)},${eye.y.toFixed(2)},${eye.z.toFixed(2)}) ` +
      `torch=(${uv.u.toFixed(2)},${uv.v.toFixed(2)}) faces=${worldMesh.userData.faces} ${DEMO ? 'DEMO' : ''}`;
  }
}
requestAnimationFrame(frame);
window.parallax.ready = true;
