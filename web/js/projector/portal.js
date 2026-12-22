// Screen-space portal overlay drawn on top of the 3-D world:
//  * the wall: black everywhere outside the (noise-distorted, super-elliptic) opening
//  * glowing rim and spreading cracks
//  * particles that gather on the wall, converge to the boundary and later dissolve it
//  * calibration target for the torch wizard
import * as THREE from 'three';

const NOISE = /* glsl */`
float hash(vec2 p){ p = fract(p*vec2(123.34, 456.21)); p += dot(p, p+45.32); return fract(p.x*p.y); }
float vnoise(vec2 p){ vec2 i=floor(p), f=fract(p); f=f*f*(3.0-2.0*f);
  return mix(mix(hash(i), hash(i+vec2(1,0)), f.x), mix(hash(i+vec2(0,1)), hash(i+vec2(1,1)), f.x), f.y); }
float fbm(vec2 p){ float s=0.0, a=0.5; for(int i=0;i<5;i++){ s+=a*vnoise(p); p=p*2.03+vec2(1.7,9.2); a*=0.5; } return s; }
`;

export const PORTAL_HALF = new THREE.Vector2(0.955, 0.925);
export const SUPER_N = 4.0;

const portalVert = /* glsl */`varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;
const portalFrag = /* glsl */`
uniform float uOpen, uCrack, uRim, uBlack, uTime, uAspect;
uniform vec2 uHalf;
varying vec2 vUv;
${NOISE}
void main(){
  vec2 p = vUv*2.0 - 1.0;
  vec2 ap = vec2(p.x*uAspect, p.y);
  vec2 q = p / uHalf;
  float d = pow(pow(abs(q.x), ${SUPER_N.toFixed(1)}) + pow(abs(q.y), ${SUPER_N.toFixed(1)}), 1.0/${SUPER_N.toFixed(1)});
  float edgeNoise = (fbm(ap*2.6 + vec2(uTime*0.04, -uTime*0.03)) - 0.5)*0.11 + (fbm(ap*10.0) - 0.5)*0.035;
  float r = uOpen;
  float dn = d + edgeNoise * smoothstep(0.0, 0.35, r);
  float soft = 0.012;
  float inside = (1.0 - smoothstep(r - soft, r + soft, dn)) * smoothstep(0.0, 0.02, r);
  float rd = abs(dn - r);
  float hasR = smoothstep(0.0, 0.03, r);
  float rim = exp(-rd*rd/0.00055) * hasR;
  float rimWide = exp(-rd*16.0) * hasR;
  // cracks = iso-lines of two noise fields, drawn at constant pixel width (fwidth)
  float f1 = fbm(ap*2.4 + vec2(3.1, 1.7));
  float f2 = fbm(ap*5.5 + vec2(7.2, 4.4));
  float w1 = abs(f1 - 0.5) / max(fwidth(f1), 1e-4);
  float w2 = abs(f2 - 0.5) / max(fwidth(f2), 1e-4);
  float sparse2 = smoothstep(0.5, 0.62, fbm(ap*1.4 + vec2(11.0, 2.0)));
  float crackLine = (1.0 - smoothstep(0.6, 1.7, w1)) + 0.7*(1.0 - smoothstep(0.5, 1.3, w2))*sparse2;
  float crackHalo = exp(-abs(f1 - 0.5)*70.0)*0.3 + exp(-abs(f2 - 0.5)*90.0)*0.16*sparse2;
  float zone = (1.0 - smoothstep(uCrack - 0.06, uCrack + 0.02, d)) * smoothstep(r - 0.01, r + 0.03, dn);
  zone *= 1.0 - smoothstep(1.03, 1.12, d);
  float front = exp(-abs(d - uCrack)*14.0);              // hot propagating front
  float crack = (crackLine + crackHalo) * zone * (0.7 + 1.3*front);
  vec3 hot = vec3(1.0, 0.58, 0.2);
  vec3 magic = vec3(0.5, 0.82, 1.0);
  float flick = 0.82 + 0.18*sin(uTime*6.0 + ap.x*4.0 + ap.y*3.0) * sin(uTime*2.3 + ap.y*5.0);
  vec3 glow = hot*(rim*1.5 + rimWide*0.35)*uRim*flick + mix(hot, magic, 0.4 + 0.3*sin(uTime + ap.x))*crack*1.3*flick;
  float alpha = max(1.0 - inside, uBlack);
  gl_FragColor = vec4(glow * (1.0 - uBlack), alpha);   // premultiplied: glow added, world darkened by alpha
}`;

const partVert = /* glsl */`
attribute vec2 aStart; attribute vec2 aTarget; attribute vec4 aSeed;
uniform float uTime, uAppear, uConverge, uDissolve, uHint, uMode, uAspect, uPx, uHintGather;
varying float vAlpha; varying float vMix;
vec2 rot(vec2 p, float a){ float c=cos(a), s=sin(a); return vec2(c*p.x - s*p.y, s*p.x + c*p.y); }
void main(){
  float delay = aSeed.x;
  vec2 pos; float alpha;
  vMix = aSeed.z;
  float tw = 0.55 + 0.45*sin(uTime*(2.5 + aSeed.z*5.0) + aSeed.w*60.0);
  if (uMode < 0.5) {
    vec2 s = aStart + 0.035*vec2(sin(uTime*0.6 + aSeed.w*40.0), cos(uTime*0.8 + aSeed.z*30.0));
    float c = clamp((uConverge - delay*0.45)/0.55, 0.0, 1.0); c = c*c*(3.0 - 2.0*c);
    vec2 a = rot(vec2(s.x*uAspect, s.y), (1.0 - c)*1.4*(aSeed.w - 0.5));
    s = vec2(a.x/uAspect, a.y);
    pos = mix(s, aTarget, c);
    alpha = uAppear * tw * smoothstep(0.0, 0.25, uAppear*1.25 - delay*0.25);
    if (aSeed.y < 0.06) {                       // armed-state embers
      vec2 h = aStart*mix(0.32, 0.12, uHintGather) + 0.05*vec2(sin(uTime*0.4 + aSeed.w*20.0), cos(uTime*0.5 + aSeed.z*17.0));
      h.y += uHintGather*0.15*sin(uTime*1.3 + aSeed.w*9.0);
      float hc = smoothstep(0.0, 0.25, uConverge);
      pos = mix(h, pos, hc);
      alpha = max(alpha, uHint * (0.35 + 0.65*uHintGather) * tw * (1.0 - hc));
    }
  } else {
    float e = delay*0.7;
    float life = (uDissolve - e)/0.42;
    float openAt = 1.0 - e*e*e;
    vec2 origin = aTarget*openAt;
    vec2 dir = normalize(aTarget + 1e-4);
    vec2 vel = dir*(0.15 + 0.25*aSeed.w) + vec2(0.0, 0.12 + 0.2*aSeed.z);
    vec2 turb = 0.05*vec2(sin(uTime*2.0 + aSeed.w*30.0), cos(uTime*1.7 + aSeed.z*25.0))*life;
    pos = origin + vel*max(life, 0.0) + turb;
    alpha = (life > 0.0 && life < 1.0) ? (1.0 - life)*smoothstep(0.0, 0.08, life)*tw*1.3 : 0.0;
  }
  vAlpha = alpha;
  gl_PointSize = (2.6 + 5.5*aSeed.z*aSeed.z + 3.0*step(0.94, aSeed.w)) * uPx * (uMode > 0.5 ? 1.5 : 1.0);
  gl_Position = vec4(pos, 0.0, 1.0);
}`;

const partFrag = /* glsl */`
varying float vAlpha; varying float vMix;
void main(){
  float d = length(gl_PointCoord - 0.5);
  float a = smoothstep(0.5, 0.0, d);
  float core = smoothstep(0.18, 0.0, d);
  vec3 gold = vec3(1.0, 0.72, 0.32), cyan = vec3(0.55, 0.88, 1.0);
  vec3 col = mix(gold, cyan, smoothstep(0.55, 0.95, vMix))*a + vec3(1.0, 0.95, 0.85)*core*0.7;
  gl_FragColor = vec4(col, clamp(vAlpha, 0.0, 1.0));   // additive: rgb * alpha + dst
}`;

function superPoint(theta) {
  const c = Math.cos(theta), s = Math.sin(theta), e = 2 / SUPER_N;
  return [PORTAL_HALF.x * Math.sign(c) * Math.pow(Math.abs(c), e), PORTAL_HALF.y * Math.sign(s) * Math.pow(Math.abs(s), e)];
}

export class PortalOverlay {
  constructor(count = 1600) {
    this.scene = new THREE.Scene();
    this.camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    this.uniforms = {
      uOpen: { value: 0 }, uCrack: { value: 0 }, uRim: { value: 0 }, uBlack: { value: 1 },
      uTime: { value: 0 }, uAspect: { value: 16 / 9 }, uHalf: { value: PORTAL_HALF.clone() },
    };
    const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({
      uniforms: this.uniforms, vertexShader: portalVert, fragmentShader: portalFrag,
      transparent: true, depthTest: false, depthWrite: false,
      blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor,
      blendSrcAlpha: THREE.OneFactor, blendDstAlpha: THREE.OneMinusSrcAlphaFactor,
    }));
    quad.frustumCulled = false;
    quad.renderOrder = 0;
    this.scene.add(quad);

    const start = new Float32Array(count * 2), target = new Float32Array(count * 2), seed = new Float32Array(count * 4);
    for (let i = 0; i < count; i++) {
      start[i * 2] = Math.random() * 2 - 1;
      start[i * 2 + 1] = Math.random() * 2 - 1;
      const [tx, ty] = superPoint(Math.random() * Math.PI * 2);
      const j = 1 + (Math.random() - 0.5) * 0.05;
      target[i * 2] = tx * j; target[i * 2 + 1] = ty * j;
      seed.set([Math.random(), Math.random(), Math.random(), Math.random()], i * 4);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(new Float32Array(count * 3), 3));
    g.setAttribute('aStart', new THREE.Float32BufferAttribute(start, 2));
    g.setAttribute('aTarget', new THREE.Float32BufferAttribute(target, 2));
    g.setAttribute('aSeed', new THREE.Float32BufferAttribute(seed, 4));
    this.pUniforms = {
      uTime: { value: 0 }, uAppear: { value: 0 }, uConverge: { value: 0 }, uDissolve: { value: 0 },
      uHint: { value: 0 }, uHintGather: { value: 0 }, uMode: { value: 0 }, uAspect: { value: 16 / 9 }, uPx: { value: 1 },
    };
    this.particles = new THREE.Points(g, new THREE.ShaderMaterial({
      uniforms: this.pUniforms, vertexShader: partVert, fragmentShader: partFrag,
      transparent: true, depthTest: false, depthWrite: false, blending: THREE.AdditiveBlending,
    }));
    this.particles.frustumCulled = false;
    this.particles.renderOrder = 1;
    this.scene.add(this.particles);

    // calibration target ring
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.035, 0.05, 48), new THREE.MeshBasicMaterial({ color: 0x66ddff, transparent: true, depthTest: false }));
    const dot = new THREE.Mesh(new THREE.CircleGeometry(0.008, 16), new THREE.MeshBasicMaterial({ color: 0xffffff, depthTest: false }));
    this.target = new THREE.Group();
    this.target.add(ring, dot);
    this.target.renderOrder = 2;
    this.target.visible = false;
    this.scene.add(this.target);
  }

  resize(w, h) {
    const aspect = w / h;
    this.uniforms.uAspect.value = aspect;
    this.pUniforms.uAspect.value = aspect;
    this.pUniforms.uPx.value = Math.max(0.6, h / 1080) * (window.devicePixelRatio || 1);
    this.target.scale.set(1 / aspect, 1, 1);
  }

  apply(L, time, rimCfg) {
    const u = this.uniforms, p = this.pUniforms;
    u.uTime.value = time; p.uTime.value = time;
    u.uOpen.value = L.open;
    u.uCrack.value = L.crack;
    u.uRim.value = L.rim * rimCfg;
    u.uBlack.value = L.black;
    p.uAppear.value = L.appear;
    p.uConverge.value = L.converge;
    p.uDissolve.value = L.dissolve;
    p.uMode.value = L.mode;
    p.uHint.value = L.hint;
    p.uHintGather.value = L.hintGather;
  }

  showTarget(calib, time) {
    if (calib && calib.active && calib.target) {
      this.target.visible = true;
      const [u, v] = calib.target;
      const s = 1 + 0.15 * Math.sin(time * 5);
      this.target.position.set(u * 2 - 1, 1 - v * 2, 0);
      this.target.scale.set(s / this.uniforms.uAspect.value, s, 1);
    } else this.target.visible = false;
  }
}
