/* J.A.R.V.I.S. 3D WebGL2 Neural Cortex Graph + 2D Fallback */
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
        const x = Math.cos(phi) * sinT;
        const y = cosT;
        const z = Math.sin(phi) * sinT;
        positions.push(x, y, z);
      }
    }
    const stride = lonBands + 1;
    for (let lat = 0; lat < latBands; lat++) {
      for (let lon = 0; lon < lonBands; lon++) {
        const a = lat * stride + lon;
        const b = a + stride;
        indices.push(a, b, a + 1);
        indices.push(b, b + 1, a + 1);
      }
    }
    return {
      positions: new Float32Array(positions),
      indices: new Uint16Array(indices),
    };
  }

  class DynamicMesh {
    constructor(initialCapacity) {
      this.capacity = Math.max(1024, initialCapacity || 60000);
      this.data = new Float32Array(this.capacity * 7);
      this.count = 0;
      this._left = [];
      this._right = [];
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

    pushTri(p1, c1, a1, p2, c2, a2, p3, c3, a3) {
      this._ensure(3);
      const d = this.data;
      let o = this.count * 7;
      d[o] = p1[0]; d[o + 1] = p1[1]; d[o + 2] = p1[2];
      d[o + 3] = c1[0]; d[o + 4] = c1[1]; d[o + 5] = c1[2]; d[o + 6] = a1;
      o += 7;
      d[o] = p2[0]; d[o + 1] = p2[1]; d[o + 2] = p2[2];
      d[o + 3] = c2[0]; d[o + 4] = c2[1]; d[o + 5] = c2[2]; d[o + 6] = a2;
      o += 7;
      d[o] = p3[0]; d[o + 1] = p3[1]; d[o + 2] = p3[2];
      d[o + 3] = c3[0]; d[o + 4] = c3[1]; d[o + 5] = c3[2]; d[o + 6] = a3;
      this.count += 3;
    }

    pushRibbon(pts, widths, colors, alphas, eye) {
      const n = pts.length;
      if (n < 2) return;
      const M = window.BrainMath;
      while (this._left.length < n) {
        this._left.push([0, 0, 0]);
        this._right.push([0, 0, 0]);
      }
      for (let i = 0; i < n; i++) {
        const pPrev = pts[i > 0 ? i - 1 : 0];
        const pNext = pts[i < n - 1 ? i + 1 : n - 1];
        const pCur = pts[i];
        const tangent = M.vNorm(M.vSub(pNext, pPrev));
        const viewDir = M.vNorm(M.vSub(eye, pCur));
        let side = M.vCross(tangent, viewDir);
        if (M.vLen(side) < 1e-4) side = M.vCross(tangent, [0, 1, 0]);
        if (M.vLen(side) < 1e-4) side = [1, 0, 0];
        const sn = M.vNorm(side);
        const hw = widths[i];
        const sx = sn[0] * hw, sy = sn[1] * hw, sz = sn[2] * hw;
        const L = this._left[i];
        const R = this._right[i];
        L[0] = pCur[0] + sx; L[1] = pCur[1] + sy; L[2] = pCur[2] + sz;
        R[0] = pCur[0] - sx; R[1] = pCur[1] - sy; R[2] = pCur[2] - sz;
      }
      this._ensure((n - 1) * 6);
      for (let i = 0; i < n - 1; i++) {
        const l0 = this._left[i], l1 = this._left[i + 1];
        const r0 = this._right[i], r1 = this._right[i + 1];
        const c0 = colors[i], c1 = colors[i + 1];
        const a0 = alphas[i], a1 = alphas[i + 1];
        this.pushTri(l0, c0, a0, l1, c1, a1, r0, c0, a0);
        this.pushTri(r0, c0, a0, l1, c1, a1, r1, c1, a1);
      }
    }
  }

  class DynamicPoints {
    constructor(initialCapacity) {
      this.capacity = Math.max(512, initialCapacity || 20000);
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
  gl_PointSize = clamp(a_size * u_pointScale / max(0.15, -vp.z), 1.0, 90.0);
}`;

  const POINTS_FS = `#version 300 es
precision highp float;
in vec3 v_color;
in float v_alpha;
out vec4 outColor;
void main(){
  vec2 uv = gl_PointCoord - vec2(0.5);
  float d = length(uv) * 2.0;
  float a = exp(-d * d * 4.5) * v_alpha;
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
out float v_disp;
float dispFactor(vec3 p, float t){
  return 1.0 + u_amp * (0.50*sin(p.x*3.3 + t*1.3)*sin(p.y*2.9 + t*1.1)
                      + 0.30*sin(p.z*4.3 - t*1.6)*sin(p.x*3.7 + t*0.7)
                      + 0.20*sin(p.x*6.1 + p.y*5.3 - p.z*4.7 + t*2.2));
}
vec3 surface(vec3 dir){
  vec3 p = normalize(dir);
  return p * (u_radius * dispFactor(p, u_time));
}
void main(){
  vec3 p = normalize(a_pos);
  vec3 upRef = abs(p.y) < 0.9 ? vec3(0.0,1.0,0.0) : vec3(1.0,0.0,0.0);
  vec3 t1 = normalize(cross(upRef, p));
  vec3 t2 = normalize(cross(p, t1));
  vec3 v0 = surface(p);
  vec3 va = surface(normalize(p + 0.015*t1));
  vec3 vb = surface(normalize(p + 0.015*t2));
  vec3 n = cross(va - v0, vb - v0);
  if (length(n) < 1e-8) { n = p; } else { n = normalize(n); if (dot(n, p) < 0.0) n = -n; }
  v_normal = n;
  v_disp = length(v0);
  v_worldPos = v0;
  gl_Position = u_proj * u_view * vec4(v_worldPos, 1.0);
}`;

  const CORE_FS = `#version 300 es
precision highp float;
in vec3 v_normal;
in vec3 v_worldPos;
in float v_disp;
uniform vec3 u_eye;
uniform float u_time;
uniform float u_hull;
uniform float u_pulse;
out vec4 outColor;
void main(){
  vec3 N = normalize(v_normal);
  vec3 V = normalize(u_eye - v_worldPos);
  float ndv = max(dot(N, V), 0.0);
  float rim = pow(1.0 - ndv, 2.0);
  vec3 cyan = vec3(0.00, 0.88, 1.00);
  vec3 amber = vec3(0.98, 0.70, 0.26);
  float m = 0.35 + 0.30*sin(v_worldPos.x*3.0 + v_worldPos.y*2.5 + u_time*0.9);
  vec3 base = mix(cyan, amber, clamp(m, 0.0, 1.0));
  if (u_hull > 0.5) {
    float h = pow(rim, 1.6) * 0.55;
    outColor = vec4(cyan * h * (1.0 + u_pulse), h);
    return;
  }
  vec3 lightDir = normalize(vec3(0.5, 0.8, 0.6));
  float diff = max(dot(N, lightDir), 0.0);
  vec3 col = base * (0.35 + 0.55*diff) + mix(cyan, amber, 0.35) * rim * (1.5 + u_pulse*1.2) + vec3(0.75,0.95,1.0)*pow(diff, 8.0)*0.25;
  outColor = vec4(col, 1.0);
}`;

  class BrainGraph3D {
    constructor(canvas, onSelect, gl) {
      if (!window.BrainMath) {
        throw new Error("BrainMath is required for BrainGraph3D");
      }
      this.canvas = canvas;
      this.gl = gl;
      this.onSelect = onSelect;
      this.mode = "webgl3d";
      this.labelCanvas = document.getElementById("brain-label-canvas");
      this.labelCtx = this.labelCanvas ? this.labelCanvas.getContext("2d") : null;
      this.hudEl = document.getElementById("brain-hud");

      this.nodes = [];
      this.nodeByKey = new Map();
      this.edges = [];
      this.hoverNode = null;
      this.selectedNode = null;
      this.dragNode = null;
      this.dragTarget = null;
      this.pointerState = null;

      // Camera
      this.yaw = 0.45;
      this.pitch = 0.22;
      this.dist = 8.2;
      this.fov = (45 * Math.PI) / 180;
      this.center = [0, 0, 0];
      this.velYaw = 0;
      this.velPitch = 0;
      this.eye = [0, 0, 8.2];
      this.view = window.BrainMath.mat4LookAt(this.eye, this.center, [0, 1, 0]);
      this.proj = window.BrainMath.mat4Perspective(this.fov, 1.5, 0.1, 100.0);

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
      this.currentAmp = 0.11;
      this._disposed = false;
      this._rafId = 0;

      // Reusable arrays
      this._ribbonMesh = new DynamicMesh(60000);
      this._points = new DynamicPoints(20000);
      this._tmpPts11 = Array.from({ length: 11 }, () => [0, 0, 0]);
      this._tmpW11 = new Float32Array(11);
      this._tmpC11 = Array.from({ length: 11 }, () => [0, 0, 0]);
      this._tmpA11 = new Float32Array(11);
      this._tmpPts21 = Array.from({ length: 21 }, () => [0, 0, 0]);
      this._tmpW21 = new Float32Array(21);
      this._tmpC21 = Array.from({ length: 21 }, () => [0, 0, 0]);
      this._tmpA21 = new Float32Array(21);
      this._ringPts13 = Array.from({ length: 13 }, () => [0, 0, 0]);
      this._ringW13 = new Float32Array(13);
      this._ringC13 = Array.from({ length: 13 }, () => [0, 0, 0]);
      this._ringA13 = new Float32Array(13);
      this._tips = [];

      this._initGL();
      this._initPseudopods();
      this._initStardust();
      this.setFacts([]);
      this._bindEvents();

      this._boundLoop = this._loop.bind(this);
      this._rafId = requestAnimationFrame(this._boundLoop);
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
        hull: gl.getUniformLocation(this.progCore, "u_hull"),
        pulse: gl.getUniformLocation(this.progCore, "u_pulse"),
      };

      const sphere = createSphereMesh(96, 96);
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
    }

    _initPseudopods() {
      const M = window.BrainMath;
      const dirs = M.fibonacciSphere(96);
      const rng = M.mulberry32(20261227);
      const cyan = [0.0, 0.88, 1.0];
      const amber = [0.98, 0.70, 0.26];
      const tipColor = [0.75, 0.98, 1.0];
      this.pseudopods = dirs.map((d, i) => {
        const ref = Math.abs(d[1]) < 0.85 ? [0, 1, 0] : [1, 0, 0];
        let bend = M.vNorm(M.vCross(d, ref));
        if (rng() < 0.5) bend = M.vScale(bend, -1);
        const mixT = (i % 3) * 0.4;
        return {
          dir: d,
          bendDir: bend,
          phase: rng() * Math.PI * 2,
          omega: 0.5 + rng() * 1.1,
          L0: 0.38 + rng() * 0.48,
          rootColor: M.vLerp(cyan, amber, mixT),
          tipColor: tipColor,
        };
      });
    }

    _initStardust() {
      const M = window.BrainMath;
      const rng = M.mulberry32(777);
      this.stardust = [];
      for (let i = 0; i < 260; i++) {
        const u = rng() * 2 - 1;
        const theta = rng() * Math.PI * 2;
        const rShell = 7.0 + rng() * 11.0;
        const sr = Math.sqrt(Math.max(0, 1 - u * u));
        this.stardust.push({
          basePos: [Math.cos(theta) * sr * rShell, u * rShell, Math.sin(theta) * sr * rShell],
          alpha: 0.12 + rng() * 0.16,
          size: 4.0 + rng() * 6.0,
          phase: rng() * Math.PI * 2,
        });
      }
    }

    setFacts(facts) {
      const M = window.BrainMath;
      const nowSec = (performance.now() - this._startMs) * 0.001;
      const prevMap = this.nodeByKey || new Map();
      const nextMap = new Map();
      const nodes = [];
      const edges = [];

      let hub = prevMap.get("hub");
      if (!hub) {
        hub = {
          key: "hub",
          id: "hub",
          kind: "hub",
          type: "hub",
          category: "hub",
          label: "NEURAL CORE",
          full: "NEURAL CORE",
          color: hexToRgb01(CAT_COLORS.hub),
          pos: [0, 0, 0],
          vel: [0, 0, 0],
          anchor: [0, 0, 0],
          fixed: true,
          restScale: 1,
          bornAt: nowSec - 1,
          seed: 0.1,
          flashUntil: 0,
        };
      }
      nodes.push(hub);
      nextMap.set("hub", hub);

      const list = Array.isArray(facts) ? facts : [];
      const cats = [];
      const catSeen = new Set();
      for (const f of list) {
        const c = (f && f.category) || "general";
        if (!catSeen.has(c)) {
          catSeen.add(c);
          cats.push(c);
        }
      }

      const catDirs = M.fibonacciSphere(Math.max(1, cats.length));
      const catNodes = new Map();
      cats.forEach((cat, idx) => {
        const key = `cat_${cat}`;
        const col = hexToRgb01(CAT_COLORS[cat] || CAT_COLORS.general);
        const baseDir = catDirs[idx] || [1, 0, 0];
        const rng = M.mulberry32((idx + 1) * 9187);
        const dir = M.vNorm([
          baseDir[0] + (rng() - 0.5) * 0.25,
          baseDir[1] + (rng() - 0.5) * 0.25,
          baseDir[2] + (rng() - 0.5) * 0.25,
        ]);
        const anchor = M.vScale(dir, 3.3);
        let cn = prevMap.get(key);
        if (cn) {
          cn.label = String(cat).toUpperCase();
          cn.color = col;
          cn.anchor = anchor;
        } else {
          cn = {
            key,
            id: key,
            kind: "cat",
            type: cat,
            category: cat,
            label: String(cat).toUpperCase(),
            full: String(cat),
            color: col,
            pos: [anchor[0] + (rng() - 0.5) * 0.3, anchor[1] + (rng() - 0.5) * 0.3, anchor[2] + (rng() - 0.5) * 0.3],
            vel: [0, 0, 0],
            anchor,
            fixed: false,
            restScale: 1,
            bornAt: nowSec,
            seed: rng() * 100,
            flashUntil: 0,
          };
        }
        nodes.push(cn);
        nextMap.set(key, cn);
        catNodes.set(cat, cn);
        edges.push({
          a: hub,
          b: cn,
          restLen: 3.0,
          kind: "cat",
          phase: (idx * 0.37) % 1,
          speedBase: 0.16 + ((idx * 17) % 13) * 0.009,
          ctrl: [0, 0, 0],
        });
      });

      list.forEach((f, idx) => {
        if (!f) return;
        const cat = f.category || "general";
        const cn = catNodes.get(cat);
        if (!cn) return;
        const fid = f.id;
        const key = `f_${fid}`;
        const text = String(f.content || "");
        const col = hexToRgb01(CAT_COLORS[cat] || CAT_COLORS.general);
        const rng = M.mulberry32((Number(fid) || idx + 1) * 2654435761);
        const u = rng() * 2 - 1;
        const th = rng() * Math.PI * 2;
        const sr = Math.sqrt(Math.max(0, 1 - u * u));
        const offDir = [Math.cos(th) * sr, u, Math.sin(th) * sr];
        const anchor = M.vAdd(cn.anchor, M.vScale(offDir, 0.7 + ((Number(fid) || idx) % 5) * 0.18));
        let fn = prevMap.get(key);
        if (fn) {
          fn.label = text.slice(0, 16);
          fn.full = text;
          fn.type = cat;
          fn.category = cat;
          fn.color = col;
          fn.anchor = anchor;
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
            pos: M.vAdd(cn.pos, M.vScale(offDir, 0.3)),
            vel: [0, 0, 0],
            anchor,
            fixed: false,
            restScale: 1,
            bornAt: nowSec,
            seed: rng() * 100,
            flashUntil: 0,
          };
        }
        nodes.push(fn);
        nextMap.set(key, fn);
        edges.push({
          a: cn,
          b: fn,
          restLen: 1.05,
          kind: "fact",
          phase: ((idx + 3) * 0.29) % 1,
          speedBase: 0.17 + ((idx * 19) % 11) * 0.01,
          ctrl: [0, 0, 0],
        });
      });

      this.nodes = nodes;
      this.nodeByKey = nextMap;
      this.edges = edges;
      if (this.dragNode && !nextMap.has(this.dragNode.key)) {
        this.dragNode = null;
        this.dragTarget = null;
      }
      if (this.hoverNode && !nextMap.has(this.hoverNode.key)) {
        this.hoverNode = null;
      }
      if (this.selectedNode && !nextMap.has(this.selectedNode.key)) {
        this.selectedNode = null;
      }
    }

    pulseRecall(factIds) {
      const nowSec = (performance.now() - this._startMs) * 0.001;
      const ids = Array.isArray(factIds) ? factIds : [];
      if (!ids.length) return;
      this.pulseLevel = Math.min(1.0, this.pulseLevel + 0.85);
      for (const rawId of ids) {
        const key = String(rawId).startsWith("f_") ? String(rawId) : `f_${rawId}`;
        const n = this.nodeByKey.get(key);
        if (n) {
          n.flashUntil = Math.max(n.flashUntil || 0, nowSec + 1.2);
        }
      }
    }

    getStats() {
      return {
        mode: "webgl3d",
        nodes: this.nodes.length,
        edges: this.edges.length,
        fps: this.fps,
        drawCalls: this._lastDrawCalls,
      };
    }

    _pickNode(cssX, cssY, width, height) {
      const M = window.BrainMath;
      let bestFact = null;
      let bestFactDist = 24;
      let bestAny = null;
      let bestAnyDist = 24;
      for (let i = 0; i < this.nodes.length; i++) {
        const n = this.nodes[i];
        if (n.kind === "hub") continue;
        const proj = M.projectToScreen(n.pos, this.view, this.proj, width, height);
        if (proj.behind) continue;
        const d = Math.hypot(proj.x - cssX, proj.y - cssY);
        if (d < bestAnyDist) {
          bestAnyDist = d;
          bestAny = n;
        }
        if (n.kind === "fact" && d < bestFactDist) {
          bestFactDist = d;
          bestFact = n;
        }
      }
      if (bestFact && (!bestAny || bestFactDist <= bestAnyDist + 5)) {
        return bestFact;
      }
      return bestAny;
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
          const nowSec = (performance.now() - this._startMs) * 0.001;
          ps.hitNode.flashUntil = nowSec + 0.6;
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
      const nodes = this.nodes;
      const nLen = nodes.length;
      const repLimit = Math.min(nLen, 160);

      for (let i = 0; i < repLimit; i++) {
        const a = nodes[i];
        for (let j = i + 1; j < repLimit; j++) {
          const b = nodes[j];
          const dx = b.pos[0] - a.pos[0];
          const dy = b.pos[1] - a.pos[1];
          const dz = b.pos[2] - a.pos[2];
          const d2 = dx * dx + dy * dy + dz * dz;
          const d = Math.max(0.3, Math.sqrt(d2));
          const invD = 1.0 / d;
          const rep = (0.18 / Math.max(d2, 0.09)) * 0.015;
          const fx = dx * invD * rep;
          const fy = dy * invD * rep;
          const fz = dz * invD * rep;
          if (!a.fixed) {
            a.vel[0] -= fx; a.vel[1] -= fy; a.vel[2] -= fz;
          }
          if (!b.fixed) {
            b.vel[0] += fx; b.vel[1] += fy; b.vel[2] += fz;
          }
        }
      }

      for (let i = 0; i < this.edges.length; i++) {
        const e = this.edges[i];
        const a = e.a, b = e.b;
        const dx = b.pos[0] - a.pos[0];
        const dy = b.pos[1] - a.pos[1];
        const dz = b.pos[2] - a.pos[2];
        const d = Math.max(1e-4, Math.hypot(dx, dy, dz));
        const k = e.kind === "cat" ? 0.025 : 0.04;
        const f = (d - e.restLen) * k * 0.5;
        const ux = dx / d, uy = dy / d, uz = dz / d;
        if (!a.fixed) {
          a.vel[0] += ux * f; a.vel[1] += uy * f; a.vel[2] += uz * f;
        }
        if (!b.fixed) {
          b.vel[0] -= ux * f; b.vel[1] -= uy * f; b.vel[2] -= uz * f;
        }
      }

      const dragging = this.dragNode && this.pointerState && this.pointerState.moved && this.dragTarget;
      for (let i = 0; i < nLen; i++) {
        const n = nodes[i];
        if (n.fixed) continue;
        if (dragging && n === this.dragNode) {
          const toTgt = M.vSub(this.dragTarget, n.pos);
          n.vel[0] = (n.vel[0] * 0.5 + toTgt[0] * 0.35) * 0.8;
          n.vel[1] = (n.vel[1] * 0.5 + toTgt[1] * 0.35) * 0.8;
          n.vel[2] = (n.vel[2] * 0.5 + toTgt[2] * 0.35) * 0.8;
          n.pos[0] += n.vel[0];
          n.pos[1] += n.vel[1];
          n.pos[2] += n.vel[2];
          continue;
        }
        // Weak anchor spring
        n.vel[0] += (n.anchor[0] - n.pos[0]) * 0.014 * 0.5;
        n.vel[1] += (n.anchor[1] - n.pos[1]) * 0.014 * 0.5;
        n.vel[2] += (n.anchor[2] - n.pos[2]) * 0.014 * 0.5;
        // Organic gentle drift
        n.vel[0] += Math.sin(tSec * 0.9 + n.seed) * 0.0025;
        n.vel[1] += Math.cos(tSec * 0.7 + n.seed) * 0.0025;
        n.vel[2] += Math.sin(tSec * 1.1 + n.seed * 1.3) * 0.0025;
        // Damping & speed clamp
        n.vel[0] *= 0.91;
        n.vel[1] *= 0.91;
        n.vel[2] *= 0.91;
        const sp = Math.hypot(n.vel[0], n.vel[1], n.vel[2]);
        if (sp > 0.06) {
          const sc = 0.06 / sp;
          n.vel[0] *= sc; n.vel[1] *= sc; n.vel[2] *= sc;
        }
        n.pos[0] += n.vel[0];
        n.pos[1] += n.vel[1];
        n.pos[2] += n.vel[2];
      }
    }

    _buildFrameGeometry(tSec) {
      const M = window.BrainMath;
      const mesh = this._ribbonMesh;
      const pts = this._points;
      mesh.reset();
      pts.reset();
      this._tips.length = 0;

      // 1. 96 pseudopods glued to displaced core surface
      const tmpPts = this._tmpPts11;
      const tmpW = this._tmpW11;
      const tmpC = this._tmpC11;
      const tmpA = this._tmpA11;
      for (let i = 0; i < this.pseudopods.length; i++) {
        const p = this.pseudopods[i];
        const d = p.dir;
        const len = p.L0 * (0.65 + 0.35 * Math.sin(tSec * p.omega + p.phase)) * (1.0 + 0.45 * this.pulseLevel);
        const rRoot = 1.35 * M.coreDisplaceDir(d, tSec, this.currentAmp);
        const bendWave = 0.10 * Math.sin(tSec * 1.4 + p.phase);
        for (let k = 0; k <= 10; k++) {
          const s = k * 0.1;
          const r = rRoot + len * s;
          const b = bendWave * s * s;
          tmpPts[k][0] = d[0] * r + p.bendDir[0] * b;
          tmpPts[k][1] = d[1] * r + p.bendDir[1] * b;
          tmpPts[k][2] = d[2] * r + p.bendDir[2] * b;
          tmpW[k] = 0.020 * (1.0 - s) + 0.003;
          tmpA[k] = 0.80 * (1.0 - s) + 0.18;
          tmpC[k][0] = p.rootColor[0] + (p.tipColor[0] - p.rootColor[0]) * s;
          tmpC[k][1] = p.rootColor[1] + (p.tipColor[1] - p.rootColor[1]) * s;
          tmpC[k][2] = p.rootColor[2] + (p.tipColor[2] - p.rootColor[2]) * s;
        }
        mesh.pushRibbon(tmpPts, tmpW, tmpC, tmpA, this.eye);
        const tip = tmpPts[10];
        pts.push(tip, p.tipColor, 0.5 + 0.5 * Math.sin(tSec * 3.0 + p.phase), 6.5);
      }

      // 2. Category ganglion camera-facing rings (12 segments)
      const camFwd = M.vNorm(M.vSub(this.center, this.eye));
      let camRight = M.vCross(camFwd, [0, 1, 0]);
      if (M.vLen(camRight) < 1e-4) camRight = M.vCross(camFwd, [1, 0, 0]);
      camRight = M.vNorm(camRight);
      const camUp = M.vCross(camRight, camFwd);
      const rPts = this._ringPts13;
      const rW = this._ringW13;
      const rC = this._ringC13;
      const rA = this._ringA13;
      for (let i = 0; i < this.nodes.length; i++) {
        const n = this.nodes[i];
        if (n.kind !== "cat") continue;
        const bornScale = easeOutBack(Math.min(1, (tSec - n.bornAt) / 0.4));
        const rad = 0.14 * bornScale;
        for (let k = 0; k <= 12; k++) {
          const ang = (k / 12) * Math.PI * 2;
          const ca = Math.cos(ang) * rad;
          const sa = Math.sin(ang) * rad;
          rPts[k][0] = n.pos[0] + camRight[0] * ca + camUp[0] * sa;
          rPts[k][1] = n.pos[1] + camRight[1] * ca + camUp[1] * sa;
          rPts[k][2] = n.pos[2] + camRight[2] * ca + camUp[2] * sa;
          rW[k] = 0.011;
          rC[k][0] = n.color[0]; rC[k][1] = n.color[1]; rC[k][2] = n.color[2];
          rA[k] = 0.65;
        }
        mesh.pushRibbon(rPts, rW, rC, rA, this.eye);
      }

      // 3. Curved 20-segment Bezier neural bundles + comet light packets
      const ePts = this._tmpPts21;
      const eW = this._tmpW21;
      const eC = this._tmpC21;
      const eA = this._tmpA21;
      const cyanEdge = [0.0, 0.85, 1.0];
      const amberEdge = [0.98, 0.70, 0.25];
      const packetHeadCol = [0.80, 1.0, 1.0];

      for (let i = 0; i < this.edges.length; i++) {
        const e = this.edges[i];
        const aPos = e.a.pos;
        const bPos = e.b.pos;
        const diff = M.vSub(bPos, aPos);
        const dist = M.vLen(diff);
        const mid = M.vLerp(aPos, bPos, 0.5);
        let outDir = M.vNorm(mid);
        if (M.vLen(outDir) < 1e-4) outDir = [0, 1, 0];
        let tang = M.vNorm(M.vCross(diff, outDir));
        if (M.vLen(tang) < 1e-4) tang = [1, 0, 0];
        const sideSign = i % 2 === 0 ? 1 : -1;
        const arch = M.vAdd(M.vScale(outDir, 0.22 * dist), M.vScale(tang, 0.06 * dist * sideSign));
        const ctrl = M.vAdd(mid, arch);
        e.ctrl = ctrl;

        const tension = Math.min(1.0, Math.abs(dist - e.restLen) / Math.max(0.1, e.restLen));
        const col = M.vLerp(cyanEdge, amberEdge, tension);
        const bornFade = Math.min(1.0, Math.max(0.0, (tSec - e.b.bornAt) / 0.4));
        const wGlow = 0.032 + tension * 0.025;
        const aGlow = (0.13 + tension * 0.20) * bornFade;
        const wCore = 0.009 + tension * 0.006;
        const aCore = (0.55 + tension * 0.40) * bornFade;

        for (let k = 0; k <= 20; k++) {
          const u = k * 0.05;
          const pt = M.bezier3(aPos, ctrl, bPos, u);
          ePts[k][0] = pt[0]; ePts[k][1] = pt[1]; ePts[k][2] = pt[2];
          eW[k] = wGlow;
          eC[k][0] = col[0]; eC[k][1] = col[1]; eC[k][2] = col[2];
          eA[k] = aGlow;
        }
        mesh.pushRibbon(ePts, eW, eC, eA, this.eye);

        for (let k = 0; k <= 20; k++) {
          eW[k] = wCore;
          eA[k] = aCore;
        }
        mesh.pushRibbon(ePts, eW, eC, eA, this.eye);

        // 2 comet light packets per neural bundle
        const speed = e.speedBase + tension * 0.55;
        for (let j = 0; j < 2; j++) {
          const u0 = (tSec * speed + j * 0.5 + e.phase) % 1.0;
          const u1 = (u0 - 0.018 + 1.0) % 1.0;
          const u2 = (u0 - 0.036 + 1.0) % 1.0;
          pts.push(M.bezier3(aPos, ctrl, bPos, u0), packetHeadCol, 0.95 * bornFade, 16.0);
          pts.push(M.bezier3(aPos, ctrl, bPos, u1), col, 0.45 * bornFade, 10.5);
          pts.push(M.bezier3(aPos, ctrl, bPos, u2), col, 0.20 * bornFade, 7.0);
        }
      }

      // 4. Node 3-layer soft glowing point sprites
      for (let i = 0; i < this.nodes.length; i++) {
        const n = this.nodes[i];
        if (n.kind === "hub") continue;
        const bornScale = easeOutBack(Math.min(1, (tSec - n.bornAt) / 0.4));
        const flashing = n.flashUntil && tSec < n.flashUntil ? 1.0 + 0.55 * Math.sin((n.flashUntil - tSec) * 14) : 1.0;
        const isHot = n === this.hoverNode || n === this.dragNode || n === this.selectedNode;
        const kSize = (n.kind === "cat" ? 1.25 : 0.92) * bornScale * flashing * (isHot ? 1.25 : 1.0);
        const brightCore = M.vLerp(n.color, [1.0, 1.0, 1.0], 0.65);
        pts.push(n.pos, n.color, 0.14, 40.0 * kSize);
        pts.push(n.pos, n.color, 0.26, 22.0 * kSize);
        pts.push(n.pos, brightCore, 0.90, 9.5 * kSize);
        if (isHot || (n.flashUntil && tSec < n.flashUntil)) {
          pts.push(n.pos, [0.4, 0.96, 1.0], 0.24, 54.0 * kSize);
        }
      }

      // 5. 260 deep-space stardust particles rotating gently
      const ang = tSec * 0.015;
      const ca = Math.cos(ang), sa = Math.sin(ang);
      const starCol = [0.25, 0.55, 0.85];
      for (let i = 0; i < this.stardust.length; i++) {
        const st = this.stardust[i];
        const bp = st.basePos;
        const rx = bp[0] * ca - bp[2] * sa;
        const rz = bp[0] * sa + bp[2] * ca;
        const aTwinkle = st.alpha * (0.75 + 0.25 * Math.sin(tSec * 0.9 + st.phase));
        pts.push([rx, bp[1], rz], starCol, aTwinkle, st.size);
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

      // Hub title above center
      const hubProj = M.projectToScreen([0, 1.8, 0], this.view, this.proj, cssW, cssH);
      if (!hubProj.behind) {
        ctx.font = "bold 11px Consolas, monospace";
        ctx.fillStyle = "rgba(0, 229, 255, 0.78)";
        ctx.textAlign = "center";
        ctx.fillText("NEURAL CORE", hubProj.x, hubProj.y);
        placed.push({ x: hubProj.x - 44, y: hubProj.y - 12, w: 88, h: 16 });
      }

      // Sort non-hub nodes so hover/selected/cat draw first, then nearer facts
      const projected = [];
      for (let i = 0; i < this.nodes.length; i++) {
        const n = this.nodes[i];
        if (n.kind === "hub") continue;
        const p = M.projectToScreen(n.pos, this.view, this.proj, cssW, cssH);
        if (p.behind || p.x < -30 || p.x > cssW + 30 || p.y < -20 || p.y > cssH + 20) continue;
        projected.push({ n, p });
      }
      projected.sort((a, b) => {
        const pa = a.n === this.hoverNode || a.n === this.selectedNode ? 0 : a.n.kind === "cat" ? 1 : 2;
        const pb = b.n === this.hoverNode || b.n === this.selectedNode ? 0 : b.n.kind === "cat" ? 1 : 2;
        if (pa !== pb) return pa - pb;
        return a.p.depth - b.p.depth;
      });

      let factLabels = 0;
      for (let i = 0; i < projected.length; i++) {
        const { n, p } = projected[i];
        if (n === this.hoverNode || n === this.selectedNode) {
          ctx.beginPath();
          ctx.arc(p.x, p.y, 14, 0, Math.PI * 2);
          ctx.strokeStyle = "rgba(0, 229, 255, 0.80)";
          ctx.lineWidth = 1.4;
          ctx.stroke();
        }
        if (n.kind === "fact" && factLabels >= 30 && n !== this.hoverNode && n !== this.selectedNode) {
          continue;
        }
        const text = n.kind === "cat" ? n.label : String(n.full || n.label || "").slice(0, 8);
        if (!text) continue;
        const estW = Math.max(36, text.length * 10 + 8);
        const estH = 15;
        const lx = p.x - estW * 0.5;
        const ly = p.y + 12;
        if (n !== this.hoverNode && n !== this.selectedNode && overlaps(lx, ly, estW, estH)) {
          continue;
        }
        placed.push({ x: lx, y: ly, w: estW, h: estH });
        ctx.textAlign = "center";
        if (n.kind === "cat") {
          ctx.font = "bold 11px 'Microsoft YaHei UI', sans-serif";
          ctx.fillStyle = "rgba(216, 246, 255, 0.85)";
        } else {
          ctx.font = "11px 'Microsoft YaHei UI', sans-serif";
          ctx.fillStyle = n === this.hoverNode || n === this.selectedNode ? "rgba(232, 252, 255, 0.96)" : "rgba(168, 216, 255, 0.72)";
          factLabels++;
        }
        ctx.fillText(text, p.x, ly + 11);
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

      const dt = Math.min(0.05, Math.max(0, (nowMs - this._lastMs) * 0.001));
      this._lastMs = nowMs;
      const tSec = (nowMs - this._startMs) * 0.001;

      // FPS counter
      this._fpsFrames++;
      if (nowMs - this._fpsLastMs >= 1000) {
        this.fps = Math.round((this._fpsFrames * 1000) / Math.max(1, nowMs - this._fpsLastMs));
        this._fpsFrames = 0;
        this._fpsLastMs = nowMs;
      }

      // Pulse decay & core amplitude
      this.pulseLevel = Math.max(0, this.pulseLevel - dt * 0.85);
      this.currentAmp = 0.11 + 0.08 * this.pulseLevel;

      // Camera inertia when not dragging orbit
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

      // Fixed-step physics accumulator (1/60s, max 2 substeps)
      this._physAcc += dt;
      let steps = 0;
      while (this._physAcc >= 1 / 60 && steps < 2) {
        this._stepPhysics(tSec);
        this._physAcc -= 1 / 60;
        steps++;
      }
      if (steps === 2 && this._physAcc > 0.05) this._physAcc = 0;

      this._buildFrameGeometry(tSec);

      // WebGL2 render pass
      const gl = this.gl;
      let drawCalls = 0;
      gl.viewport(0, 0, targetW, targetH);
      gl.clearColor(0.004, 0.010, 0.022, 1.0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

      // 1. Opaque neural core sphere (writes depth)
      gl.enable(gl.DEPTH_TEST);
      gl.disable(gl.BLEND);
      gl.depthMask(true);
      gl.useProgram(this.progCore);
      gl.uniformMatrix4fv(this.uCore.view, false, this.view);
      gl.uniformMatrix4fv(this.uCore.proj, false, this.proj);
      gl.uniform1f(this.uCore.time, tSec);
      gl.uniform1f(this.uCore.amp, this.currentAmp);
      gl.uniform1f(this.uCore.radius, 1.35);
      gl.uniform3fv(this.uCore.eye, this.eye);
      gl.uniform1f(this.uCore.hull, 0.0);
      gl.uniform1f(this.uCore.pulse, this.pulseLevel);
      gl.bindVertexArray(this.coreVao);
      gl.drawElements(gl.TRIANGLES, this.coreIndexCount, gl.UNSIGNED_SHORT, 0);
      drawCalls++;

      // 2. Additive glow hull + ribbons + point sprites
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.depthMask(false);

      gl.uniform1f(this.uCore.radius, 1.48);
      gl.uniform1f(this.uCore.hull, 1.0);
      gl.drawElements(gl.TRIANGLES, this.coreIndexCount, gl.UNSIGNED_SHORT, 0);
      drawCalls++;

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
        gl.uniform1f(this.uPoints.pointScale, targetH * 0.55);
        gl.bindVertexArray(this.pointsVao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.pointsVbo);
        gl.bufferData(gl.ARRAY_BUFFER, this._points.data.subarray(0, this._points.count * 8), gl.DYNAMIC_DRAW);
        gl.drawArrays(gl.POINTS, 0, this._points.count);
        drawCalls++;
      }

      gl.bindVertexArray(null);
      gl.depthMask(true);
      this._lastDrawCalls = drawCalls;

      this._drawLabels(rect.width, rect.height, dpr);

      if (this.hudEl && nowMs - this._hudLastMs >= 250) {
        this._hudLastMs = nowMs;
        this.hudEl.textContent = `3D CORTEX · 节点 ${this.nodes.length} · 突触 ${this.edges.length} · FPS ${this.fps}`;
      }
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
      const gl = this.gl;
      if (gl) {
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

  /* Preserved 2D Force-Directed Fallback Graph */
  class BrainGraph2D {
    constructor(canvas, onSelect) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.onSelect = onSelect;
      this.mode = "2d";
      this.nodes = [];
      this.edges = [];
      this.drag = null;
      this.hover = null;
      this._flashMap = new Map();
      this._disposed = false;
      this._rafId = 0;

      const labelCanvas = document.getElementById("brain-label-canvas");
      if (labelCanvas) {
        labelCanvas.style.display = "none";
      }
      const hudEl = document.getElementById("brain-hud");
      if (hudEl) {
        hudEl.textContent = "2D FALLBACK CORTEX";
      }

      this._bind();
      this._loop = this._loop.bind(this);
      this._rafId = requestAnimationFrame(this._loop);
    }

    setFacts(facts) {
      const w = this.canvas.width || 600, h = this.canvas.height || 400;
      const cx = w / 2, cy = h / 2;
      const nodes = [{ id: "hub", label: "CORTEX", type: "hub", x: cx, y: cy, vx: 0, vy: 0, r: 22, fixed: true }];
      const edges = [];
      const cats = {};

      (facts || []).forEach((f, idx) => {
        const cat = f.category || "general";
        if (!cats[cat]) {
          const ang = Object.keys(cats).length * 1.45;
          cats[cat] = { id: `cat_${cat}`, label: cat.toUpperCase(), type: cat, x: cx + Math.cos(ang) * 110, y: cy + Math.sin(ang) * 90, vx: 0, vy: 0, r: 12 };
          nodes.push(cats[cat]);
          edges.push({ a: nodes[0], b: cats[cat], len: 115 });
        }
        const a2 = idx * 0.9;
        const n = { id: `f_${f.id}`, factId: f.id, label: f.content.slice(0, 16), full: f.content, type: cat, x: cats[cat].x + Math.cos(a2) * 65, y: cats[cat].y + Math.sin(a2) * 65, vx: 0, vy: 0, r: 7 };
        nodes.push(n);
        edges.push({ a: cats[cat], b: n, len: 70 });
      });
      this.nodes = nodes;
      this.edges = edges;
    }

    pulseRecall(factIds) {
      const until = performance.now() + 1400;
      (factIds || []).forEach((fid) => {
        this._flashMap.set(`f_${fid}`, until);
      });
    }

    _bind() {
      const pos = (e) => {
        const rect = this.canvas.getBoundingClientRect();
        return { x: (e.clientX - rect.left) * (this.canvas.width / Math.max(1, rect.width)), y: (e.clientY - rect.top) * (this.canvas.height / Math.max(1, rect.height)) };
      };
      this._onDown = (e) => {
        const p = pos(e);
        const hit = this.nodes.find((n) => Math.hypot(n.x - p.x, n.y - p.y) < n.r + 8);
        if (hit) {
          this.drag = hit;
          if (hit.factId && this.onSelect) this.onSelect(hit);
        }
      };
      this._onMove = (e) => {
        const p = pos(e);
        if (this.drag && !this.drag.fixed) { this.drag.x = p.x; this.drag.y = p.y; this.drag.vx = 0; this.drag.vy = 0; }
        this.hover = this.nodes.find((n) => Math.hypot(n.x - p.x, n.y - p.y) < n.r + 8) || null;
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
          ctx.strokeStyle = "rgba(0, 229, 255, 0.22)";
          ctx.lineWidth = 1.2;
          ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
        }
        for (const n of this.nodes) {
          const col = CAT_COLORS[n.type] || "#38bdf8";
          const isFlash = (this._flashMap.get(n.id) || 0) > now;
          ctx.beginPath(); ctx.arc(n.x, n.y, n.r + (this.hover === n || isFlash ? 4 : 0), 0, Math.PI * 2);
          ctx.fillStyle = col;
          ctx.shadowColor = col; ctx.shadowBlur = this.hover === n || isFlash ? 20 : 12;
          ctx.fill(); ctx.shadowBlur = 0;
          ctx.font = n.type === "hub" ? "bold 10px Consolas" : "11px 'Microsoft YaHei UI', sans-serif";
          ctx.fillStyle = "#e6f4ff";
          ctx.textAlign = "center";
          ctx.fillText(n.label, n.x, n.y + n.r + 14);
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
