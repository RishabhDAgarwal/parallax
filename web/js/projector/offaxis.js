// Head-coupled off-axis perspective (generalised perspective projection, Kooima 2008)
// for a screen lying in the z = 0 plane, centred at the origin, width W and height H.
// The camera sits at the viewer's eye and keeps looking straight at the wall (-z);
// the frustum is skewed so its edges pass exactly through the screen edges, making the
// projected image behave like a window into the virtual space.
import * as THREE from 'three';

export function updateOffAxisCamera(camera, eye, W, H, near = 0.05, far = 80) {
  const ez = Math.max(0.2, eye.z);
  camera.position.set(eye.x, eye.y, ez);
  camera.quaternion.identity();
  camera.updateMatrixWorld(true);
  const k = near / ez;
  const left = (-W / 2 - eye.x) * k;
  const right = (W / 2 - eye.x) * k;
  const bottom = (-H / 2 - eye.y) * k;
  const top = (H / 2 - eye.y) * k;
  camera.near = near;
  camera.far = far;
  camera.projectionMatrix.makePerspective(left, right, top, bottom, near, far);
  camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();
}

// Point on the screen plane for normalised portal coordinates (u right, v down, 0..1).
export function portalPoint(u, v, W, H, out = new THREE.Vector3()) {
  return out.set((u - 0.5) * W, (0.5 - v) * H, 0);
}
