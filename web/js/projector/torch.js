// Virtual torch driven by the physical LED: warm flickering spotlight with shadows,
// a faint volumetric beam, dust motes that light up inside the beam, and a shader patch
// that makes mineral pixels glint where the beam falls.
import * as THREE from 'three';

export const torchUniforms = {
  uTorchPos: { value: new THREE.Vector3(0, 0, 2) },
  uTorchDir: { value: new THREE.Vector3(0, 0, -1) },
  uTorchCos: { value: Math.cos(0.4) },
  uTorchCosInner: { value: Math.cos(0.2) },
  uTorchI: { value: 0 },
  uTime: { value: 0 },
};

// Patch a MeshStandardMaterial so pixels marked in `glintMap` sparkle inside the torch cone.
export function addGlint(material, glintMap) {
  material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, torchUniforms, { uGlintMap: { value: glintMap } });
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vGlintW;')
      .replace('#include <project_vertex>', '#include <project_vertex>\nvGlintW = (modelMatrix * vec4(transformed, 1.0)).xyz;');
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', `#include <common>
varying vec3 vGlintW;
uniform sampler2D uGlintMap;
uniform vec3 uTorchPos, uTorchDir;
uniform float uTorchCos, uTorchCosInner, uTorchI, uTime;`)
      .replace('#include <emissivemap_fragment>', `#include <emissivemap_fragment>
{
  vec3 gm = texture2D(uGlintMap, vMapUv).rgb;
  if (gm.r + gm.g + gm.b > 0.01) {
    vec3 L = vGlintW - uTorchPos; float dist = length(L); L /= dist;
    float cone = smoothstep(uTorchCos, mix(uTorchCos, uTorchCosInner, 0.6), dot(L, uTorchDir));
    float att = 1.0 / (1.0 + 0.04*dist*dist);
    vec3 cell = floor(vGlintW*64.0);
    float ph = fract(sin(dot(cell, vec3(12.9898, 78.233, 37.719)))*43758.5453);
    float sp = pow(0.5 + 0.5*sin(uTime*(2.0 + 3.0*ph) + ph*40.0), 10.0);
    totalEmissiveRadiance += gm * cone * att * uTorchI * (0.35 + 2.2*sp);
  }
}`);
  };
  material.customProgramCacheKey = () => 'glint-v1';
}

// smooth pseudo-random flicker (sum of incommensurate sines)
function flick(t) {
  return 0.5 * Math.sin(t * 11.3) + 0.3 * Math.sin(t * 23.7 + 1.3) + 0.2 * Math.sin(t * 5.1 + 2.1) + 0.25 * Math.sin(t * 37.9) * Math.sin(t * 1.7);
}

export class Torch {
  constructor(scene) {
    this.light = new THREE.SpotLight(0xffae5c, 0, 22, 0.37, 0.5, 1.1);
    this.light.castShadow = true;
    this.light.shadow.mapSize.set(1024, 1024);
    this.light.shadow.bias = -0.0006;
    this.light.shadow.normalBias = 0.03;
    this.light.shadow.camera.near = 0.3;
    this.target = new THREE.Object3D();
    this.light.target = this.target;
    scene.add(this.light, this.target);
    this.colorA = new THREE.Color(0xffb060);
    this.colorB = new THREE.Color(0xff8a3a);

    // volumetric beam: open cone, apex at the origin, axis +z (scaled each frame)
    const cone = new THREE.ConeGeometry(1, 1, 40, 12, true);
    cone.translate(0, -0.5, 0);
    cone.rotateX(-Math.PI / 2);
    this.beamUniforms = { uI: { value: 0 }, uColor: { value: new THREE.Color(0xffb060) } };
    this.beam = new THREE.Mesh(cone, new THREE.ShaderMaterial({
      uniforms: this.beamUniforms,
      vertexShader: `varying float vZ; varying vec3 vW; varying vec3 vN; varying vec3 vV;
        void main(){ vZ = position.z; vec4 w = modelMatrix*vec4(position,1.0); vW = w.xyz;
          vN = normalize(mat3(modelMatrix)*normal); vV = normalize(cameraPosition - w.xyz);
          gl_Position = projectionMatrix*viewMatrix*w; }`,
      fragmentShader: `uniform float uI; uniform vec3 uColor; varying float vZ; varying vec3 vW; varying vec3 vN; varying vec3 vV;
        void main(){ if (vW.z > -0.02) discard;
          float facing = abs(dot(normalize(vN), normalize(vV)));
          float a = uI * pow(1.0 - clamp(vZ, 0.0, 1.0), 1.6) * pow(facing, 2.0) * 0.5;
          gl_FragColor = vec4(uColor*a, a); }`,
      transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending,
    }));
    this.beam.frustumCulled = false;
    scene.add(this.beam);

    this.pos = new THREE.Vector3();
    this.aim = new THREE.Vector3(0, -0.5, -6);
    this.dir = new THREE.Vector3(0, 0, -1);
    this.hitDist = 8;
  }

  // level: 0..1 overall fade, lostDim: multiplier while tracking is lost
  update(time, cfg, eye, aimPoint, hitDist, level) {
    const off = cfg.hand_offset || [0.2, -0.35, 0];
    this.pos.set(eye.x + off[0], eye.y + off[1], eye.z + off[2]);
    this.aim.copy(aimPoint);
    // tiny hand/flame wobble of the aim point
    this.aim.x += 0.012 * Math.sin(time * 3.1);
    this.aim.y += 0.01 * Math.sin(time * 2.3 + 1);
    this.light.position.copy(this.pos);
    this.target.position.copy(this.aim);
    this.target.updateMatrixWorld();
    const f = 1 + (cfg.flicker ?? 0.12) * flick(time);
    this.light.intensity = (cfg.intensity ?? 70) * level * f;
    this.light.angle = THREE.MathUtils.degToRad(cfg.angle_deg ?? 21);
    this.light.penumbra = cfg.penumbra ?? 0.5;
    this.light.distance = cfg.distance ?? 22;
    this.light.decay = cfg.decay ?? 1.1;
    this.light.shadow.camera.far = this.light.distance;
    if (cfg.color && cfg.color !== this._colorKey) { this._colorKey = cfg.color; this.colorA.set(cfg.color); }
    const warm = 0.5 + 0.5 * Math.sin(time * 4.7) * Math.sin(time * 1.3);
    this.light.color.copy(this.colorA).lerp(this.colorB, warm * 0.35);

    this.dir.copy(this.aim).sub(this.pos).normalize();
    torchUniforms.uTorchPos.value.copy(this.pos);
    torchUniforms.uTorchDir.value.copy(this.dir);
    torchUniforms.uTorchCos.value = Math.cos(this.light.angle);
    torchUniforms.uTorchCosInner.value = Math.cos(this.light.angle * (1 - this.light.penumbra));
    torchUniforms.uTorchI.value = level * f;
    torchUniforms.uTime.value = time;

    // beam from the hand to the first surface hit
    const L = Math.max(0.5, Math.min(hitDist, this.light.distance));
    const r = Math.tan(this.light.angle) * L;
    this.beam.position.copy(this.pos);
    this.beam.lookAt(this.aim);
    this.beam.scale.set(r, r, L);
    this.beamUniforms.uI.value = (cfg.beam ?? 0.3) * level * f;
    this.beamUniforms.uColor.value.copy(this.light.color);
  }

  // How strongly a world point lies inside the beam (0..1), ignoring occlusion.
  coneFactor(p) {
    const v = p.clone().sub(this.pos);
    const d = v.length();
    const c = v.dot(this.dir) / d;
    const outer = torchUniforms.uTorchCos.value;
    const inner = torchUniforms.uTorchCosInner.value;
    return THREE.MathUtils.smoothstep(c, outer, inner) * Math.min(1, 6 / (d * d * 0.15 + 1));
  }
}

export class Dust {
  constructor(scene, count = 1600) {
    const g = new THREE.BufferGeometry();
    const p = new Float32Array(count * 3), s = new Float32Array(count * 4);
    for (let i = 0; i < count; i++) {
      p.set([(Math.random() - 0.5) * 6.5, -1.3 + Math.random() * 3.0, -0.15 - Math.random() * 10], i * 3);
      s.set([Math.random(), Math.random(), Math.random(), Math.random()], i * 4);
    }
    g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3));
    g.setAttribute('aSeed', new THREE.Float32BufferAttribute(s, 4));
    this.uniforms = Object.assign({ uAmount: { value: 1 }, uScale: { value: 400 }, uWorld: { value: 0 } }, torchUniforms);
    this.points = new THREE.Points(g, new THREE.ShaderMaterial({
      uniforms: this.uniforms,
      vertexShader: `attribute vec4 aSeed; uniform float uTime, uScale, uTorchCos, uTorchCosInner, uTorchI, uAmount, uWorld;
        uniform vec3 uTorchPos, uTorchDir; varying float vA;
        void main(){
          vec3 p = position;
          p.x += 0.25*sin(uTime*0.07*(0.5+aSeed.x) + aSeed.y*40.0);
          p.y += 0.2*sin(uTime*0.05*(0.5+aSeed.z) + aSeed.w*30.0) - mod(uTime*0.012*(0.3+aSeed.x), 0.5);
          p.z += 0.2*cos(uTime*0.06*(0.5+aSeed.w) + aSeed.x*20.0);
          vec3 L = p - uTorchPos; float d = length(L);
          float beam = smoothstep(uTorchCos, uTorchCosInner, dot(L/d, uTorchDir)) / (1.0 + 0.02*d*d);
          float tw = 0.6 + 0.4*sin(uTime*(1.0 + aSeed.y*2.0) + aSeed.z*50.0);
          vA = (0.025*uWorld + beam*uTorchI*0.9) * tw * uAmount * step(p.z, -0.05);
          vec4 mv = modelViewMatrix*vec4(p, 1.0);
          gl_PointSize = (0.006 + 0.01*aSeed.w) * uScale / -mv.z;
          gl_Position = projectionMatrix*mv; }`,
      fragmentShader: `varying float vA; void main(){ float d = length(gl_PointCoord - 0.5);
          float a = smoothstep(0.5, 0.05, d)*vA; gl_FragColor = vec4(vec3(1.0, 0.86, 0.66), a); }`,
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    }));
    this.points.frustumCulled = false;
    scene.add(this.points);
  }

  update(camera, heightPx, amount, world) {
    this.uniforms.uScale.value = camera.projectionMatrix.elements[5] * heightPx * 0.5;
    this.uniforms.uAmount.value = amount;
    this.uniforms.uWorld.value = world;
  }
}
