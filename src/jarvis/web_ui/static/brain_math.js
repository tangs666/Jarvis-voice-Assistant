/* Pure 3D Math & Procedural Geometry Library for J.A.R.V.I.S. 3D Neural Cortex Graph (Column-Major WebGL2) */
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

  function bezier4(p0, p1, p2, p3, t) {
    const s = 1.0 - t;
    const s2 = s * s;
    const s3 = s2 * s;
    const t2 = t * t;
    const t3 = t2 * t;
    const b1 = 3.0 * s2 * t;
    const b2 = 3.0 * s * t2;
    return [
      p0[0] * s3 + p1[0] * b1 + p2[0] * b2 + p3[0] * t3,
      p0[1] * s3 + p1[1] * b1 + p2[1] * b2 + p3[1] * t3,
      p0[2] * s3 + p1[2] * b1 + p2[2] * b2 + p3[2] * t3,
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

  function _randUnit(rng) {
    const u = rng() * 2.0 - 1.0;
    const th = rng() * Math.PI * 2.0;
    const sr = Math.sqrt(Math.max(0.0, 1.0 - u * u));
    return [Math.cos(th) * sr, u, Math.sin(th) * sr];
  }

  function _orthoBasis(dir) {
    const n = vNorm(dir);
    const ref = Math.abs(n[1]) < 0.85 ? [0, 1, 0] : [1, 0, 0];
    const t1 = vNorm(vCross(n, ref));
    const t2 = vCross(n, t1);
    return { t1, t2 };
  }

  function buildFiberSpecs(count, seed) {
    const total = Math.max(0, count | 0);
    const rng = mulberry32(seed == null ? 20261227 : seed);
    const baseDirs = fibonacciSphere(Math.max(1, total));
    const specs = [];

    for (let i = 0; i < total; i++) {
      // Slightly jittered surface direction
      const dRaw = baseDirs[i];
      const jitter = _randUnit(rng);
      const dir0 = vNorm(vAdd(dRaw, vScale(jitter, 0.16)));
      const { t1, t2 } = _orthoBasis(dir0);
      const az = rng() * Math.PI * 2.0;
      const tang = vAdd(vScale(t1, Math.cos(az)), vScale(t2, Math.sin(az)));
      // Angle between 35 deg and 115 deg
      const ang = ((35.0 + rng() * 80.0) * Math.PI) / 180.0;
      const dir1 = vNorm(vAdd(vScale(dir0, Math.cos(ang)), vScale(tang, Math.sin(ang))));

      const r0 = 1.12 + (rng() * 2.0 - 1.0) * 0.14;
      const r1 = 1.12 + (rng() * 2.0 - 1.0) * 0.14;
      const p0 = vScale(dir0, r0);
      const p1 = vScale(dir1, r1);

      let midDir = vNorm(vAdd(dir0, dir1));
      if (vLen(midDir) < 1e-4) midDir = tang;
      const sideTwist = vNorm(vCross(dir0, dir1));
      const twistDir = vLen(sideTwist) > 1e-4 ? sideTwist : t2;

      const kindRoll = rng();
      let kind = "core_through";
      let c;
      if (kindRoll < 0.40) {
        kind = "core_through";
        const rIn = 0.28 + rng() * 0.37;
        const cDir = vNorm(vAdd(vScale(midDir, 0.55), vScale(twistDir, (rng() * 2.0 - 1.0) * 0.75)));
        c = vScale(vLen(cDir) > 1e-4 ? cDir : midDir, rIn);
      } else if (kindRoll < 0.75) {
        kind = "shell_arc";
        const rArc = 1.15 + rng() * 0.30;
        const cDir = vNorm(vAdd(midDir, vScale(twistDir, (rng() * 2.0 - 1.0) * 0.28)));
        c = vScale(cDir, rArc);
      } else {
        kind = "outer_spike";
        const rOut = 1.65 + rng() * 0.70;
        const cDir = vNorm(vAdd(midDir, vScale(twistDir, (rng() * 2.0 - 1.0) * 0.22)));
        c = vScale(cDir, rOut);
      }

      specs.push({
        p0,
        p1,
        c,
        kind,
        speed: 0.16 + rng() * 0.32,
        phase: rng() * Math.PI * 2.0,
        packetOffset: rng(),
        dirSign: rng() < 0.5 ? 1 : -1,
        colorMix: rng(),
        baseAlpha: 0.14 + rng() * 0.20,
        amp: 0.06 + rng() * 0.10,
        freq: 0.4 + rng() * 0.7,
        swayAxis1: t1,
        swayAxis2: twistDir,
        pulseGroup: i % 5,
        hasPacket: i < Math.floor(total * 0.90),
        secondPacket: i % 5 === 0,
      });
    }
    return specs;
  }

  function buildSynapseLinks(ambientCount, seed) {
    const count = Math.max(0, ambientCount | 0);
    const rng = mulberry32(seed == null ? 9001 : seed);
    const baseDirs = fibonacciSphere(Math.max(1, count));
    const nodes = [];
    for (let i = 0; i < count; i++) {
      const jit = _randUnit(rng);
      const dir = vNorm(vAdd(baseDirs[i], vScale(jit, 0.22)));
      const rad = 1.55 + rng() * 1.10;
      const pos = vScale(dir, rad);
      nodes.push({
        pos,
        basePos: pos.slice(),
        phase: rng() * Math.PI * 2.0,
        colorMix: rng(),
      });
    }

    const edgeSet = new Set();
    const edges = [];
    for (let i = 0; i < count; i++) {
      const dists = [];
      for (let j = 0; j < count; j++) {
        if (i === j) continue;
        const d = vLen(vSub(nodes[j].pos, nodes[i].pos));
        dists.push({ j, d });
      }
      dists.sort((a, b) => a.d - b.d);
      const kNeighbors = 5 + (i % 2);
      for (let k = 0; k < Math.min(kNeighbors, dists.length); k++) {
        const j = dists[k].j;
        const lo = Math.min(i, j);
        const hi = Math.max(i, j);
        const key = `${lo}_${hi}`;
        if (!edgeSet.has(key)) {
          edgeSet.add(key);
          edges.push([lo, hi]);
        }
      }
    }
    return { nodes, edges };
  }

  function growthTargets(factCount) {
    const n = Math.max(0, Math.min(400, Math.floor(Number(factCount) || 0)));
    return {
      somas: Math.min(160, 28 + Math.floor(n * 1.25)),
      fibers: Math.min(960, 480 + n * 4),
      synNodes: Math.min(160, 64 + Math.round(n * 0.8)),
    };
  }

  function buildNeuronSpecs(somaCount, seed) {
    const count = Math.max(2, somaCount | 0);
    const rng = mulberry32(seed == null ? 424242 : seed);
    const somas = [];
    const baseDirs = fibonacciSphere(count);

    for (let i = 0; i < count; i++) {
      let chosen = null;
      for (let attempt = 0; attempt < 24; attempt++) {
        const d = attempt === 0 ? baseDirs[i] : _randUnit(rng);
        const r = 0.55 + Math.pow(rng(), 0.72) * 1.80;
        const cand = [d[0] * r * 1.08, d[1] * r * 0.84, d[2] * r * 0.96];
        let tooClose = false;
        for (let j = 0; j < somas.length; j++) {
          if (vLen(vSub(cand, somas[j].pos)) < 0.62) {
            tooClose = true;
            break;
          }
        }
        if (!tooClose) {
          chosen = cand;
          break;
        }
      }
      if (!chosen) {
        const d = baseDirs[i];
        const r = 1.2 + rng() * 1.0;
        chosen = [d[0] * r * 1.05, d[1] * r * 0.85, d[2] * r * 0.95];
      }
      somas.push({
        id: i,
        pos: chosen,
        basePos: chosen.slice(),
        radius: 0.065 + rng() * 0.025,
        phase: rng() * Math.PI * 2.0,
        colorMix: rng(),
        activation: 0,
      });
    }

    // Build 3-level branching dendrites per soma
    const dendrites = [];
    for (let si = 0; si < somas.length; si++) {
      const soma = somas[si];
      const primCount = count <= 40 ? 7 + (si % 3) : (count <= 90 ? 5 + (si % 2) : 3 + (si % 2));
      const pDirs = fibonacciSphere(primCount);
      for (let pi = 0; pi < primCount; pi++) {
        const dir = vNorm(vAdd(pDirs[pi], vScale(_randUnit(rng), 0.35)));
        const { t1, t2 } = _orthoBasis(dir);
        const pLen = 0.45 + rng() * 0.40;
        const bendA = (rng() * 2.0 - 1.0) * 0.16;
        const bendB = (rng() * 2.0 - 1.0) * 0.16;
        const p0 = soma.pos.slice();
        const p3 = vAdd(p0, vScale(dir, pLen));
        const p1 = vAdd(vAdd(p0, vScale(dir, pLen * 0.35)), vAdd(vScale(t1, bendA), vScale(t2, bendB)));
        const p2 = vAdd(vAdd(p0, vScale(dir, pLen * 0.72)), vAdd(vScale(t1, -bendA * 0.7), vScale(t2, bendB * 0.8)));

        dendrites.push({
          somaIndex: si,
          level: 1,
          p0,
          p1,
          p2,
          p3,
          phase: rng() * Math.PI * 2.0,
          colorMix: soma.colorMix,
        });

        // 2~3 secondary branches sprouting near t=0.55
        const branchOrigin = bezier4(p0, p1, p2, p3, 0.55);
        const parentTang = vNorm(vSub(bezier4(p0, p1, p2, p3, 0.62), bezier4(p0, p1, p2, p3, 0.48)));
        const secBasis = _orthoBasis(parentTang);
        const secCount = 2 + ((si + pi) % 2);
        for (let k = 0; k < secCount; k++) {
          const az = (k / secCount) * Math.PI * 2.0 + rng() * 1.1;
          const spreadRad = ((22.0 + rng() * 20.0) * Math.PI) / 180.0;
          const side = vAdd(vScale(secBasis.t1, Math.cos(az)), vScale(secBasis.t2, Math.sin(az)));
          const sDir = vNorm(vAdd(vScale(parentTang, Math.cos(spreadRad)), vScale(side, Math.sin(spreadRad))));
          const sLen = pLen * (0.45 + rng() * 0.15);
          const s0 = branchOrigin.slice();
          const s3 = vAdd(s0, vScale(sDir, sLen));
          const s1 = vAdd(vAdd(s0, vScale(sDir, sLen * 0.38)), vScale(side, 0.06));
          const s2 = vAdd(vAdd(s0, vScale(sDir, sLen * 0.74)), vScale(side, -0.04));

          dendrites.push({
            somaIndex: si,
            level: 2,
            p0: s0,
            p1: s1,
            p2: s2,
            p3: s3,
            phase: rng() * Math.PI * 2.0,
            colorMix: soma.colorMix,
          });

          // Fine tertiary twig on half of secondary tips
          if ((pi + k) % 2 === 0) {
            const tOrigin = bezier4(s0, s1, s2, s3, 0.78);
            const tBasis = _orthoBasis(sDir);
            const tAz = rng() * Math.PI * 2.0;
            const tSide = vAdd(vScale(tBasis.t1, Math.cos(tAz)), vScale(tBasis.t2, Math.sin(tAz)));
            const tDir = vNorm(vAdd(vScale(sDir, 0.82), vScale(tSide, 0.56)));
            const tLen = sLen * (0.40 + rng() * 0.18);
            const t3 = vAdd(tOrigin, vScale(tDir, tLen));
            const t1p = vAdd(vAdd(tOrigin, vScale(tDir, tLen * 0.45)), vScale(tSide, 0.03));
            const t2p = vAdd(vAdd(tOrigin, vScale(tDir, tLen * 0.80)), vScale(tSide, -0.02));
            dendrites.push({
              somaIndex: si,
              level: 3,
              p0: tOrigin,
              p1: t1p,
              p2: t2p,
              p3: t3,
              phase: rng() * Math.PI * 2.0,
              colorMix: soma.colorMix,
            });
          }
        }
      }
    }

    // Build curved long-range axons between distinct somas (scales dynamically with somaCount)
    const maxAxons = Math.min(480, Math.round(count * 3.8));
    const axonSet = new Set();
    const axons = [];
    for (let i = 0; i < somas.length; i++) {
      const dists = [];
      for (let j = 0; j < somas.length; j++) {
        if (i === j) continue;
        const d = vLen(vSub(somas[j].pos, somas[i].pos));
        if (d >= 0.75 && d <= 3.1) {
          dists.push({ j, d });
        }
      }
      dists.sort((a, b) => a.d - b.d);
      const desired = 5 + (i % 3);
      for (let k = 0; k < Math.min(desired, dists.length); k++) {
        const j = dists[k].j;
        const lo = Math.min(i, j);
        const hi = Math.max(i, j);
        const key = `${lo}_${hi}`;
        if (axonSet.has(key)) continue;
        axonSet.add(key);
        const aPos = somas[lo].pos;
        const bPos = somas[hi].pos;
        const diff = vSub(bPos, aPos);
        const dist = vLen(diff);
        const mid = vLerp(aPos, bPos, 0.5);
        const outDir = vLen(mid) > 1e-4 ? vNorm(mid) : [0, 1, 0];
        const basis = _orthoBasis(diff);
        const sideSign = axons.length % 2 === 0 ? 1 : -1;
        const ctrl1 = vAdd(
          vLerp(aPos, bPos, 0.33),
          vAdd(vScale(outDir, 0.14 * dist), vScale(basis.t1, 0.10 * dist * sideSign))
        );
        const ctrl2 = vAdd(
          vLerp(aPos, bPos, 0.67),
          vAdd(vScale(outDir, 0.14 * dist), vScale(basis.t2, 0.08 * dist * -sideSign))
        );
        axons.push({
          a: lo,
          b: hi,
          ctrl1,
          ctrl2,
          colorMix: rng(),
          phase: rng() * Math.PI * 2.0,
        });
        if (axons.length >= maxAxons) break;
      }
      if (axons.length >= maxAxons) break;
    }

    return { somas, dendrites, axons };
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
    bezier4,
    segmentBezierOnPaths,
    fibonacciSphere,
    coreDisplaceDir,
    mulberry32,
    buildFiberSpecs,
    buildSynapseLinks,
    growthTargets,
    buildNeuronSpecs,
  };

  if (root && typeof root === "object") {
    root.BrainMath = BrainMath;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = BrainMath;
  }
})(typeof window !== "undefined" ? window : globalThis);
