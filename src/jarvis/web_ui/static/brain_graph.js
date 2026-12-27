/* J.A.R.V.I.S. 3D WebGL2 Dual-Mode Neural Cortex Graph (Fiber Spike-Sphere & Neuron Connectome) + 2D Fallback */
(function () {
  "use strict";

  const CAT_COLORS = {
    hub: "#f5b041",
    profile: "#00e5ff",
    preference: "#00ff9d",
    project: "#a855f7",
    manual: "#38bdf8",
    auto: "#fbbf24",
    general: "#94a3b8",
  };

  function hexToRgb01(hex) {
    const clean = String(hex || "#38bdf8").replace("#", "");
    const n = parseInt(clean.length === 3 ? clean.replace(/(.)/g, "$1$1") : clean, 16);
    if (Number.isNaN(n)) return [0.22, 0.74, 0.97];
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
  }

  function easeOutBack(x) {
    const t = Math.max(0, Math.min(1, x));
    const u = t - 1;
    return 1 + 2.70158 * u * u * u + 1.70158 * u * u;
  }

  function fract(x) {
    const f = x - Math.floor(x);
    return f < 0 ? f + 1 : f;
  }

  function compileShader(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const log = gl.getShaderInfoLog(sh) || "shader compile error";
      console.error("[BrainGraph3D] Shader compile failed:", log);
      gl.deleteShader(sh);
      throw new Error(log);
    }
    return sh;
  }

  function linkProgram(gl, vsSrc, fsSrc) {
    const vs = compileShader(gl, gl.VERTEX_SHADER, vsSrc);
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, fsSrc);
    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      const log = gl.getProgramInfoLog(prog) || "program link error";
      console.error("[BrainGraph3D] Program link failed:", log);
      gl.deleteProgram(prog);
      throw new Error(log);
    }
    return prog;
  }

  function createSphereMesh(latBands, lonBands) {
    const positions = [];
    const indices = [];
    for (let lat = 0; lat <= latBands; lat++) {
      const theta = (lat * Math.PI) / latBands;
      const sinT = Math.sin(theta);
      const cosT = Math.cos(theta);
      for (let lon = 0; lon <= lonBands; lon++) {
        const phi = (lon * 2 * Math.PI) / lonBands;
        positions.push(Math.cos(phi) * sinT, cosT, Math.sin(phi) * sinT);
      }
    }
    const stride = lonBands + 1;
    for (let lat = 0; lat < latBands; lat++) {
      for (let lon = 0; lon < lonBands; lon++) {
        const a = lat * stride + lon;
        const b = a + stride;
        indices.push(a, b, a + 1, b, b + 1, a + 1);
      }
    }
    return {
      positions: new Float32Array(positions),
      indices: new Uint16Array(indices),
    };
  }

  class DynamicMesh {
    constructor(initialCapacity) {
      this.capacity = Math.max(4096, initialCapacity || 260000);
      this.data = new Float32Array(this.capacity * 7);
      this.count = 0;
      this._lx = new Float32Array(64);
      this._ly = new Float32Array(64);
      this._lz = new Float32Array(64);
      this._rx = new Float32Array(64);
      this._ry = new Float32Array(64);
      this._rz = new Float32Array(64);
    }

    reset() {
      this.count = 0;
    }

    _ensure(addVerts) {
      if (this.count + addVerts <= this.capacity) return;
      while (this.count + addVerts > this.capacity) {
        this.capacity *= 2;
      }
      const next = new Float32Array(this.capacity * 7);
      next.set(this.data.subarray(0, this.count * 7));
      this.data = next;
    }

    _ensureSideBuf(n) {
      if (n <= this._lx.length) return;
      const cap = Math.max(n, this._lx.length * 2);
      this._lx = new Float32Array(cap);
      this._ly = new Float32Array(cap);
      this._lz = new Float32Array(cap);
      this._rx = new Float32Array(cap);
      this._ry = new Float32Array(cap);
      this._rz = new Float32Array(cap);
    }

    pushRibbon(pts, nPts, widths, colors, alphas, eye) {
      if (nPts < 2) return;
      this._ensureSideBuf(nPts);
      const lx = this._lx, ly = this._ly, lz = this._lz;
      const rx = this._rx, ry = this._ry, rz = this._rz;
      const ex = eye[0], ey = eye[1], ez = eye[2];

      for (let i = 0; i < nPts; i++) {
        const pPrev = pts[i > 0 ? i - 1 : 0];
        const pNext = pts[i < nPts - 1 ? i + 1 : nPts - 1];
        const pCur = pts[i];
        let tx = pNext[0] - pPrev[0];
        let ty = pNext[1] - pPrev[1];
        let tz = pNext[2] - pPrev[2];
        const tl = Math.hypot(tx, ty, tz);
        if (tl > 1e-8) {
          tx /= tl; ty /= tl; tz /= tl;
        } else {
          tx = 0; ty = 1; tz = 0;
        }
        const vx = ex - pCur[0], vy = ey - pCur[1], vz = ez - pCur[2];
        let sx = ty * vz - tz * vy;
        let sy = tz * vx - tx * vz;
        let sz = tx * vy - ty * vx;
        let sl = Math.hypot(sx, sy, sz);
        if (sl < 1e-5) {
          sx = tz; sy = 0; sz = -tx;
          sl = Math.hypot(sx, sy, sz);
        }
        if (sl < 1e-5) {
          sx = 1; sy = 0; sz = 0; sl = 1;
        }
        const hw = widths[i] / sl;
        sx *= hw; sy *= hw; sz *= hw;
        lx[i] = pCur[0] + sx; ly[i] = pCur[1] + sy; lz[i] = pCur[2] + sz;
        rx[i] = pCur[0] - sx; ry[i] = pCur[1] - sy; rz[i] = pCur[2] - sz;
      }

      const addVerts = (nPts - 1) * 6;
      this._ensure(addVerts);
      const d = this.data;
      let o = this.count * 7;
      for (let i = 0; i < nPts - 1; i++) {
        const c0 = colors[i], c1 = colors[i + 1];
        const a0 = alphas[i], a1 = alphas[i + 1];
        const r0c = c0[0], g0c = c0[1], b0c = c0[2];
        const r1c = c1[0], g1c = c1[1], b1c = c1[2];

        // Tri 1: L0, L1, R0
        d[o] = lx[i]; d[o + 1] = ly[i]; d[o + 2] = lz[i];
        d[o + 3] = r0c; d[o + 4] = g0c; d[o + 5] = b0c; d[o + 6] = a0;
        o += 7;
        d[o] = lx[i + 1]; d[o + 1] = ly[i + 1]; d[o + 2] = lz[i + 1];
        d[o + 3] = r1c; d[o + 4] = g1c; d[o + 5] = b1c; d[o + 6] = a1;
        o += 7;
        d[o] = rx[i]; d[o + 1] = ry[i]; d[o + 2] = rz[i];
        d[o + 3] = r0c; d[o + 4] = g0c; d[o + 5] = b0c; d[o + 6] = a0;
        o += 7;

        // Tri 2: R0, L1, R1
        d[o] = rx[i]; d[o + 1] = ry[i]; d[o + 2] = rz[i];
        d[o + 3] = r0c; d[o + 4] = g0c; d[o + 5] = b0c; d[o + 6] = a0;
        o += 7;
        d[o] = lx[i + 1]; d[o + 1] = ly[i + 1]; d[o + 2] = lz[i + 1];
        d[o + 3] = r1c; d[o + 4] = g1c; d[o + 5] = b1c; d[o + 6] = a1;
        o += 7;
        d[o] = rx[i + 1]; d[o + 1] = ry[i + 1]; d[o + 2] = rz[i + 1];
        d[o + 3] = r1c; d[o + 4] = g1c; d[o + 5] = b1c; d[o + 6] = a1;
        o += 7;
      }
      this.count += addVerts;
    }
  }

  class DynamicPoints {
    constructor(initialCapacity) {
      this.capacity = Math.max(1024, initialCapacity || 24000);
      this.data = new Float32Array(this.capacity * 8);
      this.count = 0;
    }

    reset() {
      this.count = 0;
    }

    push(pos, color, alpha, size) {
      if (this.count + 1 > this.capacity) {
        this.capacity *= 2;
        const next = new Float32Array(this.capacity * 8);
        next.set(this.data.subarray(0, this.count * 8));
        this.data = next;
      }
      const o = this.count * 8;
      const d = this.data;
      d[o] = pos[0]; d[o + 1] = pos[1]; d[o + 2] = pos[2];
      d[o + 3] = color[0]; d[o + 4] = color[1]; d[o + 5] = color[2];
      d[o + 6] = alpha;
      d[o + 7] = size;
      this.count += 1;
    }
  }

  const RIBBON_VS = `#version 300 es
precision highp float;
layout(location=0) in vec3 a_pos;
layout(location=1) in vec3 a_color;
layout(location=2) in float a_alpha;
uniform mat4 u_view;
uniform mat4 u_proj;
out vec3 v_color;
out float v_alpha;
void main(){
  v_color = a_color;
  v_alpha = a_alpha;
  gl_Position = u_proj * u_view * vec4(a_pos, 1.0);
}`;

  const RIBBON_FS = `#version 300 es
precision highp float;
in vec3 v_color;
in float v_alpha;
out vec4 outColor;
void main(){
  outColor = vec4(v_color * v_alpha, v_alpha);
}`;

  const POINTS_VS = `#version 300 es
precision highp float;
layout(location=0) in vec3 a_pos;
layout(location=1) in vec3 a_color;
layout(location=2) in float a_alpha;
layout(location=3) in float a_size;
uniform mat4 u_view;
uniform mat4 u_proj;
uniform float u_pointScale;
out vec3 v_color;
out float v_alpha;
void main(){
  v_color = a_color;
  v_alpha = a_alpha;
  vec4 vp = u_view * vec4(a_pos, 1.0);
  gl_Position = u_proj * vp;
  gl_PointSize = clamp(a_size * u_pointScale / max(1.0, -vp.z), 1.2, 20.0);
}`;

  const POINTS_FS = `#version 300 es
precision highp float;
in vec3 v_color;
in float v_alpha;
out vec4 outColor;
void main(){
  vec2 uv = gl_PointCoord - vec2(0.5);
  float d = length(uv) * 2.0;
  if (d > 1.0) discard;
  float core = exp(-d * d * 28.0);
  float halo = 0.18 * exp(-d * d * 5.0);
  float a = (core + halo) * v_alpha;
  outColor = vec4(v_color * a, a);
}`;

  const CORE_VS = `#version 300 es
precision highp float;
layout(location=0) in vec3 a_pos;
uniform mat4 u_view;
uniform mat4 u_proj;
uniform float u_time;
uniform float u_amp;
uniform float u_radius;
out vec3 v_normal;
out vec3 v_worldPos;
void main(){
  vec3 p = normalize(a_pos);
  float f = 1.0 + u_amp * (0.50*sin(p.x*3.3 + u_time*1.3)*sin(p.y*2.9 + u_time*1.1)
                         + 0.30*sin(p.z*4.3 - u_time*1.6)*sin(p.x*3.7 + u_time*0.7)
                         + 0.20*sin(p.x*6.1 + p.y*5.3 - p.z*4.7 + u_time*2.2));
  v_normal = p;
  v_worldPos = p * (u_radius * f);
  gl_Position = u_proj * u_view * vec4(v_worldPos, 1.0);
}`;

  const CORE_FS = `#version 300 es
precision highp float;
in vec3 v_normal;
in vec3 v_worldPos;
uniform vec3 u_eye;
uniform float u_time;
uniform float u_pulse;
out vec4 outColor;
void main(){
  vec3 N = normalize(v_normal);
  vec3 V = normalize(u_eye - v_worldPos);
  float ndv = max(dot(N, V), 0.0);
  float rim = pow(1.0 - ndv, 3.2);
  vec3 cyan = vec3(0.06, 0.92, 1.00);
  vec3 amber = vec3(1.00, 0.74, 0.30);
  vec3 tint = mix(cyan, amber, 0.25 + 0.15 * sin(u_time * 1.4));
  float alpha = clamp(rim * 0.65, 0.0, 0.85);
  vec3 col = tint * (1.1 + u_pulse * 0.9);
  outColor = vec4(col * alpha, alpha);
}`;

  const QUAD_VS = `#version 300 es
precision highp float;
out vec2 v_uv;
void main(){
  float x = (gl_VertexID == 1) ? 3.0 : -1.0;
  float y = (gl_VertexID == 2) ? 3.0 : -1.0;
  gl_Position = vec4(x, y, 0.0, 1.0);
  v_uv = vec2((x + 1.0) * 0.5, (y + 1.0) * 0.5);
}`;

  const BRIGHT_FS = `#version 300 es
precision highp float;
uniform sampler2D u_tex;
uniform float u_threshold;
in vec2 v_uv;
out vec4 outColor;
void main(){
  vec3 c = texture(u_tex, v_uv).rgb;
  float l = max(c.r, max(c.g, c.b));
  float k = max(l - u_threshold, 0.0) / max(l, 1e-4);
  outColor = vec4(c * k, 1.0);
}`;

  const BLUR_FS = `#version 300 es
precision highp float;
uniform sampler2D u_tex;
uniform vec2 u_dir;
in vec2 v_uv;
out vec4 outColor;
void main(){
  vec3 sum = texture(u_tex, v_uv).rgb * 0.227027;
  sum += texture(u_tex, v_uv + u_dir * 1.384615).rgb * 0.316216;
  sum += texture(u_tex, v_uv - u_dir * 1.384615).rgb * 0.316216;
  sum += texture(u_tex, v_uv + u_dir * 3.230769).rgb * 0.070270;
  sum += texture(u_tex, v_uv - u_dir * 3.230769).rgb * 0.070270;
  outColor = vec4(sum, 1.0);
}`;

  const COMPOSITE_FS = `#version 300 es
precision highp float;
uniform sampler2D u_scene;
uniform sampler2D u_bloomA;
uniform sampler2D u_bloomB;
in vec2 v_uv;
out vec4 outColor;
void main(){
  vec3 s = texture(u_scene, v_uv).rgb;
  vec3 b = texture(u_bloomA, v_uv).rgb * 0.42 + texture(u_bloomB, v_uv).rgb * 0.34;
  vec3 col = s + b;
  col = 1.0 - exp(-col * 1.28);
  outColor = vec4(col, 1.0);
}`;

  function fiberColorFromMix(mixVal, t) {
    if (mixVal < 0.70) {
      // Deep cyan-blue -> electric cyan
      return [
        0.05 + (0.12 - 0.05) * t,
        0.48 + (0.88 - 0.48) * t,
        0.95 + (1.00 - 0.95) * t,
      ];
    }
    if (mixVal < 0.90) {
      // Amber gold accent
      return [
        0.85 + 0.15 * t,
        0.54 + 0.18 * t,
        0.16 + 0.12 * t,
      ];
    }
    // Violet-blue accent
    return [
      0.34 + 0.16 * t,
      0.30 + 0.22 * t,
      0.92 + 0.08 * t,
    ];
  }

  function rotY(p, cosA, sinA, out) {
    out[0] = p[0] * cosA - p[2] * sinA;
    out[1] = p[1];
    out[2] = p[0] * sinA + p[2] * cosA;
    return out;
  }

  class BrainGraph3D {
    constructor(canvas, onSelect, gl) {
      if (!window.BrainMath) {
        throw new Error("BrainMath is required for BrainGraph3D");
      }
      this.canvas = canvas;
      this.gl = gl;
      this.onSelect = onSelect;
      this.mode = "webgl3d";
      this.visualMode = "fiber";
      this.labelCanvas = document.getElementById("brain-label-canvas");
      this.labelCtx = this.labelCanvas ? this.labelCanvas.getContext("2d") : null;
      this.hudEl = document.getElementById("brain-hud");

      this.facts = [];
      this.nodes = [];
      this.nodeByKey = new Map();
      this.edges = [];
      this.hoverNode = null;
      this.selectedNode = null;
      this.dragNode = null;
      this.dragTarget = null;
      this.pointerState = null;

      // Camera: centered 65~72% composition
      this.yaw = 0.42;
      this.pitch = 0.20;
      this.dist = 7.2;
      this.fov = (45 * Math.PI) / 180;
      this.center = [0, 0, 0];
      this.velYaw = 0;
      this.velPitch = 0;
      this.eye = [0, 0, 7.2];
      this.view = window.BrainMath.mat4LookAt(this.eye, this.center, [0, 1, 0]);
      this.proj = window.BrainMath.mat4Perspective(this.fov, 1.4, 0.1, 100.0);

      // Timing & animation state
      this._startMs = performance.now();
      this._lastMs = this._startMs;
      this._physAcc = 0;
      this._fpsFrames = 0;
      this._fpsLastMs = this._startMs;
      this.fps = 60;
      this._hudLastMs = 0;
      this._lastDrawCalls = 0;
      this.pulseLevel = 0;
      this.currentAmp = 0.10;
      this.pulses = [];
      this._recallHighlightUntil = 0;
      this._disposed = false;
      this._rafId = 0;

      // Bloom post-processing state
      this.bloomEnabled = false;
      this.useFloatFBO = false;
      this.sceneRT = null;
      this.halfRT0 = null;
      this.halfRT1 = null;
      this.quarterRT0 = null;
      this.quarterRT1 = null;
      this._bloomW = 0;
      this._bloomH = 0;

      // Preallocated geometry pools (zero per-frame allocations)
      this._ribbonMesh = new DynamicMesh(420000);
      this._points = new DynamicPoints(24000);
      this._buf25Pts = Array.from({ length: 25 }, () => [0, 0, 0]);
      this._buf25W = new Float32Array(25);
      this._buf25C = Array.from({ length: 25 }, () => [0, 0, 0]);
      this._buf25A = new Float32Array(25);
      this._buf12Pts = Array.from({ length: 12 }, () => [0, 0, 0]);
      this._buf12W = new Float32Array(12);
      this._buf12C = Array.from({ length: 12 }, () => [0, 0, 0]);
      this._buf12A = new Float32Array(12);
      this._bufRingPts = Array.from({ length: 33 }, () => [0, 0, 0]);
      this._bufRingW = new Float32Array(33);
      this._bufRingC = Array.from({ length: 33 }, () => [0, 0, 0]);
      this._bufRingA = new Float32Array(33);
      this._tmpV0 = [0, 0, 0];
      this._tmpV1 = [0, 0, 0];
      this._tmpV2 = [0, 0, 0];
      this._tmpV3 = [0, 0, 0];

      // Mode A procedural geometry
      this._initFiberGeometry();
      // Mode B procedural geometry & impulse pool
      this._initNeuronGeometry();
      // Ambient stardust
      this._initStardust();

      this._initGL();
      this.setFacts([]);
      this._bindEvents();
      this._bindModeButtons();

      this._boundLoop = this._loop.bind(this);
      this._rafId = requestAnimationFrame(this._boundLoop);
    }

    _initFiberGeometry(fiberCount = 480, synCount = 64) {
      const M = window.BrainMath;
      const fc = Math.max(480, Math.min(960, Math.floor(Number(fiberCount) || 480)));
      const sc = Math.max(64, Math.min(160, Math.floor(Number(synCount) || 64)));
      this.fibers = M.buildFiberSpecs(fc, 20261227);
      const syn = M.buildSynapseLinks(sc, 9001);
      this.synNodes = syn.nodes;
      this.synEdges = syn.edges;
      this._fiberCount = fc;
      this._synNodeCount = sc;

      // 110 needle-like curved surface spikes
      const dirs = M.fibonacciSphere(110);
      const rng = M.mulberry32(884811);
      this.spikes = dirs.map((d, i) => {
        const ref = Math.abs(d[1]) < 0.85 ? [0, 1, 0] : [1, 0, 0];
        let bend = M.vNorm(M.vCross(d, ref));
        if (rng() < 0.5) bend = M.vScale(bend, -1);
        return {
          dir: d,
          bendDir: bend,
          phase: rng() * Math.PI * 2,
          omega: 0.8 + rng() * 1.6,
          baseLen: 0.38 + rng() * 0.38,
          bendAmt: 0.12 + rng() * 0.16,
          colorMix: i % 5 === 0 ? 0.82 : 0.25,
        };
      });

      // Precomputed synapse edge spark phases (scales up to 160 active sparks)
      this.synSparks = [];
      const rng2 = M.mulberry32(314159);
      const maxSparks = Math.min(160, this.synEdges.length);
      for (let i = 0; i < maxSparks; i++) {
        this.synSparks.push({
          edgeIdx: Math.floor((i * this.synEdges.length) / Math.max(1, maxSparks)),
          speed: 0.14 + rng2() * 0.26,
          offset: rng2(),
          dirSign: rng2() < 0.5 ? 1 : -1,
        });
      }
    }

    _initNeuronGeometry(somaCount = 28) {
      const M = window.BrainMath;
      const sc = Math.max(28, Math.min(160, Math.floor(Number(somaCount) || 28)));
      this._somaCount = sc;
      const spec = M.buildNeuronSpecs(sc, 424242);
      this.somas = spec.somas;
      this.dendrites = spec.dendrites;
      this.axons = spec.axons;

      // Build outgoing adjacency list for cascading action potentials
      this.somaOutgoing = Array.from({ length: this.somas.length }, () => []);
      for (let i = 0; i < this.axons.length; i++) {
        const ax = this.axons[i];
        this.somaOutgoing[ax.a].push({ axonIdx: i, target: ax.b, dir: 1 });
        this.somaOutgoing[ax.b].push({ axonIdx: i, target: ax.a, dir: -1 });
      }

      // Preallocated impulse pool (max 120 concurrent action potentials)
      this.impulsePool = Array.from({ length: 120 }, () => ({
        active: false,
        axonIdx: 0,
        dir: 1,
        t: 0,
        duration: 1.0,
        targetSoma: 0,
        hopsLeft: 2,
        isRecall: false,
      }));
      this._impulseCount = 0;
      this._nextImpulseAt = 0.05;
      this._impulseRng = M.mulberry32(778899);
      // Seed live impulses immediately so first frames already show rich firing activity
      const seedCount = Math.min(24, Math.max(14, Math.floor(this.somas.length * 0.35)));
      for (let k = 0; k < seedCount; k++) {
        const si = k % this.somas.length;
        const outs = this.somaOutgoing[si];
        if (!outs.length) continue;
        const pick = outs[k % outs.length];
        const imp = this.impulsePool[k];
        imp.active = true;
        imp.axonIdx = pick.axonIdx;
        imp.dir = pick.dir;
        imp.t = (k / seedCount) * 0.85;
        imp.duration = 0.85 + (k % 5) * 0.14;
        imp.targetSoma = pick.target;
        imp.hopsLeft = 2;
        imp.isRecall = false;
        this._impulseCount++;
      }
    }

    _applyGrowth(factCount) {
      const M = window.BrainMath;
      if (!M || typeof M.growthTargets !== "function") return;
      const g = M.growthTargets(factCount);
      if (g.fibers !== this._fiberCount || g.synNodes !== this._synNodeCount) {
        this._initFiberGeometry(g.fibers, g.synNodes);
      }
      if (g.somas !== this._somaCount) {
        this._initNeuronGeometry(g.somas);
      }
    }

    _initStardust() {
      const M = window.BrainMath;
      const rng = M.mulberry32(777);
      this.stardust = [];
      for (let i = 0; i < 200; i++) {
        const u = rng() * 2 - 1;
        const theta = rng() * Math.PI * 2;
        const rShell = 6.5 + rng() * 10.0;
        const sr = Math.sqrt(Math.max(0, 1 - u * u));
        this.stardust.push({
          basePos: [Math.cos(theta) * sr * rShell, u * rShell, Math.sin(theta) * sr * rShell],
          alpha: 0.10 + rng() * 0.14,
          size: 1.8 + rng() * 1.6,
          phase: rng() * Math.PI * 2,
        });
      }
    }

    _initGL() {
      const gl = this.gl;
      this.progCore = linkProgram(gl, CORE_VS, CORE_FS);
      this.uCore = {
        view: gl.getUniformLocation(this.progCore, "u_view"),
        proj: gl.getUniformLocation(this.progCore, "u_proj"),
        time: gl.getUniformLocation(this.progCore, "u_time"),
        amp: gl.getUniformLocation(this.progCore, "u_amp"),
        radius: gl.getUniformLocation(this.progCore, "u_radius"),
        eye: gl.getUniformLocation(this.progCore, "u_eye"),
        pulse: gl.getUniformLocation(this.progCore, "u_pulse"),
      };

      const sphere = createSphereMesh(32, 32);
      this.coreIndexCount = sphere.indices.length;
      this.coreVao = gl.createVertexArray();
      this.coreVbo = gl.createBuffer();
      this.coreIbo = gl.createBuffer();
      gl.bindVertexArray(this.coreVao);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.coreVbo);
      gl.bufferData(gl.ARRAY_BUFFER, sphere.positions, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 12, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.coreIbo);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, sphere.indices, gl.STATIC_DRAW);
      gl.bindVertexArray(null);

      this.progRibbon = linkProgram(gl, RIBBON_VS, RIBBON_FS);
      this.uRibbon = {
        view: gl.getUniformLocation(this.progRibbon, "u_view"),
        proj: gl.getUniformLocation(this.progRibbon, "u_proj"),
      };
      this.ribbonVao = gl.createVertexArray();
      this.ribbonVbo = gl.createBuffer();
      gl.bindVertexArray(this.ribbonVao);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.ribbonVbo);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 28, 0);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 28, 12);
      gl.enableVertexAttribArray(2);
      gl.vertexAttribPointer(2, 1, gl.FLOAT, false, 28, 24);
      gl.bindVertexArray(null);

      this.progPoints = linkProgram(gl, POINTS_VS, POINTS_FS);
      this.uPoints = {
        view: gl.getUniformLocation(this.progPoints, "u_view"),
        proj: gl.getUniformLocation(this.progPoints, "u_proj"),
        pointScale: gl.getUniformLocation(this.progPoints, "u_pointScale"),
      };
      this.pointsVao = gl.createVertexArray();
      this.pointsVbo = gl.createBuffer();
      gl.bindVertexArray(this.pointsVao);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.pointsVbo);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 32, 0);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 32, 12);
      gl.enableVertexAttribArray(2);
      gl.vertexAttribPointer(2, 1, gl.FLOAT, false, 32, 24);
      gl.enableVertexAttribArray(3);
      gl.vertexAttribPointer(3, 1, gl.FLOAT, false, 32, 28);
      gl.bindVertexArray(null);

      // Bloom fullscreen-triangle pipeline
      this.quadVao = gl.createVertexArray();
      try {
        this.progBright = linkProgram(gl, QUAD_VS, BRIGHT_FS);
        this.uBright = {
          tex: gl.getUniformLocation(this.progBright, "u_tex"),
          threshold: gl.getUniformLocation(this.progBright, "u_threshold"),
        };
        this.progBlur = linkProgram(gl, QUAD_VS, BLUR_FS);
        this.uBlur = {
          tex: gl.getUniformLocation(this.progBlur, "u_tex"),
          dir: gl.getUniformLocation(this.progBlur, "u_dir"),
        };
        this.progComposite = linkProgram(gl, QUAD_VS, COMPOSITE_FS);
        this.uComposite = {
          scene: gl.getUniformLocation(this.progComposite, "u_scene"),
          bloomA: gl.getUniformLocation(this.progComposite, "u_bloomA"),
          bloomB: gl.getUniformLocation(this.progComposite, "u_bloomB"),
        };
        this._hasFloatExt = Boolean(
          gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float")
        );
        this.bloomEnabled = true;
      } catch (err) {
        console.warn("[BrainGraph3D] Bloom shaders unavailable, rendering direct:", err);
        this.bloomEnabled = false;
      }
    }

    _destroyRT(rt) {
      if (!rt) return;
      const gl = this.gl;
      if (rt.rbo) gl.deleteRenderbuffer(rt.rbo);
      if (rt.tex) gl.deleteTexture(rt.tex);
      if (rt.fbo) gl.deleteFramebuffer(rt.fbo);
    }

    _destroyBloomTargets() {
      this._destroyRT(this.sceneRT); this.sceneRT = null;
      this._destroyRT(this.halfRT0); this.halfRT0 = null;
      this._destroyRT(this.halfRT1); this.halfRT1 = null;
      this._destroyRT(this.quarterRT0); this.quarterRT0 = null;
      this._destroyRT(this.quarterRT1); this.quarterRT1 = null;
      this._bloomW = 0;
      this._bloomH = 0;
    }

    _createRenderTarget(w, h, useFloat, withDepth) {
      const gl = this.gl;
      const rw = Math.max(1, w | 0);
      const rh = Math.max(1, h | 0);
      const fbo = gl.createFramebuffer();
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        useFloat ? gl.RGBA16F : gl.RGBA8,
        rw,
        rh,
        0,
        gl.RGBA,
        useFloat ? gl.HALF_FLOAT : gl.UNSIGNED_BYTE,
        null
      );
      gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      let rbo = null;
      if (withDepth) {
        rbo = gl.createRenderbuffer();
        gl.bindRenderbuffer(gl.RENDERBUFFER, rbo);
        gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, rw, rh);
        gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, rbo);
        gl.bindRenderbuffer(gl.RENDERBUFFER, null);
      }
      const ok = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.bindTexture(gl.TEXTURE_2D, null);
      if (!ok) {
        this._destroyRT({ fbo, tex, rbo });
        return null;
      }
      return { fbo, tex, rbo, w: rw, h: rh };
    }

    _rebuildBloomTargets(w, h) {
      if (!this.bloomEnabled) return;
      if (this._bloomW === w && this._bloomH === h && this.sceneRT) return;
      this._destroyBloomTargets();

      const tryBuild = (useFloat) => {
        const hw = Math.max(1, w >> 1);
        const hh = Math.max(1, h >> 1);
        const qw = Math.max(1, w >> 2);
        const qh = Math.max(1, h >> 2);
        const sRT = this._createRenderTarget(w, h, useFloat, true);
        const h0 = sRT ? this._createRenderTarget(hw, hh, useFloat, false) : null;
        const h1 = h0 ? this._createRenderTarget(hw, hh, useFloat, false) : null;
        const q0 = h1 ? this._createRenderTarget(qw, qh, useFloat, false) : null;
        const q1 = q0 ? this._createRenderTarget(qw, qh, useFloat, false) : null;
        if (sRT && h0 && h1 && q0 && q1) {
          this.sceneRT = sRT;
          this.halfRT0 = h0;
          this.halfRT1 = h1;
          this.quarterRT0 = q0;
          this.quarterRT1 = q1;
          this.useFloatFBO = useFloat;
          this._bloomW = w;
          this._bloomH = h;
          return true;
        }
        this._destroyRT(sRT);
        this._destroyRT(h0);
        this._destroyRT(h1);
        this._destroyRT(q0);
        this._destroyRT(q1);
        return false;
      };

      if (this._hasFloatExt && tryBuild(true)) return;
      if (tryBuild(false)) return;
      this.bloomEnabled = false;
      this.useFloatFBO = false;
    }

    _bindModeButtons() {
      this._modeBtns = Array.from(document.querySelectorAll("[data-brain-mode]"));
      this._onModeBtnClick = (e) => {
        e.stopPropagation();
        const btn = e.currentTarget;
        const target = btn && btn.getAttribute("data-brain-mode");
        if (target) this.setVisualMode(target);
      };
      this._onModeBtnStop = (e) => {
        e.stopPropagation();
      };
      for (const btn of this._modeBtns) {
        btn.addEventListener("pointerdown", this._onModeBtnStop);
        btn.addEventListener("click", this._onModeBtnClick);
      }
      this._syncModeButtons();
    }

    _syncModeButtons() {
      if (!this._modeBtns) return;
      for (const btn of this._modeBtns) {
        const m = btn.getAttribute("data-brain-mode");
        const active = m === this.visualMode;
        btn.classList.toggle("active", active);
        btn.style.borderColor = active ? "rgba(0, 229, 255, 0.9)" : "rgba(148, 163, 184, 0.28)";
        btn.style.color = active ? "#e0fbff" : "rgba(168, 200, 224, 0.65)";
        btn.style.background = active ? "rgba(0, 229, 255, 0.16)" : "rgba(8, 15, 30, 0.55)";
        btn.style.boxShadow = active ? "0 0 10px rgba(0, 229, 255, 0.35)" : "none";
      }
    }

    setVisualMode(mode) {
      const next = mode === "neuron" ? "neuron" : "fiber";
      this.visualMode = next;
      this.pulses.length = 0;
      this._syncModeButtons();
      this._hudLastMs = 0;
    }

    getVisualMode() {
      return this.visualMode;
    }

    nowSec() {
      return (performance.now() - this._startMs) * 0.001;
    }

    setFacts(facts) {
      const M = window.BrainMath;
      const nowSec = this.nowSec();
      const prevMap = this.nodeByKey || new Map();
      const nextMap = new Map();
      const nodes = [];
      const edges = [];

      const list = Array.isArray(facts) ? facts : [];
      this.facts = list;
      this._applyGrowth(list.length);

      let hub = prevMap.get("hub");
      if (!hub) {
        hub = {
          key: "hub",
          id: "hub",
          kind: "hub",
          type: "hub",
          category: "hub",
          label: "",
          full: "NEURAL CORE",
          color: hexToRgb01(CAT_COLORS.hub),
          pos: [0, 0, 0],
          vel: [0, 0, 0],
          anchor: [0, 0, 0],
          fixed: true,
          bornAt: nowSec - 1,
          seed: 0.1,
          flashUntil: 0,
        };
      }
      nodes.push(hub);
      nextMap.set("hub", hub);

      const factDirs = M.fibonacciSphere(Math.max(1, list.length));
      list.forEach((f, idx) => {
        if (!f) return;
        const cat = f.category || "general";
        const fid = f.id;
        const key = `f_${fid}`;
        const text = String(f.content || "");
        const col = hexToRgb01(CAT_COLORS[cat] || CAT_COLORS.general);
        const rng = M.mulberry32((Number(fid) || idx + 1) * 2654435761);
        const baseD = list.length === 1 ? M.vNorm([0.82, 0.36, 0.45]) : factDirs[idx];
        const dir = M.vNorm([
          baseD[0] + (rng() - 0.5) * 0.18,
          baseD[1] * 0.78 + (rng() - 0.5) * 0.14,
          baseD[2] + (rng() - 0.5) * 0.18,
        ]);
        const rad = 2.40 + (idx % 4) * 0.15;
        const anchor = M.vScale(dir, rad);

        // Pick 5 surface fiber anchor directions near this fact's direction
        const tetherAnchors = [];
        for (let t = 0; t < 5; t++) {
          const td = M.vNorm([
            dir[0] + (rng() - 0.5) * 0.65,
            dir[1] + (rng() - 0.5) * 0.65,
            dir[2] + (rng() - 0.5) * 0.65,
          ]);
          tetherAnchors.push(M.vScale(td, 1.12));
        }

        // Nearest 3 somas for Mode B axon attachment
        const somaDists = this.somas
          .map((s, si) => ({ si, d: M.vLen(M.vSub(s.basePos, anchor)) }))
          .sort((a, b) => a.d - b.d)
          .slice(0, 3)
          .map((x) => x.si);

        let fn = prevMap.get(key);
        if (fn) {
          fn.label = text.slice(0, 16);
          fn.full = text;
          fn.type = cat;
          fn.category = cat;
          fn.color = col;
          fn.anchor = anchor;
          fn.tetherAnchors = tetherAnchors;
          fn.nearestSomas = somaDists;
        } else {
          fn = {
            key,
            id: key,
            factId: fid,
            kind: "fact",
            type: cat,
            category: cat,
            label: text.slice(0, 16),
            full: text,
            color: col,
            pos: M.vScale(dir, rad * 0.85),
            vel: [0, 0, 0],
            anchor,
            tetherAnchors,
            nearestSomas: somaDists,
            fixed: false,
            bornAt: nowSec,
            seed: rng() * 100,
            flashUntil: 0,
          };
        }
        nodes.push(fn);
        nextMap.set(key, fn);
        edges.push({ a: hub, b: fn, restLen: rad, kind: "fact" });
      });

      this.nodes = nodes;
      this.nodeByKey = nextMap;
      this.edges = edges;
      if (this.dragNode && !nextMap.has(this.dragNode.key)) {
        this.dragNode = null;
        this.dragTarget = null;
      }
      if (this.hoverNode && !nextMap.has(this.hoverNode.key)) this.hoverNode = null;
      if (this.selectedNode && !nextMap.has(this.selectedNode.key)) this.selectedNode = null;
      this._hudLastMs = 0;
    }

    _spawnImpulse(axonIdx, dir, targetSoma, hopsLeft, isRecall) {
      for (let i = 0; i < this.impulsePool.length; i++) {
        const imp = this.impulsePool[i];
        if (!imp.active) {
          imp.active = true;
          imp.axonIdx = axonIdx;
          imp.dir = dir;
          imp.t = 0;
          imp.duration = isRecall ? 0.55 : 0.80 + this._impulseRng() * 0.65;
          imp.targetSoma = targetSoma;
          imp.hopsLeft = hopsLeft;
          imp.isRecall = !!isRecall;
          return true;
        }
      }
      return false;
    }

    pulseRecall(factIds) {
      const ids = Array.isArray(factIds) ? factIds : [];
      if (!ids.length) return;
      const targets = [];
      const seen = new Set();
      for (const rawId of ids) {
        const key = String(rawId).startsWith("f_") ? String(rawId) : `f_${rawId}`;
        if (seen.has(key)) continue;
        const n = this.nodeByKey.get(key);
        if (n && n.kind === "fact") {
          seen.add(key);
          targets.push(n);
          if (targets.length >= 6) break;
        }
      }
      if (!targets.length) return;
      const now = this.nowSec();
      this.pulses.push({ start: now, targets });
      this.pulseLevel = 1.0;
      this._recallHighlightUntil = Math.max(this._recallHighlightUntil, now + 1.4);
      for (const t of targets) {
        t.flashUntil = Math.max(t.flashUntil || 0, now + 1.5);
        // In Mode B, kick off 3-hop cascading action-potential wave from connected somas
        if (this.visualMode === "neuron" && Array.isArray(t.nearestSomas)) {
          for (const si of t.nearestSomas) {
            if (this.somas[si]) this.somas[si].activation = 1.0;
            const outs = this.somaOutgoing[si] || [];
            for (let k = 0; k < Math.min(2, outs.length); k++) {
              this._spawnImpulse(outs[k].axonIdx, outs[k].dir, outs[k].target, 3, true);
            }
          }
        }
      }
    }

    getStats() {
      const factCount = Math.max(0, this.nodes.length - 1);
      return {
        mode: "webgl3d",
        visualMode: this.visualMode,
        nodes: this.visualMode === "fiber" ? this.synNodes.length + factCount : this.somas.length + factCount,
        edges: this.visualMode === "fiber" ? this.synEdges.length : this.axons.length,
        somas: this.somas.length,
        dendrites: this.dendrites.length,
        axons: this.axons.length,
        synNodes: this.synNodes.length,
        fibers: this.fibers.length,
        synEdges: this.synEdges.length,
        facts: factCount,
        fps: this.fps,
        drawCalls: this._lastDrawCalls,
        bloom: this.bloomEnabled,
        hdr: this.useFloatFBO,
      };
    }

    _pickNode(cssX, cssY, width, height) {
      const M = window.BrainMath;
      let best = null;
      let bestDist = 22;
      for (let i = 0; i < this.nodes.length; i++) {
        const n = this.nodes[i];
        if (n.kind !== "fact") continue;
        const proj = M.projectToScreen(n.pos, this.view, this.proj, width, height);
        if (proj.behind) continue;
        const d = Math.hypot(proj.x - cssX, proj.y - cssY);
        if (d < bestDist) {
          bestDist = d;
          best = n;
        }
      }
      return best;
    }

    _bindEvents() {
      const M = window.BrainMath;
      this._onPointerDown = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        if (rect.width <= 1 || rect.height <= 1) return;
        const cssX = e.clientX - rect.left;
        const cssY = e.clientY - rect.top;
        try {
          this.canvas.setPointerCapture(e.pointerId);
        } catch (_err) {
          /* ignore */
        }
        const hit = this._pickNode(cssX, cssY, rect.width, rect.height);
        this.pointerState = {
          pointerId: e.pointerId,
          startX: cssX,
          startY: cssY,
          lastX: cssX,
          lastY: cssY,
          moved: false,
          mode: hit ? "node" : "orbit",
          hitNode: hit,
          dragPlanePoint: hit ? hit.pos.slice() : null,
          dragPlaneNormal: M.vNorm(M.vSub(this.center, this.eye)),
        };
        if (hit) {
          this.dragNode = hit;
          this.dragTarget = hit.pos.slice();
        }
      };

      this._onPointerMove = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        if (rect.width <= 1 || rect.height <= 1) return;
        const cssX = e.clientX - rect.left;
        const cssY = e.clientY - rect.top;
        const ps = this.pointerState;
        if (!ps) {
          this.hoverNode = this._pickNode(cssX, cssY, rect.width, rect.height);
          this.canvas.style.cursor = this.hoverNode ? "grab" : "default";
          return;
        }
        const dx = cssX - ps.lastX;
        const dy = cssY - ps.lastY;
        ps.lastX = cssX;
        ps.lastY = cssY;
        if (Math.hypot(cssX - ps.startX, cssY - ps.startY) > 6) {
          ps.moved = true;
        }
        if (ps.mode === "orbit") {
          this.yaw += dx * 0.006;
          this.pitch = Math.max(-1.2, Math.min(1.2, this.pitch + dy * 0.006));
          this.velYaw = dx * 0.006;
          this.velPitch = dy * 0.006;
          this.canvas.style.cursor = "grabbing";
        } else if (ps.mode === "node" && ps.moved && this.dragNode) {
          const ray = M.rayFromScreen(cssX, cssY, rect.width, rect.height, this.eye, this.center, this.fov);
          const hitPt = M.rayPlane(ray.origin, ray.dir, ps.dragPlanePoint, ps.dragPlaneNormal);
          if (hitPt) {
            this.dragTarget = hitPt;
          }
          this.canvas.style.cursor = "grabbing";
        }
      };

      this._onPointerUp = (e) => {
        const ps = this.pointerState;
        if (!ps) return;
        const isUp = e && e.type === "pointerup";
        if (isUp && !ps.moved && ps.hitNode && ps.hitNode.factId != null) {
          this.selectedNode = ps.hitNode;
          ps.hitNode.flashUntil = this.nowSec() + 0.7;
          if (typeof this.onSelect === "function") {
            this.onSelect({
              type: ps.hitNode.category,
              full: ps.hitNode.full,
              factId: ps.hitNode.factId,
              label: ps.hitNode.label,
            });
          }
        }
        this.dragNode = null;
        this.dragTarget = null;
        this.pointerState = null;
        this.canvas.style.cursor = "default";
      };

      this._onWheel = (e) => {
        e.preventDefault();
        const delta = Math.max(-120, Math.min(120, e.deltaY));
        this.dist = Math.max(3.4, Math.min(16.0, this.dist * (1.0 + delta * 0.001)));
      };

      this.canvas.addEventListener("pointerdown", this._onPointerDown);
      this.canvas.addEventListener("pointermove", this._onPointerMove);
      this.canvas.addEventListener("pointerup", this._onPointerUp);
      this.canvas.addEventListener("pointercancel", this._onPointerUp);
      this.canvas.addEventListener("wheel", this._onWheel, { passive: false });
      window.addEventListener("pointerup", this._onPointerUp);
    }

    _stepPhysics(tSec) {
      const M = window.BrainMath;
      const dragging = this.dragNode && this.pointerState && this.pointerState.moved && this.dragTarget;
      const spin = tSec * 0.06;
      const cs = Math.cos(spin), sn = Math.sin(spin);

      for (let i = 0; i < this.nodes.length; i++) {
        const n = this.nodes[i];
        if (n.fixed) continue;
        if (dragging && n === this.dragNode) {
          const toTgt = M.vSub(this.dragTarget, n.pos);
          n.vel[0] = (n.vel[0] * 0.5 + toTgt[0] * 0.35) * 0.8;
          n.vel[1] = (n.vel[1] * 0.5 + toTgt[1] * 0.35) * 0.8;
          n.vel[2] = (n.vel[2] * 0.5 + toTgt[2] * 0.35) * 0.8;
          n.pos[0] += n.vel[0]; n.pos[1] += n.vel[1]; n.pos[2] += n.vel[2];
          continue;
        }
        // Gently rotate anchor with core spin
        const ax = n.anchor[0] * cs - n.anchor[2] * sn;
        const ay = n.anchor[1] + Math.sin(tSec * 0.8 + n.seed) * 0.06;
        const az = n.anchor[0] * sn + n.anchor[2] * cs;
        n.vel[0] += (ax - n.pos[0]) * 0.04;
        n.vel[1] += (ay - n.pos[1]) * 0.04;
        n.vel[2] += (az - n.pos[2]) * 0.04;
        n.vel[0] *= 0.86; n.vel[1] *= 0.86; n.vel[2] *= 0.86;
        n.pos[0] += n.vel[0]; n.pos[1] += n.vel[1]; n.pos[2] += n.vel[2];
      }
    }

    _pushCameraRing(center, radius, width, color, alpha, segments) {
      const M = window.BrainMath;
      const segs = Math.min(32, segments || 24);
      const toEye = M.vNorm(M.vSub(this.eye, center));
      let rRight = M.vCross(toEye, [0, 1, 0]);
      if (M.vLen(rRight) < 1e-4) rRight = M.vCross(toEye, [1, 0, 0]);
      rRight = M.vNorm(rRight);
      const rUp = M.vCross(rRight, toEye);
      const rPts = this._bufRingPts;
      const rW = this._bufRingW;
      const rC = this._bufRingC;
      const rA = this._bufRingA;
      for (let k = 0; k <= segs; k++) {
        const a = (k / segs) * Math.PI * 2;
        const ca = Math.cos(a) * radius;
        const sa = Math.sin(a) * radius;
        rPts[k][0] = center[0] + rRight[0] * ca + rUp[0] * sa;
        rPts[k][1] = center[1] + rRight[1] * ca + rUp[1] * sa;
        rPts[k][2] = center[2] + rRight[2] * ca + rUp[2] * sa;
        rW[k] = width;
        rC[k][0] = color[0]; rC[k][1] = color[1]; rC[k][2] = color[2];
        rA[k] = alpha;
      }
      this._ribbonMesh.pushRibbon(rPts, segs + 1, rW, rC, rA, this.eye);
    }

    _pushGyroRing(radius, width, color, alpha, rotX, rotYAng, rotZ) {
      const segs = 32;
      const rPts = this._bufRingPts;
      const rW = this._bufRingW;
      const rC = this._bufRingC;
      const rA = this._bufRingA;
      const cx = Math.cos(rotX), sx = Math.sin(rotX);
      const cy = Math.cos(rotYAng), sy = Math.sin(rotYAng);
      const cz = Math.cos(rotZ), sz = Math.sin(rotZ);
      for (let k = 0; k <= segs; k++) {
        const a = (k / segs) * Math.PI * 2;
        const x0 = Math.cos(a) * radius;
        const y0 = Math.sin(a) * radius;
        const z0 = 0;
        // Rotate Z -> X -> Y
        const x1 = x0 * cz - y0 * sz;
        const y1 = x0 * sz + y0 * cz;
        const y2 = y1 * cx - z0 * sx;
        const z2 = y1 * sx + z0 * cx;
        rPts[k][0] = x1 * cy - z2 * sy;
        rPts[k][1] = y2;
        rPts[k][2] = x1 * sy + z2 * cy;
        rW[k] = width;
        rC[k][0] = color[0]; rC[k][1] = color[1]; rC[k][2] = color[2];
        rA[k] = alpha;
      }
      this._ribbonMesh.pushRibbon(rPts, segs + 1, rW, rC, rA, this.eye);
    }

    _buildFiberModeGeometry(tSec) {
      const M = window.BrainMath;
      const mesh = this._ribbonMesh;
      const pts = this._points;
      const spin = tSec * 0.06;
      const cs = Math.cos(spin), sn = Math.sin(spin);
      const recallBoost = tSec < this._recallHighlightUntil ? 0.35 * ((this._recallHighlightUntil - tSec) / 1.4) : 0;

      // 1. 3 ultra-fine concentric gyroscopic rings + luminous center star pinpoint
      const b1 = 0.96 + 0.04 * Math.sin(tSec * 1.4);
      const b2 = 0.96 + 0.04 * Math.sin(tSec * 1.1 + 1.5);
      const b3 = 0.96 + 0.04 * Math.sin(tSec * 0.9 + 3.0);
      this._pushGyroRing(0.26 * b1, 0.0038, [0.18, 0.94, 1.0], 0.52, tSec * 0.45, tSec * 0.30, 0.3);
      this._pushGyroRing(0.38 * b2, 0.0034, [1.0, 0.74, 0.30], 0.38, -tSec * 0.32 + 1.1, tSec * 0.22, 0.9);
      this._pushGyroRing(0.52 * b3, 0.0030, [0.12, 0.80, 1.0], 0.30, tSec * 0.20 + 2.1, -tSec * 0.28, 1.6);
      pts.push([0, 0, 0], [1.6, 2.0, 2.2], 0.95, 11.0 + this.pulseLevel * 4.0);

      // Rhythmic spring-damped tension wave every 2.8s
      const cycleT = tSec % 2.8;
      const springWave = Math.exp(-cycleT * 3.0) * Math.cos(cycleT * 9.0);
      const segs = 22;
      const fPts = this._buf25Pts;
      const fW = this._buf25W;
      const fC = this._buf25C;
      const fA = this._buf25A;
      const tPts = this._buf12Pts;
      const tW = this._buf12W;
      const tC = this._buf12C;
      const tA = this._buf12A;
      const p0r = this._tmpV0;
      const p1r = this._tmpV1;
      const cr = this._tmpV2;

      // 2. 480 3D Bezier optical fibers + ~520 moving HDR signal packets with comet tails
      for (let i = 0; i < this.fibers.length; i++) {
        const fb = this.fibers[i];
        rotY(fb.p0, cs, sn, p0r);
        rotY(fb.p1, cs, sn, p1r);
        rotY(fb.c, cs, sn, cr);

        // Lissajous sway + spring-damped stretch wave
        const sw1 = Math.sin(tSec * fb.freq + fb.phase) * fb.amp;
        const sw2 = Math.cos(tSec * fb.freq * 0.73 + fb.phase * 1.3) * fb.amp * 0.75;
        const ax1 = fb.swayAxis1;
        const ax2 = fb.swayAxis2;
        const groupStretch = 1.0 + (fb.pulseGroup === Math.floor(tSec / 2.8) % 5 ? 0.22 * Math.max(-0.2, springWave) : 0.06 * Math.sin(tSec * 1.1 + fb.phase)) + 0.14 * this.pulseLevel;
        cr[0] = cr[0] * groupStretch + (ax1[0] * cs - ax1[2] * sn) * sw1 + (ax2[0] * cs - ax2[2] * sn) * sw2;
        cr[1] = cr[1] * groupStretch + ax1[1] * sw1 + ax2[1] * sw2;
        cr[2] = cr[2] * groupStretch + (ax1[0] * sn + ax1[2] * cs) * sw1 + (ax2[0] * sn + ax2[2] * cs) * sw2;

        const baseA = Math.min(0.46, fb.baseAlpha * 1.18 + recallBoost * 0.25);
        for (let k = 0; k <= segs; k++) {
          const s = k / segs;
          const inv = 1.0 - s;
          const inv2 = inv * inv;
          const st2 = 2.0 * inv * s;
          const s2 = s * s;
          fPts[k][0] = p0r[0] * inv2 + cr[0] * st2 + p1r[0] * s2;
          fPts[k][1] = p0r[1] * inv2 + cr[1] * st2 + p1r[1] * s2;
          fPts[k][2] = p0r[2] * inv2 + cr[2] * st2 + p1r[2] * s2;
          fW[k] = 0.0048 * (1.0 - 0.62 * s);
          const env = Math.sin(Math.PI * s);
          fA[k] = baseA * Math.pow(Math.max(0, env), 1.2);
          const col = fiberColorFromMix(fb.colorMix, s);
          fC[k][0] = col[0]; fC[k][1] = col[1]; fC[k][2] = col[2];
        }
        mesh.pushRibbon(fPts, segs + 1, fW, fC, fA, this.eye);

        // Moving signal light packets gliding strictly along B(u)
        if (fb.hasPacket) {
          const pCount = fb.secondPacket ? 2 : 1;
          for (let pk = 0; pk < pCount; pk++) {
            const rawU = fract(tSec * fb.speed + fb.packetOffset + pk * 0.5);
            const uHead = fb.dirSign > 0 ? rawU : 1.0 - rawU;
            const headPos = M.bezier3(p0r, cr, p1r, uHead);
            const isGold = fb.colorMix >= 0.70 && fb.colorMix < 0.90;
            const headCol = isGold ? [2.1, 1.55, 0.72] : [1.45, 1.95, 2.20];
            const tailCol = isGold ? [1.00, 0.72, 0.28] : [0.16, 0.92, 1.00];
            pts.push(headPos, headCol, 0.96, 4.6 + (i % 3) * 0.45);

            // 7-point tapered comet tail ribbon
            for (let tk = 0; tk < 8; tk++) {
              const fracT = tk / 7;
              const uu = Math.max(0.0, Math.min(1.0, uHead - fb.dirSign * tk * 0.017));
              const inv = 1.0 - uu;
              tPts[tk][0] = p0r[0] * inv * inv + cr[0] * 2 * inv * uu + p1r[0] * uu * uu;
              tPts[tk][1] = p0r[1] * inv * inv + cr[1] * 2 * inv * uu + p1r[1] * uu * uu;
              tPts[tk][2] = p0r[2] * inv * inv + cr[2] * 2 * inv * uu + p1r[2] * uu * uu;
              tW[tk] = 0.0062 * (1.0 - fracT);
              tA[tk] = 0.66 * (1.0 - fracT);
              tC[tk][0] = tailCol[0]; tC[tk][1] = tailCol[1]; tC[tk][2] = tailCol[2];
            }
            mesh.pushRibbon(tPts, 8, tW, tC, tA, this.eye);
          }
        }
      }

      // 3. 110 fine curved surface needle spikes + tiny 3px pinpoint stars
      for (let i = 0; i < this.spikes.length; i++) {
        const sp = this.spikes[i];
        rotY(sp.dir, cs, sn, p0r);
        rotY(sp.bendDir, cs, sn, p1r);
        const stretch = 0.25 + 0.60 * (0.5 + 0.5 * Math.sin(tSec * sp.omega + sp.phase));
        const len = sp.baseLen * stretch * (1.0 + 0.35 * this.pulseLevel);
        const bendWave = sp.bendAmt * Math.sin(tSec * 1.2 + sp.phase);

        const s0 = [p0r[0] * 1.12, p0r[1] * 1.12, p0r[2] * 1.12];
        const s3 = [p0r[0] * (1.12 + len) + p1r[0] * bendWave, p0r[1] * (1.12 + len) + p1r[1] * bendWave, p0r[2] * (1.12 + len) + p1r[2] * bendWave];
        const s1 = [p0r[0] * (1.12 + len * 0.35) + p1r[0] * bendWave * 0.25, p0r[1] * (1.12 + len * 0.35) + p1r[1] * bendWave * 0.25, p0r[2] * (1.12 + len * 0.35) + p1r[2] * bendWave * 0.25];
        const s2 = [p0r[0] * (1.12 + len * 0.72) + p1r[0] * bendWave * 0.75, p0r[1] * (1.12 + len * 0.72) + p1r[1] * bendWave * 0.75, p0r[2] * (1.12 + len * 0.72) + p1r[2] * bendWave * 0.75];

        const baseCol = fiberColorFromMix(sp.colorMix, 0.78);
        for (let k = 0; k <= 8; k++) {
          const u = k / 8;
          const pt = M.bezier4(s0, s1, s2, s3, u);
          tPts[k][0] = pt[0]; tPts[k][1] = pt[1]; tPts[k][2] = pt[2];
          tW[k] = 0.0046 * (1.0 - u) + 0.0005;
          tA[k] = 0.50 * (1.0 - u) + 0.16;
          tC[k][0] = baseCol[0]; tC[k][1] = baseCol[1]; tC[k][2] = baseCol[2];
        }
        mesh.pushRibbon(tPts, 9, tW, tC, tA, this.eye);
        pts.push(s3, [1.4, 1.9, 2.1], 0.65 + 0.35 * Math.sin(tSec * 2.6 + sp.phase), 3.8);
      }

      // 4. 64 ambient synapse micro-nodes + ~200 fine curved synapse links (NO text labels!)
      const synWorld = this.synNodes.map((snNode) => {
        const breath = 1.0 + 0.025 * Math.sin(tSec * 0.9 + snNode.phase);
        const rx = (snNode.basePos[0] * cs - snNode.basePos[2] * sn) * breath;
        const ry = snNode.basePos[1] * breath;
        const rz = (snNode.basePos[0] * sn + snNode.basePos[2] * cs) * breath;
        const col = snNode.colorMix > 0.78 ? [0.95, 0.68, 0.28] : [0.18, 0.76, 0.98];
        pts.push([rx, ry, rz], col, 0.62, 2.5);
        return [rx, ry, rz];
      });

      const synCtrl = [];
      for (let i = 0; i < this.synEdges.length; i++) {
        const [aIdx, bIdx] = this.synEdges[i];
        const aP = synWorld[aIdx];
        const bP = synWorld[bIdx];
        const midX = (aP[0] + bP[0]) * 0.5;
        const midY = (aP[1] + bP[1]) * 0.5;
        const midZ = (aP[2] + bP[2]) * 0.5;
        const ml = Math.max(1e-4, Math.hypot(midX, midY, midZ));
        const arch = 0.10;
        const cPt = [midX + (midX / ml) * arch, midY + (midY / ml) * arch, midZ + (midZ / ml) * arch];
        synCtrl.push(cPt);
        const col = i % 5 === 0 ? [0.85, 0.62, 0.25] : [0.12, 0.66, 0.92];
        const linkA = 0.16 + (i % 3) * 0.028 + recallBoost * 0.18;
        for (let k = 0; k <= 8; k++) {
          const u = k / 8;
          const inv = 1.0 - u;
          tPts[k][0] = aP[0] * inv * inv + cPt[0] * 2 * inv * u + bP[0] * u * u;
          tPts[k][1] = aP[1] * inv * inv + cPt[1] * 2 * inv * u + bP[1] * u * u;
          tPts[k][2] = aP[2] * inv * inv + cPt[2] * 2 * inv * u + bP[2] * u * u;
          tW[k] = 0.0022;
          tA[k] = linkA * Math.sin(Math.PI * u);
          tC[k][0] = col[0]; tC[k][1] = col[1]; tC[k][2] = col[2];
        }
        mesh.pushRibbon(tPts, 9, tW, tC, tA, this.eye);
      }

      // ~120 tiny sparks flowing along ambient synapse links
      for (let i = 0; i < this.synSparks.length; i++) {
        const spk = this.synSparks[i];
        const [aIdx, bIdx] = this.synEdges[spk.edgeIdx];
        const rawU = fract(tSec * spk.speed + spk.offset);
        const u = spk.dirSign > 0 ? rawU : 1.0 - rawU;
        const pos = M.bezier3(synWorld[aIdx], synCtrl[spk.edgeIdx], synWorld[bIdx], u);
        pts.push(pos, [1.25, 1.80, 2.10], 0.85, 3.0);
      }

      // 5. Real fact nodes (crisp double ring + 8px star core + 5 fine fiber tethers)
      this._buildRealFactNodes(tSec, cs, sn, true);
    }

    _buildNeuronModeGeometry(tSec, dt) {
      const M = window.BrainMath;
      const mesh = this._ribbonMesh;
      const pts = this._points;
      const spin = tSec * 0.045;
      const cs = Math.cos(spin), sn = Math.sin(spin);
      const tPts = this._buf12Pts;
      const tW = this._buf12W;
      const tC = this._buf12C;
      const tA = this._buf12A;
      const aPts = this._buf25Pts;
      const aW = this._buf25W;
      const aC = this._buf25C;
      const aA = this._buf25A;

      // Update soma positions & activation decay
      const somaWorld = [];
      for (let i = 0; i < this.somas.length; i++) {
        const s = this.somas[i];
        s.activation = Math.max(0, s.activation * Math.exp(-dt / 0.35));
        const rx = s.basePos[0] * cs - s.basePos[2] * sn + Math.sin(tSec * 0.7 + s.phase) * 0.035;
        const ry = s.basePos[1] + Math.cos(tSec * 0.6 + s.phase) * 0.035;
        const rz = s.basePos[0] * sn + s.basePos[2] * cs + Math.sin(tSec * 0.8 + s.phase * 1.4) * 0.035;
        const wp = [rx, ry, rz];
        somaWorld.push(wp);

        const col = fiberColorFromMix(s.colorMix, 0.75);
        const act = s.activation;
        const coreCol = [
          col[0] * (1.1 + act * 1.1) + act * 0.6,
          col[1] * (1.1 + act * 1.1) + act * 0.6,
          col[2] * (1.1 + act * 1.1) + act * 0.5,
        ];
        pts.push(wp, coreCol, 0.96, 9.2 + act * 3.5);
        const breath = 1.0 + 0.06 * Math.sin(tSec * 1.5 + s.phase) + act * 0.28;
        this._pushCameraRing(wp, s.radius * breath, 0.0045, col, Math.min(0.95, 0.58 + act * 0.38), 20);
      }

      // Draw multi-level branching dendrites (primary -> secondary -> tertiary)
      for (let i = 0; i < this.dendrites.length; i++) {
        const d = this.dendrites[i];
        const sw = d.level === 1 ? 0.035 : d.level === 2 ? 0.028 : 0.020;
        const swayX = Math.sin(tSec * 0.9 + d.phase) * sw;
        const swayY = Math.cos(tSec * 0.8 + d.phase) * sw;
        const p0 = rotY(d.p0, cs, sn, this._tmpV0);
        const p1 = rotY(d.p1, cs, sn, this._tmpV1);
        const p2 = rotY(d.p2, cs, sn, this._tmpV2);
        const p3 = rotY(d.p3, cs, sn, this._tmpV3);
        const sAct = this.somas[d.somaIndex].activation;

        const wBase = d.level === 1 ? 0.0068 : d.level === 2 ? 0.0038 : 0.0018;
        const aBase = (d.level === 1 ? 0.48 : d.level === 2 ? 0.32 : 0.18) + sAct * 0.28;
        const segs = d.level === 3 ? 4 : 6;
        const col = fiberColorFromMix(d.colorMix, d.level === 1 ? 0.35 : 0.78);

        for (let k = 0; k <= segs; k++) {
          const u = k / segs;
          const pt = M.bezier4(p0, p1, p2, p3, u);
          tPts[k][0] = pt[0] + swayX * u;
          tPts[k][1] = pt[1] + swayY * u;
          tPts[k][2] = pt[2];
          tW[k] = wBase * (1.0 - 0.55 * u);
          tA[k] = aBase * (1.0 - 0.72 * u);
          tC[k][0] = col[0]; tC[k][1] = col[1]; tC[k][2] = col[2];
        }
        mesh.pushRibbon(tPts, segs + 1, tW, tC, tA, this.eye);
      }

      // Draw 80~110 curved long-range axons
      const axonCtrlWorld = [];
      for (let i = 0; i < this.axons.length; i++) {
        const ax = this.axons[i];
        const aP = somaWorld[ax.a];
        const bP = somaWorld[ax.b];
        const c1 = [ax.ctrl1[0] * cs - ax.ctrl1[2] * sn, ax.ctrl1[1], ax.ctrl1[0] * sn + ax.ctrl1[2] * cs];
        const c2 = [ax.ctrl2[0] * cs - ax.ctrl2[2] * sn, ax.ctrl2[1], ax.ctrl2[0] * sn + ax.ctrl2[2] * cs];
        axonCtrlWorld.push({ c1, c2 });
        const col = ax.colorMix > 0.75 ? [0.98, 0.70, 0.26] : [0.08, 0.78, 0.98];
        const actBoost = Math.max(this.somas[ax.a].activation, this.somas[ax.b].activation) * 0.16;
        const segs = 14;
        for (let k = 0; k <= segs; k++) {
          const u = k / segs;
          const pt = M.bezier4(aP, c1, c2, bP, u);
          aPts[k][0] = pt[0]; aPts[k][1] = pt[1]; aPts[k][2] = pt[2];
          aW[k] = 0.0028;
          aA[k] = (0.20 + actBoost) * Math.pow(Math.sin(Math.PI * u), 0.7);
          aC[k][0] = col[0]; aC[k][1] = col[1]; aC[k][2] = col[2];
        }
        mesh.pushRibbon(aPts, segs + 1, aW, aC, aA, this.eye);
      }

      // Spontaneous firing + cascading action-potential impulse simulation
      if (tSec >= this._nextImpulseAt && this.somas.length > 0) {
        this._nextImpulseAt = tSec + 0.12 + this._impulseRng() * 0.10;
        const startSoma = Math.floor(this._impulseRng() * this.somas.length);
        const outs = this.somaOutgoing[startSoma];
        if (outs && outs.length > 0) {
          const pick = outs[Math.floor(this._impulseRng() * outs.length)];
          this.somas[startSoma].activation = Math.max(this.somas[startSoma].activation, 0.75);
          this._spawnImpulse(pick.axonIdx, pick.dir, pick.target, 2, false);
        }
      }

      for (let i = 0; i < this.impulsePool.length; i++) {
        const imp = this.impulsePool[i];
        if (!imp.active) continue;
        imp.t += dt / Math.max(0.1, imp.duration);
        if (imp.t >= 1.0) {
          imp.active = false;
          const tgt = this.somas[imp.targetSoma];
          if (tgt) {
            tgt.activation = 1.0;
            if (imp.hopsLeft > 0 && (imp.isRecall || this._impulseRng() < 0.45)) {
              const outs = this.somaOutgoing[imp.targetSoma];
              if (outs && outs.length > 0) {
                const nextPick = outs[Math.floor(this._impulseRng() * outs.length)];
                this._spawnImpulse(nextPick.axonIdx, nextPick.dir, nextPick.target, imp.hopsLeft - 1, imp.isRecall);
              }
            }
          }
          continue;
        }

        const ax = this.axons[imp.axonIdx];
        const aP = somaWorld[ax.a];
        const bP = somaWorld[ax.b];
        const { c1, c2 } = axonCtrlWorld[imp.axonIdx];
        const uHead = imp.dir > 0 ? imp.t : 1.0 - imp.t;
        const headPos = M.bezier4(aP, c1, c2, bP, uHead);
        const headCol = imp.isRecall ? [2.1, 1.55, 0.65] : [1.35, 1.90, 2.10];
        const tailCol = imp.isRecall ? [1.0, 0.72, 0.25] : [0.10, 0.90, 1.00];
        pts.push(headPos, headCol, 0.98, imp.isRecall ? 5.6 : 4.8);

        for (let k = 0; k < 10; k++) {
          const f = k / 9;
          const uu = Math.max(0.0, Math.min(1.0, uHead - imp.dir * k * 0.022));
          const pt = M.bezier4(aP, c1, c2, bP, uu);
          tPts[k][0] = pt[0]; tPts[k][1] = pt[1]; tPts[k][2] = pt[2];
          tW[k] = 0.0070 * (1.0 - f);
          tA[k] = 0.74 * (1.0 - f);
          tC[k][0] = tailCol[0]; tC[k][1] = tailCol[1]; tC[k][2] = tailCol[2];
        }
        mesh.pushRibbon(tPts, 10, tW, tC, tA, this.eye);
      }

      // Real fact nodes embedded as highlighted outer neurons connected to nearest somas
      this._buildRealFactNodes(tSec, cs, sn, false, somaWorld);
    }

    _buildRealFactNodes(tSec, cs, sn, isFiberMode, somaWorld) {
      const M = window.BrainMath;
      const mesh = this._ribbonMesh;
      const pts = this._points;
      const tPts = this._buf12Pts;
      const tW = this._buf12W;
      const tC = this._buf12C;
      const tA = this._buf12A;

      const factCount = this.nodes.filter((n) => n.kind === "fact").length;
      const highDensityFacts = factCount > 60;
      const maxTethers = factCount > 120 ? 2 : (highDensityFacts ? 3 : 5);

      for (let i = 0; i < this.nodes.length; i++) {
        const n = this.nodes[i];
        if (n.kind !== "fact") continue;
        const bornScale = easeOutBack(Math.min(1, (tSec - n.bornAt) / 0.4));
        const isFlashing = n.flashUntil && tSec < n.flashUntil;
        const isHot = n === this.hoverNode || n === this.dragNode || n === this.selectedNode;
        const boost = isFlashing ? 1.28 : isHot ? 1.18 : 1.0;

        // Crisp double ring (single ring when >60 facts to preserve 60fps) + sharp 8px star core
        const rInner = 0.088 * bornScale * boost;
        const rOuter = 0.128 * bornScale * boost;
        this._pushCameraRing(n.pos, rInner, 0.0040, n.color, 0.88, highDensityFacts ? 16 : 24);
        if (!highDensityFacts) {
          this._pushCameraRing(n.pos, rOuter, 0.0026, n.color, 0.45, 24);
        }
        const coreCol = [
          n.color[0] * 0.9 + 0.75,
          n.color[1] * 0.9 + 0.75,
          n.color[2] * 0.9 + 0.75,
        ];
        pts.push(n.pos, coreCol, 0.96, 8.0 * bornScale * boost);

        // Fine tether fibers back to surface anchors (Mode A) or nearest somas (Mode B)
        if (isFiberMode && Array.isArray(n.tetherAnchors)) {
          const tLimit = Math.min(maxTethers, n.tetherAnchors.length);
          for (let ti = 0; ti < tLimit; ti++) {
            const ta = n.tetherAnchors[ti];
            const anc = [ta[0] * cs - ta[2] * sn, ta[1], ta[0] * sn + ta[2] * cs];
            const mid = M.vLerp(anc, n.pos, 0.5);
            const ctrl = M.vAdd(mid, [0, 0.12 * (ti % 2 === 0 ? 1 : -1), 0.08]);
            for (let k = 0; k <= 10; k++) {
              const u = k / 10;
              const pt = M.bezier3(anc, ctrl, n.pos, u);
              tPts[k][0] = pt[0]; tPts[k][1] = pt[1]; tPts[k][2] = pt[2];
              tW[k] = 0.0028;
              tA[k] = (isFlashing ? 0.55 : 0.22) * Math.sin(Math.PI * u);
              tC[k][0] = n.color[0]; tC[k][1] = n.color[1]; tC[k][2] = n.color[2];
            }
            mesh.pushRibbon(tPts, 11, tW, tC, tA, this.eye);
          }
        } else if (!isFiberMode && somaWorld && Array.isArray(n.nearestSomas)) {
          for (let siIdx = 0; siIdx < n.nearestSomas.length; siIdx++) {
            const sp = somaWorld[n.nearestSomas[siIdx]];
            if (!sp) continue;
            const mid = M.vLerp(sp, n.pos, 0.5);
            const ctrl = M.vAdd(mid, [0.10, 0.12 * (siIdx % 2 === 0 ? 1 : -1), 0]);
            for (let k = 0; k <= 10; k++) {
              const u = k / 10;
              const pt = M.bezier3(sp, ctrl, n.pos, u);
              tPts[k][0] = pt[0]; tPts[k][1] = pt[1]; tPts[k][2] = pt[2];
              tW[k] = 0.0030;
              tA[k] = (isFlashing ? 0.62 : 0.28) * Math.sin(Math.PI * u);
              tC[k][0] = n.color[0]; tC[k][1] = n.color[1]; tC[k][2] = n.color[2];
            }
            mesh.pushRibbon(tPts, 11, tW, tC, tA, this.eye);
          }
        }
      }

      // Active recall pulse light streams (uses segmentBezierOnPaths)
      if (this.pulses.length > 0) {
        const alive = [];
        const origin = [0, 0, 0];
        for (let pIdx = 0; pIdx < this.pulses.length; pIdx++) {
          const pulse = this.pulses[pIdx];
          const elapsed = tSec - pulse.start;
          if (elapsed > 2.2) continue;
          alive.push(pulse);

          for (let ti = 0; ti < pulse.targets.length; ti++) {
            const target = pulse.targets[ti];
            if (!this.nodeByKey.has(target.key)) continue;
            const anchors = target.tetherAnchors && target.tetherAnchors.length ? target.tetherAnchors : [[0.7, 0.4, 0.4]];
            const burstCount = Math.min(5, anchors.length);
            for (let bi = 0; bi < burstCount; bi++) {
              const ta = anchors[bi];
              const midAnchor = [ta[0] * cs - ta[2] * sn, ta[1], ta[0] * sn + ta[2] * cs];
              const c1 = M.vScale(midAnchor, 0.55);
              const c2 = M.vAdd(M.vLerp(midAnchor, target.pos, 0.5), [0, 0.14, 0.06]);
              for (let w = 0; w < 2; w++) {
                const localT = elapsed - w * 0.20 - bi * 0.04;
                if (localT >= 0 && localT <= 0.78) {
                  const sProg = (localT / 0.78) * 2.0;
                  const head = M.segmentBezierOnPaths(origin, c1, midAnchor, midAnchor, c2, target.pos, sProg);
                  pts.push(head, [2.1, 1.65, 0.75], 0.96, 4.6);
                  for (let k = 0; k < 6; k++) {
                    const ss = Math.max(0, sProg - k * 0.055);
                    const tp = M.segmentBezierOnPaths(origin, c1, midAnchor, midAnchor, c2, target.pos, ss);
                    tPts[k][0] = tp[0]; tPts[k][1] = tp[1]; tPts[k][2] = tp[2];
                    tW[k] = 0.006 * (1.0 - k / 5);
                    tA[k] = 0.65 * (1.0 - k / 5);
                    tC[k][0] = 0.25; tC[k][1] = 0.92; tC[k][2] = 1.0;
                  }
                  mesh.pushRibbon(tPts, 6, tW, tC, tA, this.eye);
                }
              }
            }
            const waveT = elapsed - 0.75;
            if (waveT >= 0 && waveT <= 0.85) {
              const frac = waveT / 0.85;
              const rad = 0.14 + frac * 0.55;
              this._pushCameraRing(target.pos, rad, 0.004 * (1.0 - frac * 0.6), [1.0, 0.80, 0.35], 0.80 * (1.0 - frac), 28);
            }
          }
        }
        this.pulses = alive;
      }
    }

    _buildFrameGeometry(tSec, dt) {
      this._ribbonMesh.reset();
      this._points.reset();

      if (this.visualMode === "neuron") {
        this._buildNeuronModeGeometry(tSec, dt);
      } else {
        this._buildFiberModeGeometry(tSec);
      }

      // Background deep-space stardust (subtle 2~3px stars)
      const ang = tSec * 0.012;
      const ca = Math.cos(ang), sa = Math.sin(ang);
      const starCol = [0.28, 0.58, 0.88];
      for (let i = 0; i < this.stardust.length; i++) {
        const st = this.stardust[i];
        const bp = st.basePos;
        const rx = bp[0] * ca - bp[2] * sa;
        const rz = bp[0] * sa + bp[2] * ca;
        const aTwinkle = st.alpha * (0.75 + 0.25 * Math.sin(tSec * 0.8 + st.phase));
        this._points.push([rx, bp[1], rz], starCol, aTwinkle, st.size);
      }
    }

    _drawLabels(cssW, cssH, dpr) {
      const lc = this.labelCanvas;
      const ctx = this.labelCtx;
      if (!lc || !ctx) return;
      const tw = Math.max(1, Math.round(cssW * dpr));
      const th = Math.max(1, Math.round(cssH * dpr));
      if (lc.width !== tw || lc.height !== th) {
        lc.width = tw;
        lc.height = th;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, cssW, cssH);

      const M = window.BrainMath;
      const placed = [];
      const overlaps = (x, y, w, h) => {
        for (let i = 0; i < placed.length; i++) {
          const b = placed[i];
          if (x < b.x + b.w && x + w > b.x && y < b.y + b.h && y + h > b.y) return true;
        }
        return false;
      };

      // Draw crisp Chinese labels ONLY for real fact nodes
      const projected = [];
      for (let i = 0; i < this.nodes.length; i++) {
        const n = this.nodes[i];
        if (n.kind !== "fact") continue;
        const p = M.projectToScreen(n.pos, this.view, this.proj, cssW, cssH);
        if (p.behind || p.x < 10 || p.x > cssW - 10 || p.y < 24 || p.y > cssH - 22) continue;
        projected.push({ n, p });
      }
      projected.sort((a, b) => {
        const pa = a.n === this.hoverNode || a.n === this.selectedNode ? 0 : 1;
        const pb = b.n === this.hoverNode || b.n === this.selectedNode ? 0 : 1;
        if (pa !== pb) return pa - pb;
        return a.p.depth - b.p.depth;
      });

      for (let i = 0; i < projected.length; i++) {
        const { n, p } = projected[i];
        const isHot = n === this.hoverNode || n === this.selectedNode;
        if (isHot) {
          ctx.beginPath();
          ctx.arc(p.x, p.y, 15, 0, Math.PI * 2);
          ctx.strokeStyle = "rgba(0, 229, 255, 0.85)";
          ctx.lineWidth = 1.4;
          ctx.stroke();
        }
        const text = String(n.full || n.label || "").slice(0, 10);
        if (!text) continue;
        ctx.font = "12px 'Microsoft YaHei UI', sans-serif";
        const twText = Math.max(44, ctx.measureText(text).width + 10);
        const thText = 18;
        const lx = Math.max(6, Math.min(cssW - twText - 6, p.x - twText * 0.5));
        const ly = p.y + 14;
        if (!isHot && overlaps(lx, ly, twText, thText)) continue;
        placed.push({ x: lx, y: ly, w: twText, h: thText });

        ctx.textAlign = "center";
        ctx.lineWidth = 3.0;
        ctx.lineJoin = "round";
        ctx.strokeStyle = "rgba(4, 10, 22, 0.92)";
        ctx.strokeText(text, lx + twText * 0.5, ly + 13);
        ctx.fillStyle = isHot ? "#ffffff" : "#d8f4ff";
        ctx.fillText(text, lx + twText * 0.5, ly + 13);
      }
    }

    _loop(nowMs) {
      if (this._disposed) return;
      this._rafId = requestAnimationFrame(this._boundLoop);

      const mode = document.body && document.body.dataset ? document.body.dataset.mode : "brain";
      const rect = this.canvas.getBoundingClientRect();
      if (mode !== "brain" || rect.width <= 10 || rect.height <= 10) {
        this._lastMs = nowMs;
        return;
      }

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const targetW = Math.max(1, Math.round(rect.width * dpr));
      const targetH = Math.max(1, Math.round(rect.height * dpr));
      if (this.canvas.width !== targetW || this.canvas.height !== targetH) {
        this.canvas.width = targetW;
        this.canvas.height = targetH;
      }

      const dt = Math.min(0.05, Math.max(0.001, (nowMs - this._lastMs) * 0.001));
      this._lastMs = nowMs;
      const tSec = (nowMs - this._startMs) * 0.001;

      this._fpsFrames++;
      if (nowMs - this._fpsLastMs >= 1000) {
        this.fps = Math.round((this._fpsFrames * 1000) / Math.max(1, nowMs - this._fpsLastMs));
        this._fpsFrames = 0;
        this._fpsLastMs = nowMs;
      }

      this.pulseLevel *= 0.95;
      if (this.pulseLevel < 0.001) this.pulseLevel = 0;
      this.currentAmp = 0.09 + 0.08 * this.pulseLevel;

      if (!this.pointerState || this.pointerState.mode !== "orbit") {
        this.yaw += this.velYaw;
        this.pitch = Math.max(-1.2, Math.min(1.2, this.pitch + this.velPitch));
        this.velYaw *= 0.92;
        this.velPitch *= 0.92;
        if (Math.abs(this.velYaw) < 0.00005) this.velYaw = 0;
        if (Math.abs(this.velPitch) < 0.00005) this.velPitch = 0;
      }

      const cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
      this.eye = [
        this.dist * cp * Math.sin(this.yaw),
        this.dist * sp,
        this.dist * cp * Math.cos(this.yaw),
      ];
      const M = window.BrainMath;
      this.view = M.mat4LookAt(this.eye, this.center, [0, 1, 0]);
      this.proj = M.mat4Perspective(this.fov, targetW / Math.max(1, targetH), 0.1, 100.0);

      this._physAcc += dt;
      let steps = 0;
      while (this._physAcc >= 1 / 60 && steps < 2) {
        this._stepPhysics(tSec);
        this._physAcc -= 1 / 60;
        steps++;
      }
      if (steps === 2 && this._physAcc > 0.05) this._physAcc = 0;

      this._buildFrameGeometry(tSec, dt);
      this._rebuildBloomTargets(targetW, targetH);

      const gl = this.gl;
      let drawCalls = 0;
      if (this.bloomEnabled && this.sceneRT && this.halfRT0 && this.halfRT1 && this.quarterRT0 && this.quarterRT1) {
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.sceneRT.fbo);
        gl.viewport(0, 0, this.sceneRT.w, this.sceneRT.h);
        drawCalls += this._renderScene(tSec, this.sceneRT.h);

        gl.disable(gl.DEPTH_TEST);
        gl.disable(gl.BLEND);
        gl.depthMask(false);
        gl.bindVertexArray(this.quadVao);

        // Bright pass (strict threshold 0.85 so normal fine fibers stay razor-sharp!)
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.halfRT0.fbo);
        gl.viewport(0, 0, this.halfRT0.w, this.halfRT0.h);
        gl.useProgram(this.progBright);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.sceneRT.tex);
        gl.uniform1i(this.uBright.tex, 0);
        gl.uniform1f(this.uBright.threshold, 0.85);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        drawCalls++;

        gl.useProgram(this.progBlur);
        gl.uniform1i(this.uBlur.tex, 0);

        gl.bindFramebuffer(gl.FRAMEBUFFER, this.halfRT1.fbo);
        gl.viewport(0, 0, this.halfRT1.w, this.halfRT1.h);
        gl.bindTexture(gl.TEXTURE_2D, this.halfRT0.tex);
        gl.uniform2f(this.uBlur.dir, 1.5 / this.halfRT0.w, 0.0);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        drawCalls++;

        gl.bindFramebuffer(gl.FRAMEBUFFER, this.halfRT0.fbo);
        gl.viewport(0, 0, this.halfRT0.w, this.halfRT0.h);
        gl.bindTexture(gl.TEXTURE_2D, this.halfRT1.tex);
        gl.uniform2f(this.uBlur.dir, 0.0, 1.5 / this.halfRT1.h);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        drawCalls++;

        // Quarter downsample with threshold 0.25
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.quarterRT1.fbo);
        gl.viewport(0, 0, this.quarterRT1.w, this.quarterRT1.h);
        gl.useProgram(this.progBright);
        gl.bindTexture(gl.TEXTURE_2D, this.halfRT0.tex);
        gl.uniform1i(this.uBright.tex, 0);
        gl.uniform1f(this.uBright.threshold, 0.25);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        drawCalls++;

        gl.useProgram(this.progBlur);
        gl.uniform1i(this.uBlur.tex, 0);
        for (let r = 0; r < 2; r++) {
          gl.bindFramebuffer(gl.FRAMEBUFFER, this.quarterRT0.fbo);
          gl.viewport(0, 0, this.quarterRT0.w, this.quarterRT0.h);
          gl.bindTexture(gl.TEXTURE_2D, this.quarterRT1.tex);
          gl.uniform2f(this.uBlur.dir, 1.5 / this.quarterRT1.w, 0.0);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
          drawCalls++;

          gl.bindFramebuffer(gl.FRAMEBUFFER, this.quarterRT1.fbo);
          gl.viewport(0, 0, this.quarterRT1.w, this.quarterRT1.h);
          gl.bindTexture(gl.TEXTURE_2D, this.quarterRT0.tex);
          gl.uniform2f(this.uBlur.dir, 0.0, 1.5 / this.quarterRT0.h);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
          drawCalls++;
        }

        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, targetW, targetH);
        gl.useProgram(this.progComposite);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.sceneRT.tex);
        gl.uniform1i(this.uComposite.scene, 0);
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_2D, this.halfRT0.tex);
        gl.uniform1i(this.uComposite.bloomA, 1);
        gl.activeTexture(gl.TEXTURE2);
        gl.bindTexture(gl.TEXTURE_2D, this.quarterRT1.tex);
        gl.uniform1i(this.uComposite.bloomB, 2);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        drawCalls++;

        gl.activeTexture(gl.TEXTURE0);
        gl.bindVertexArray(null);
        gl.enable(gl.DEPTH_TEST);
        gl.enable(gl.BLEND);
        gl.depthMask(true);
      } else {
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, targetW, targetH);
        drawCalls += this._renderScene(tSec, targetH);
      }

      this._lastDrawCalls = drawCalls;
      this._drawLabels(rect.width, rect.height, dpr);

      if (this.hudEl && nowMs - this._hudLastMs >= 250) {
        this._hudLastMs = nowMs;
        const factCount = Math.max(0, this.nodes.length - 1);
        if (this.visualMode === "neuron") {
          const totalBranches = this.dendrites.length + this.axons.length;
          this.hudEl.textContent = `3D NEURON · 神经元 ${this.somas.length} · 树突/轴突 ${totalBranches} · 记忆 ${factCount} · FPS ${this.fps}`;
        } else {
          this.hudEl.textContent = `3D FIBER · 光纤 ${this.fibers.length} · 突触连线 ${this.synEdges.length} · 记忆 ${factCount} · FPS ${this.fps}`;
        }
      }
    }

    _renderScene(tSec, viewH) {
      const gl = this.gl;
      let drawCalls = 0;
      gl.clearColor(0.005, 0.011, 0.025, 1.0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

      gl.enable(gl.DEPTH_TEST);

      // Tiny glowing translucent Fresnel singularity ONLY in fiber mode (radius 0.16, never an opaque disk!)
      if (this.visualMode === "fiber") {
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE);
        gl.depthMask(false);
        gl.enable(gl.CULL_FACE);
        gl.useProgram(this.progCore);
        gl.uniformMatrix4fv(this.uCore.view, false, this.view);
        gl.uniformMatrix4fv(this.uCore.proj, false, this.proj);
        gl.uniform1f(this.uCore.time, tSec);
        gl.uniform1f(this.uCore.amp, this.currentAmp);
        gl.uniform1f(this.uCore.radius, 0.16);
        gl.uniform3fv(this.uCore.eye, this.eye);
        gl.uniform1f(this.uCore.pulse, this.pulseLevel);
        gl.bindVertexArray(this.coreVao);
        gl.drawElements(gl.TRIANGLES, this.coreIndexCount, gl.UNSIGNED_SHORT, 0);
        gl.disable(gl.CULL_FACE);
        drawCalls++;
      }

      // Additive transparent fibers, dendrites, axons, rings & sharp pinpoint stars
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.depthMask(false);

      if (this._ribbonMesh.count > 0) {
        gl.useProgram(this.progRibbon);
        gl.uniformMatrix4fv(this.uRibbon.view, false, this.view);
        gl.uniformMatrix4fv(this.uRibbon.proj, false, this.proj);
        gl.bindVertexArray(this.ribbonVao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.ribbonVbo);
        gl.bufferData(gl.ARRAY_BUFFER, this._ribbonMesh.data.subarray(0, this._ribbonMesh.count * 7), gl.DYNAMIC_DRAW);
        gl.drawArrays(gl.TRIANGLES, 0, this._ribbonMesh.count);
        drawCalls++;
      }

      if (this._points.count > 0) {
        gl.useProgram(this.progPoints);
        gl.uniformMatrix4fv(this.uPoints.view, false, this.view);
        gl.uniformMatrix4fv(this.uPoints.proj, false, this.proj);
        gl.uniform1f(this.uPoints.pointScale, (this.canvas.height / 800.0) * 7.2);
        gl.bindVertexArray(this.pointsVao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.pointsVbo);
        gl.bufferData(gl.ARRAY_BUFFER, this._points.data.subarray(0, this._points.count * 8), gl.DYNAMIC_DRAW);
        gl.drawArrays(gl.POINTS, 0, this._points.count);
        drawCalls++;
      }

      gl.bindVertexArray(null);
      gl.depthMask(true);
      return drawCalls;
    }

    dispose() {
      if (this._disposed) return;
      this._disposed = true;
      if (this._rafId) cancelAnimationFrame(this._rafId);
      if (this._onPointerDown) this.canvas.removeEventListener("pointerdown", this._onPointerDown);
      if (this._onPointerMove) this.canvas.removeEventListener("pointermove", this._onPointerMove);
      if (this._onPointerUp) {
        this.canvas.removeEventListener("pointerup", this._onPointerUp);
        this.canvas.removeEventListener("pointercancel", this._onPointerUp);
        window.removeEventListener("pointerup", this._onPointerUp);
      }
      if (this._onWheel) this.canvas.removeEventListener("wheel", this._onWheel);
      if (this._modeBtns) {
        for (const btn of this._modeBtns) {
          btn.removeEventListener("pointerdown", this._onModeBtnStop);
          btn.removeEventListener("click", this._onModeBtnClick);
        }
      }
      const gl = this.gl;
      if (gl) {
        this._destroyBloomTargets();
        if (this.quadVao) gl.deleteVertexArray(this.quadVao);
        if (this.progBright) gl.deleteProgram(this.progBright);
        if (this.progBlur) gl.deleteProgram(this.progBlur);
        if (this.progComposite) gl.deleteProgram(this.progComposite);
        if (this.coreVao) gl.deleteVertexArray(this.coreVao);
        if (this.coreVbo) gl.deleteBuffer(this.coreVbo);
        if (this.coreIbo) gl.deleteBuffer(this.coreIbo);
        if (this.ribbonVao) gl.deleteVertexArray(this.ribbonVao);
        if (this.ribbonVbo) gl.deleteBuffer(this.ribbonVbo);
        if (this.pointsVao) gl.deleteVertexArray(this.pointsVao);
        if (this.pointsVbo) gl.deleteBuffer(this.pointsVbo);
        if (this.progCore) gl.deleteProgram(this.progCore);
        if (this.progRibbon) gl.deleteProgram(this.progRibbon);
        if (this.progPoints) gl.deleteProgram(this.progPoints);
      }
    }
  }

  /* Preserved 2D Crisp Fine-Line Fallback Graph */
  class BrainGraph2D {
    constructor(canvas, onSelect) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.onSelect = onSelect;
      this.mode = "2d";
      this.visualMode = "fiber";
      this.nodes = [];
      this.edges = [];
      this.drag = null;
      this.hover = null;
      this._flashMap = new Map();
      this._disposed = false;
      this._rafId = 0;

      const labelCanvas = document.getElementById("brain-label-canvas");
      if (labelCanvas) labelCanvas.style.display = "none";
      const hudEl = document.getElementById("brain-hud");
      if (hudEl) hudEl.textContent = "2D FALLBACK CORTEX";

      this._bind();
      this._loop = this._loop.bind(this);
      this._rafId = requestAnimationFrame(this._loop);
    }

    setVisualMode(mode) {
      this.visualMode = mode === "neuron" ? "neuron" : "fiber";
    }

    getVisualMode() {
      return this.visualMode;
    }

    setFacts(facts) {
      const w = this.canvas.width || 600, h = this.canvas.height || 400;
      const cx = w / 2, cy = h / 2;
      const nodes = [{ id: "hub", label: "CORE", type: "hub", x: cx, y: cy, vx: 0, vy: 0, r: 8, fixed: true }];
      const edges = [];
      const cats = {};

      (facts || []).forEach((f, idx) => {
        const cat = f.category || "general";
        if (!cats[cat]) {
          const ang = Object.keys(cats).length * 1.45;
          cats[cat] = { id: `cat_${cat}`, label: cat.toUpperCase(), type: cat, x: cx + Math.cos(ang) * 110, y: cy + Math.sin(ang) * 90, vx: 0, vy: 0, r: 6 };
          nodes.push(cats[cat]);
          edges.push({ a: nodes[0], b: cats[cat], len: 115 });
        }
        const a2 = idx * 0.9;
        const n = { id: `f_${f.id}`, factId: f.id, label: f.content.slice(0, 16), full: f.content, type: cat, x: cats[cat].x + Math.cos(a2) * 65, y: cats[cat].y + Math.sin(a2) * 65, vx: 0, vy: 0, r: 5 };
        nodes.push(n);
        edges.push({ a: cats[cat], b: n, len: 70 });
      });
      this.nodes = nodes;
      this.edges = edges;
    }

    pulseRecall(factIds) {
      const until = performance.now() + 1400;
      (factIds || []).forEach((fid) => this._flashMap.set(`f_${fid}`, until));
    }

    _bind() {
      const pos = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        return { x: (e.clientX - rect.left) * (this.canvas.width / Math.max(1, rect.width)), y: (e.clientY - rect.top) * (this.canvas.height / Math.max(1, rect.height)) };
      };
      this._onDown = (e) => {
        const p = pos(e);
        const hit = this.nodes.find((n) => Math.hypot(n.x - p.x, n.y - p.y) < n.r + 12);
        if (hit) {
          this.drag = hit;
          if (hit.factId && this.onSelect) this.onSelect(hit);
        }
      };
      this._onMove = (e) => {
        const p = pos(e);
        if (this.drag && !this.drag.fixed) { this.drag.x = p.x; this.drag.y = p.y; this.drag.vx = 0; this.drag.vy = 0; }
        this.hover = this.nodes.find((n) => Math.hypot(n.x - p.x, n.y - p.y) < n.r + 12) || null;
      };
      this._onUp = () => { this.drag = null; };
      this.canvas.addEventListener("mousedown", this._onDown);
      this.canvas.addEventListener("mousemove", this._onMove);
      window.addEventListener("mouseup", this._onUp);
    }

    _step() {
      const w = this.canvas.width, h = this.canvas.height;
      const cx = w / 2, cy = h / 2;
      if (this.nodes.length && this.nodes[0].fixed) { this.nodes[0].x = cx; this.nodes[0].y = cy; }
      for (let i = 0; i < this.nodes.length; i++) {
        for (let j = i + 1; j < this.nodes.length; j++) {
          const a = this.nodes[i], b = this.nodes[j];
          const dx = b.x - a.x, dy = b.y - a.y;
          const d = Math.max(12, Math.hypot(dx, dy));
          const rep = 900 / (d * d);
          if (!a.fixed && a !== this.drag) { a.vx -= (dx / d) * rep; a.vy -= (dy / d) * rep; }
          if (!b.fixed && b !== this.drag) { b.vx += (dx / d) * rep; b.vy += (dy / d) * rep; }
        }
      }
      for (const e of this.edges) {
        const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y;
        const d = Math.max(1, Math.hypot(dx, dy));
        const f = (d - e.len) * 0.015;
        if (!e.a.fixed && e.a !== this.drag) { e.a.vx += (dx / d) * f; e.a.vy += (dy / d) * f; }
        if (!e.b.fixed && e.b !== this.drag) { e.b.vx -= (dx / d) * f; e.b.vy -= (dy / d) * f; }
      }
      for (const n of this.nodes) {
        if (n.fixed || n === this.drag) continue;
        n.vx *= 0.86; n.vy *= 0.86;
        n.x = Math.max(24, Math.min(w - 24, n.x + n.vx));
        n.y = Math.max(24, Math.min(h - 24, n.y + n.vy));
      }
    }

    _loop() {
      if (this._disposed) return;
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width > 10 && rect.height > 10) {
        if (Math.abs(this.canvas.width - rect.width) > 2 || Math.abs(this.canvas.height - rect.height) > 2) {
          this.canvas.width = rect.width; this.canvas.height = rect.height;
        }
        this._step();
        const ctx = this.ctx;
        const now = performance.now();
        ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
        for (const e of this.edges) {
          ctx.strokeStyle = "rgba(0, 229, 255, 0.28)";
          ctx.lineWidth = 1.0;
          ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
        }
        for (const n of this.nodes) {
          const col = CAT_COLORS[n.type] || "#38bdf8";
          const isFlash = (this._flashMap.get(n.id) || 0) > now;
          const rr = n.r + (this.hover === n || isFlash ? 3 : 0);
          ctx.beginPath(); ctx.arc(n.x, n.y, rr + 3, 0, Math.PI * 2);
          ctx.strokeStyle = col; ctx.lineWidth = 1.2; ctx.stroke();
          ctx.beginPath(); ctx.arc(n.x, n.y, Math.max(2.5, rr * 0.45), 0, Math.PI * 2);
          ctx.fillStyle = "#e6faff"; ctx.fill();
          if (n.factId) {
            ctx.font = "11px 'Microsoft YaHei UI', sans-serif";
            ctx.fillStyle = "#d8f4ff";
            ctx.textAlign = "center";
            ctx.fillText(n.label, n.x, n.y + rr + 14);
          }
        }
      }
      this._rafId = requestAnimationFrame(this._loop);
    }

    dispose() {
      if (this._disposed) return;
      this._disposed = true;
      if (this._rafId) cancelAnimationFrame(this._rafId);
      if (this._onDown) this.canvas.removeEventListener("mousedown", this._onDown);
      if (this._onMove) this.canvas.removeEventListener("mousemove", this._onMove);
      if (this._onUp) window.removeEventListener("mouseup", this._onUp);
    }
  }

  class BrainGraph {
    constructor(canvas, onSelect) {
      let impl = null;
      try {
        const gl = canvas && canvas.getContext
          ? canvas.getContext("webgl2", { antialias: true, alpha: true, premultipliedAlpha: true })
          : null;
        if (gl) {
          impl = new BrainGraph3D(canvas, onSelect, gl);
        }
      } catch (err) {
        console.warn("[BrainGraph] WebGL2 init failed, falling back to 2D:", err);
      }
      if (!impl) {
        impl = new BrainGraph2D(canvas, onSelect);
      }
      this._impl = impl;
      this.mode = impl.mode;
      window.__brainStats = () => (this.getStats ? this.getStats() : null);
    }

    setFacts(facts) {
      return this._impl.setFacts(facts);
    }

    pulseRecall(factIds) {
      if (typeof this._impl.pulseRecall === "function") {
        return this._impl.pulseRecall(factIds);
      }
    }

    setVisualMode(mode) {
      if (typeof this._impl.setVisualMode === "function") {
        return this._impl.setVisualMode(mode);
      }
    }

    getVisualMode() {
      return typeof this._impl.getVisualMode === "function" ? this._impl.getVisualMode() : "fiber";
    }

    getStats() {
      return typeof this._impl.getStats === "function" ? this._impl.getStats() : null;
    }

    dispose() {
      if (typeof this._impl.dispose === "function") {
        this._impl.dispose();
      }
    }
  }

  window.BrainGraph3D = BrainGraph3D;
  window.BrainGraph2D = BrainGraph2D;
  window.BrainGraph = BrainGraph;
})();
