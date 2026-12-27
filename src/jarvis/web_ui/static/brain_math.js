/* Pure 3D Math Library for J.A.R.V.I.S. 3D Neural Cortex Graph (Column-Major WebGL2) */
(function (root) {
  "use strict";

  function vAdd(a, b) {
    return [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  }

  function vSub(a, b) {
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  }

  function vScale(a, s) {
    return [a[0] * s, a[1] * s, a[2] * s];
  }

  function vDot(a, b) {
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  }

  function vCross(a, b) {
    return [
      a[1] * b[2] - a[2] * b[1],
      a[2] * b[0] - a[0] * b[2],
      a[0] * b[1] - a[1] * b[0],
    ];
  }

  function vLen(a) {
    return Math.hypot(a[0], a[1], a[2]);
  }

  function vNorm(a) {
    const l = Math.hypot(a[0], a[1], a[2]);
    if (l < 1e-12) return [0, 0, 0];
    return [a[0] / l, a[1] / l, a[2] / l];
  }

  function vLerp(a, b, t) {
    return [
      a[0] + (b[0] - a[0]) * t,
      a[1] + (b[1] - a[1]) * t,
      a[2] + (b[2] - a[2]) * t,
    ];
  }

  function mat4Perspective(fovYRad, aspect, near, far) {
    const f = 1.0 / Math.tan(fovYRad * 0.5);
    const m = new Float32Array(16);
    m[0] = f / Math.max(1e-6, aspect);
    m[5] = f;
    m[10] = (far + near) / (near - far);
    m[11] = -1.0;
    m[14] = (2.0 * far * near) / (near - far);
    return m;
  }

  function mat4LookAt(eye, center, up) {
    const z = vNorm(vSub(eye, center));
    let x = vNorm(vCross(up || [0, 1, 0], z));
    if (vLen(x) < 1e-12) {
      x = vNorm(vCross([0, 0, 1], z));
    }
    const y = vCross(z, x);
    const m = new Float32Array(16);
    m[0] = x[0];  m[4] = x[1];  m[8] = x[2];   m[12] = -vDot(x, eye);
    m[1] = y[0];  m[5] = y[1];  m[9] = y[2];   m[13] = -vDot(y, eye);
    m[2] = z[0];  m[6] = z[1];  m[10] = z[2];  m[14] = -vDot(z, eye);
    m[3] = 0;     m[7] = 0;     m[11] = 0;     m[15] = 1;
    return m;
  }

  function mat4Multiply(a, b) {
    const out = new Float32Array(16);
    for (let col = 0; col < 4; col++) {
      const c4 = col * 4;
      for (let row = 0; row < 4; row++) {
        out[c4 + row] =
          a[row] * b[c4] +
          a[4 + row] * b[c4 + 1] +
          a[8 + row] * b[c4 + 2] +
          a[12 + row] * b[c4 + 3];
      }
    }
    return out;
  }

  function mat4MulVec4(m, v4) {
    const x = v4[0], y = v4[1], z = v4[2], w = v4[3];
    return [
      m[0] * x + m[4] * y + m[8] * z + m[12] * w,
      m[1] * x + m[5] * y + m[9] * z + m[13] * w,
      m[2] * x + m[6] * y + m[10] * z + m[14] * w,
      m[3] * x + m[7] * y + m[11] * z + m[15] * w,
    ];
  }

  function projectToScreen(p, view, proj, width, height) {
    const v = mat4MulVec4(view, [p[0], p[1], p[2], 1.0]);
    const clip = mat4MulVec4(proj, v);
    if (clip[3] <= 1e-6) {
      return { x: 0, y: 0, behind: true, depth: -v[2] };
    }
    const ndcX = clip[0] / clip[3];
    const ndcY = clip[1] / clip[3];
    return {
      x: (ndcX * 0.5 + 0.5) * width,
      y: (0.5 - ndcY * 0.5) * height,
      behind: false,
      depth: -v[2],
    };
  }

  function rayFromScreen(px, py, width, height, eye, center, fovYRad) {
    const fwd = vNorm(vSub(center, eye));
    let right = vCross(fwd, [0, 1, 0]);
    if (vLen(right) < 1e-4) {
      right = vCross(fwd, [1, 0, 0]);
    }
    right = vNorm(right);
    const up = vCross(right, fwd);
    const aspect = width / Math.max(1, height);
    const tanHalf = Math.tan(fovYRad * 0.5);
    const ndcX = (px / Math.max(1, width)) * 2.0 - 1.0;
    const ndcY = 1.0 - (py / Math.max(1, height)) * 2.0;
    const dir = vNorm(
      vAdd(fwd, vAdd(vScale(right, ndcX * tanHalf * aspect), vScale(up, ndcY * tanHalf)))
    );
    return { origin: [eye[0], eye[1], eye[2]], dir: dir };
  }

  function raySphere(origin, dir, center, radius) {
    const oc = vSub(origin, center);
    const b = vDot(oc, dir);
    const c = vDot(oc, oc) - radius * radius;
    const disc = b * b - c;
    if (disc < 0) return null;
    const sqrtD = Math.sqrt(disc);
    let t = -b - sqrtD;
    if (t < 0) t = -b + sqrtD;
    if (t < 0) return null;
    return t;
  }

  function rayPlane(origin, dir, planePoint, planeNormal) {
    const denom = vDot(dir, planeNormal);
    if (Math.abs(denom) < 1e-8) return null;
    const t = vDot(vSub(planePoint, origin), planeNormal) / denom;
    if (t <= 0) return null;
    return vAdd(origin, vScale(dir, t));
  }

  function bezier3(a, b, c, t) {
    const s = 1.0 - t;
    const s2 = s * s;
    const st2 = 2.0 * s * t;
    const t2 = t * t;
    return [
      a[0] * s2 + b[0] * st2 + c[0] * t2,
      a[1] * s2 + b[1] * st2 + c[1] * t2,
      a[2] * s2 + b[2] * st2 + c[2] * t2,
    ];
  }

  function segmentBezierOnPaths(p1a, p1b, p1c, p2a, p2b, p2c, s) {
    if (s <= 1.0) {
      const u = Math.max(0.0, Math.min(1.0, s));
      return bezier3(p1a, p1b, p1c, u);
    }
    const u = Math.max(0.0, Math.min(1.0, s - 1.0));
    return bezier3(p2a, p2b, p2c, u);
  }

  function fibonacciSphere(n) {
    const count = Math.max(0, n | 0);
    const pts = [];
    const goldenAngle = Math.PI * (3.0 - Math.sqrt(5.0));
    for (let i = 0; i < count; i++) {
      const y = count === 1 ? 0.0 : 1.0 - (i / (count - 1)) * 2.0;
      const r = Math.sqrt(Math.max(0.0, 1.0 - y * y));
      const theta = goldenAngle * i;
      pts.push([Math.cos(theta) * r, y, Math.sin(theta) * r]);
    }
    return pts;
  }

  function coreDisplaceDir(p, t, amp) {
    return (
      1.0 +
      amp *
        (0.5 * Math.sin(p[0] * 3.3 + t * 1.3) * Math.sin(p[1] * 2.9 + t * 1.1) +
          0.3 * Math.sin(p[2] * 4.3 - t * 1.6) * Math.sin(p[0] * 3.7 + t * 0.7) +
          0.2 * Math.sin(p[0] * 6.1 + p[1] * 5.3 - p[2] * 4.7 + t * 2.2))
    );
  }

  function mulberry32(seedInt) {
    let a = seedInt >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  const BrainMath = {
    vAdd,
    vSub,
    vScale,
    vDot,
    vCross,
    vLen,
    vNorm,
    vLerp,
    mat4Perspective,
    mat4LookAt,
    mat4Multiply,
    mat4MulVec4,
    projectToScreen,
    rayFromScreen,
    raySphere,
    rayPlane,
    bezier3,
    segmentBezierOnPaths,
    fibonacciSphere,
    coreDisplaceDir,
    mulberry32,
  };

  if (root && typeof root === "object") {
    root.BrainMath = BrainMath;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = BrainMath;
  }
})(typeof window !== "undefined" ? window : globalThis);
