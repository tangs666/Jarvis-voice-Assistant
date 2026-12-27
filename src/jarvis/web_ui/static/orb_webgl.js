/* J.A.R.V.I.S. Mark XCIX — WebGL2 GLSL Volumetric Plasma Core + 3,200 Neural Particles + 2D HUD Corona */
(function () {
  const STATE_PALETTES = {
    IDLE:        { c1: [0.96, 0.68, 0.24], c2: [0.00, 0.88, 1.00], speed: 0.50, amp: 0.045 },
    LISTENING:   { c1: [0.00, 0.96, 0.66], c2: [0.10, 0.82, 1.00], speed: 0.95, amp: 0.070 },
    THINKING:    { c1: [0.64, 0.36, 1.00], c2: [0.00, 0.86, 1.00], speed: 1.45, amp: 0.085 },
    RESEARCHING: { c1: [0.18, 0.72, 1.00], c2: [0.98, 0.72, 0.24], speed: 1.75, amp: 0.095 },
    SPEAKING:    { c1: [0.98, 0.68, 0.20], c2: [0.08, 0.84, 1.00], speed: 1.25, amp: 0.095 },
    INTERRUPTED: { c1: [1.00, 0.26, 0.28], c2: [1.00, 0.55, 0.20], speed: 0.35, amp: 0.050 },
    ERROR:       { c1: [1.00, 0.22, 0.26], c2: [0.85, 0.12, 0.36], speed: 0.40, amp: 0.055 },
  };

  const THEME_IDLE = {
    stark_gold: { c1: [0.96, 0.69, 0.25], c2: [0.00, 0.90, 1.00] },
    bailongma:  { c1: [0.58, 0.46, 1.00], c2: [0.00, 0.92, 0.88] },
    arc_cyan:   { c1: [0.00, 0.90, 1.00], c2: [0.22, 0.56, 1.00] },
    combat_red: { c1: [1.00, 0.26, 0.26], c2: [0.98, 0.68, 0.18] },
  };

  function createSphereMesh(latBands = 64, lonBands = 64) {
    const pos = [];
    const idx = [];
    for (let lat = 0; lat <= latBands; lat++) {
      const th = (lat * Math.PI) / latBands;
      const sinT = Math.sin(th), cosT = Math.cos(th);
      for (let lon = 0; lon <= lonBands; lon++) {
        const ph = (lon * 2 * Math.PI) / lonBands;
        pos.push(Math.cos(ph) * sinT, cosT, Math.sin(ph) * sinT);
      }
    }
    for (let lat = 0; lat < latBands; lat++) {
      for (let lon = 0; lon < lonBands; lon++) {
        const a = lat * (lonBands + 1) + lon;
        const b = a + lonBands + 1;
        idx.push(a, b, a + 1, b, b + 1, a + 1);
      }
    }
    return { positions: new Float32Array(pos), indices: new Uint16Array(idx) };
  }

  function compile(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      console.error(gl.getShaderInfoLog(sh));
    }
    return sh;
  }

  function link(gl, vsSrc, fsSrc) {
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, vsSrc));
    gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, fsSrc));
    gl.linkProgram(p);
    return p;
  }

  const SIMPLEX_GLSL = `
    vec3 mod289(vec3 x){return x - floor(x * (1.0 / 289.0)) * 289.0;}
    vec4 mod289(vec4 x){return x - floor(x * (1.0 / 289.0)) * 289.0;}
    vec4 permute(vec4 x){return mod289(((x*34.0)+1.0)*x);}
    vec4 taylorInvSqrt(vec4 r){return 1.79284291400159 - 0.85373472095314 * r;}
    float snoise(vec3 v){
      const vec2 C = vec2(1.0/6.0, 1.0/3.0);
      const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);
      vec3 i = floor(v + dot(v, C.yyy));
      vec3 x0 = v - i + dot(i, C.xxx);
      vec3 g = step(x0.yzx, x0.xyz);
      vec3 l = 1.0 - g;
      vec3 i1 = min(g.xyz, l.zxy);
      vec3 i2 = max(g.xyz, l.zxy);
      vec3 x1 = x0 - i1 + C.xxx;
      vec3 x2 = x0 - i2 + C.yyy;
      vec3 x3 = x0 - D.yyy;
      i = mod289(i);
      vec4 p = permute(permute(permute(
        i.z + vec4(0.0, i1.z, i2.z, 1.0))
        + i.y + vec4(0.0, i1.y, i2.y, 1.0))
        + i.x + vec4(0.0, i1.x, i2.x, 1.0));
      float n_ = 0.142857142857;
      vec3 ns = n_ * D.wyz - D.xzx;
      vec4 j = p - 49.0 * floor(p * ns.z * ns.z);
      vec4 x_ = floor(j * ns.z);
      vec4 y_ = floor(j - 7.0 * x_);
      vec4 x = x_ * ns.x + ns.yyyy;
      vec4 y = y_ * ns.x + ns.yyyy;
      vec4 h = 1.0 - abs(x) - abs(y);
      vec4 b0 = vec4(x.xy, y.xy);
      vec4 b1 = vec4(x.zw, y.zw);
      vec4 s0 = floor(b0)*2.0 + 1.0;
      vec4 s1 = floor(b1)*2.0 + 1.0;
      vec4 sh = -step(h, vec4(0.0));
      vec4 a0 = b0.xzyw + s0.xzyw*sh.xxyy;
      vec4 a1 = b1.xzyw + s1.xzyw*sh.zzww;
      vec3 p0 = vec3(a0.xy,h.x);
      vec3 p1 = vec3(a0.zw,h.y);
      vec3 p2 = vec3(a1.xy,h.z);
      vec3 p3 = vec3(a1.zw,h.w);
      vec4 norm = taylorInvSqrt(vec4(dot(p0,p0), dot(p1,p1), dot(p2,p2), dot(p3,p3)));
      p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;
      vec4 m = max(0.6 - vec4(dot(x0,x0), dot(x1,x1), dot(x2,x2), dot(x3,x3)), 0.0);
      m = m * m;
      return 42.0 * dot(m*m, vec4(dot(p0,x0), dot(p1,x1), dot(p2,x2), dot(p3,x3)));
    }
  `;

  const CORE_VS = `#version 300 es
    precision highp float;
    in vec3 aPos;
    uniform float uTime;
    uniform float uLevel;
    uniform float uAmp;
    uniform vec2 uTilt;
    uniform vec2 uResolution;
    uniform float uScale;
    out vec3 vNormal;
    out vec3 vPos;
    out float vDisp;
    ${SIMPLEX_GLSL}
    void main() {
      float n1 = snoise(aPos * 1.9 + vec3(uTime * 0.42, -uTime * 0.28, uTime * 0.22));
      float n2 = snoise(aPos * 4.2 - vec3(uTime * 0.68, uTime * 0.45, -uTime * 0.35));
      float disp = (n1 * 0.68 + n2 * 0.32) * (uAmp + uLevel * 0.10);
      vec3 p = aPos * (1.0 + disp);

      // Parallax rotation
      float cy = cos(uTilt.x + uTime * 0.14), sy = sin(uTilt.x + uTime * 0.14);
      float cx = cos(uTilt.y), sx = sin(uTilt.y);
      p = vec3(p.x * cy + p.z * sy, p.y, -p.x * sy + p.z * cy);
      p = vec3(p.x, p.y * cx - p.z * sx, p.y * sx + p.z * cx);

      vPos = p;
      vNormal = normalize(p);
      vDisp = disp;
      float aspect = uResolution.x / max(1.0, uResolution.y);
      float z = 3.6 - p.z;
      float fov = 1.65 * uScale;
      gl_Position = vec4((p.x * fov) / (z * aspect), (p.y * fov) / z, p.z * 0.2, 1.0);
    }
  `;

  const CORE_FS = `#version 300 es
    precision highp float;
    in vec3 vNormal;
    in vec3 vPos;
    in float vDisp;
    uniform float uTime;
    uniform float uLevel;
    uniform vec3 uColor1;
    uniform vec3 uColor2;
    out vec4 fragColor;
    ${SIMPLEX_GLSL}
    vec3 acesFilm(vec3 x) {
      return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0);
    }
    void main() {
      vec3 N = normalize(vNormal);
      vec3 V = vec3(0.0, 0.0, 1.0);
      float ndv = clamp(dot(N, V), 0.0, 1.0);
      float fresnel = pow(1.0 - ndv, 2.8);

      float ridge1 = abs(snoise(vPos * 3.4 + vec3(0.0, uTime * 0.38, uTime * 0.20)));
      float ridge2 = abs(snoise(vPos * 6.0 - vec3(uTime * 0.28, 0.0, uTime * 0.34)));
      float plasma = smoothstep(0.02, 0.22, 0.22 - ridge1) * 0.72 + smoothstep(0.01, 0.16, 0.16 - ridge2) * 0.28;
      float scan = 0.5 + 0.5 * sin(vPos.y * 30.0 - uTime * 3.6);

      // Deep translucent obsidian/sapphire interior with iridescent glass-plasma veins
      float grad = clamp(0.5 + vDisp * 4.8 + 0.35 * sin(uTime * 0.8 + vPos.y * 2.6 + vPos.x * 1.4), 0.0, 1.0);
      vec3 energy = mix(uColor1, uColor2, grad);
      vec3 interior = mix(vec3(0.02, 0.06, 0.14), energy, 0.25 + fresnel * 0.75);
      vec3 filaments = energy * (plasma * 0.55) + mix(energy, vec3(1.0, 0.96, 0.88), 0.35) * (plasma * fresnel * 0.65);
      vec3 rim = mix(uColor2, uColor1, 0.45 + 0.55 * sin(uTime + vPos.x * 2.0)) * (fresnel * (1.25 + uLevel * 0.55));
      vec3 hdr = interior * (0.55 + scan * 0.08) + filaments + rim;
      vec3 col = acesFilm(hdr);

      float alpha = clamp(0.62 + fresnel * 0.34 + plasma * 0.18 + uLevel * 0.06, 0.0, 0.96);
      fragColor = vec4(col * alpha, alpha);
    }
  `;

  const PART_VS = `#version 300 es
    precision highp float;
    in vec3 aSeed;
    uniform float uTime;
    uniform float uLevel;
    uniform vec2 uTilt;
    uniform vec2 uResolution;
    uniform float uScale;
    out float vMix;
    out float vAlpha;
    void main() {
      float radius = 1.28 + aSeed.x * 1.65 + uLevel * 0.45 + sin(uTime * 0.8 + aSeed.z * 6.2831) * 0.09;
      float theta = aSeed.y * 6.28318 + uTime * (0.09 + (1.0 - aSeed.x) * 0.22);
      float phi = acos(clamp(aSeed.z * 2.0 - 1.0, -1.0, 1.0)) + sin(uTime * 0.35 + aSeed.y * 12.0) * 0.14;
      vec3 p = vec3(
        radius * sin(phi) * cos(theta),
        radius * cos(phi),
        radius * sin(phi) * sin(theta)
      );
      float cy = cos(uTilt.x), sy = sin(uTilt.x);
      float cx = cos(uTilt.y), sx = sin(uTilt.y);
      p = vec3(p.x * cy + p.z * sy, p.y, -p.x * sy + p.z * cy);
      p = vec3(p.x, p.y * cx - p.z * sx, p.y * sx + p.z * cx);

      float aspect = uResolution.x / max(1.0, uResolution.y);
      float z = 3.8 - p.z;
      float fov = 1.65 * uScale;
      gl_Position = vec4((p.x * fov) / (z * aspect), (p.y * fov) / z, p.z * 0.1, 1.0);
      gl_PointSize = clamp((10.0 + uLevel * 12.0) / z * (0.65 + aSeed.x * 0.9), 1.5, 9.0);
      vMix = aSeed.x;
      vAlpha = clamp((0.30 + (p.z + 1.5) * 0.22) * (0.65 + uLevel * 0.6), 0.1, 0.95);
    }
  `;

  const PART_FS = `#version 300 es
    precision highp float;
    in float vMix;
    in float vAlpha;
    uniform vec3 uColor1;
    uniform vec3 uColor2;
    out vec4 fragColor;
    void main() {
      vec2 uv = gl_PointCoord - 0.5;
      float d = length(uv);
      if (d > 0.5) discard;
      float glow = pow(1.0 - d * 2.0, 2.2);
      vec3 col = mix(uColor1, uColor2, vMix);
      fragColor = vec4(col * glow * 1.4, glow * vAlpha);
    }
  `;

  class JarvisWebGLOrb {
    constructor(glCanvas, hudCanvas) {
      this.glCanvas = glCanvas;
      this.hudCanvas = hudCanvas;
      this.hud = hudCanvas.getContext("2d");
      this.state = "IDLE";
      this.theme = "stark_gold";
      this.level = 0;
      this.targetLevel = 0;
      this.spectrum = new Float32Array(64);
      this.targetSpectrum = new Float32Array(64);
      this.c1 = [...THEME_IDLE.stark_gold.c1];
      this.c2 = [...THEME_IDLE.stark_gold.c2];
      this.speed = 0.55;
      this.amp = 0.09;
      this.tilt = [0, 0];
      this.targetTilt = [0, 0];
      this.time = 0;
      this.lastTs = performance.now();
      this.centerOffsetX = 0;
      this.scale = 1.0;
      this.paused = false;
      this.contextLost = false;
      this._lastHudDraw = -1e9;
      this._lastResizeCheck = 0;

      window.addEventListener("mousemove", (e) => {
        const nx = (e.clientX / Math.max(1, window.innerWidth)) * 2 - 1;
        const ny = (e.clientY / Math.max(1, window.innerHeight)) * 2 - 1;
        this.targetTilt = [nx * 0.42, ny * 0.28];
      });

      this.glCanvas.addEventListener("webglcontextlost", (ev) => {
        ev.preventDefault();
        this.contextLost = true;
      });
      this.glCanvas.addEventListener("webglcontextrestored", () => {
        this.contextLost = false;
        try {
          this._initGL();
          this._resize();
        } catch (err) {
          console.warn("[JarvisWebGLOrb] context restore failed", err);
        }
      }, false);

      this._initGL();
      this._resize();
      window.addEventListener("resize", () => this._resize());
      this._loop = this._loop.bind(this);
      requestAnimationFrame(this._loop);
    }

    _initGL() {
      const gl = this.glCanvas.getContext("webgl2", { antialias: true, alpha: true, premultipliedAlpha: true });
      this.gl = gl;
      if (!gl) return;

      this.coreProg = link(gl, CORE_VS, CORE_FS);
      const mesh = createSphereMesh(58, 58);
      this.coreVao = gl.createVertexArray();
      gl.bindVertexArray(this.coreVao);
      const vbo = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.bufferData(gl.ARRAY_BUFFER, mesh.positions, gl.STATIC_DRAW);
      const loc = gl.getAttribLocation(this.coreProg, "aPos");
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 3, gl.FLOAT, false, 0, 0);
      const ebo = gl.createBuffer();
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ebo);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, mesh.indices, gl.STATIC_DRAW);
      this.coreCount = mesh.indices.length;

      // 3,200 GPU neural particles
      this.partProg = link(gl, PART_VS, PART_FS);
      const N = 3200;
      const seeds = new Float32Array(N * 3);
      for (let i = 0; i < N * 3; i++) seeds[i] = Math.random();
      this.partVao = gl.createVertexArray();
      gl.bindVertexArray(this.partVao);
      const pbo = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, pbo);
      gl.bufferData(gl.ARRAY_BUFFER, seeds, gl.STATIC_DRAW);
      const pLoc = gl.getAttribLocation(this.partProg, "aSeed");
      gl.enableVertexAttribArray(pLoc);
      gl.vertexAttribPointer(pLoc, 3, gl.FLOAT, false, 0, 0);
      this.partCount = N;

      this.uCore = {
        time: gl.getUniformLocation(this.coreProg, "uTime"),
        level: gl.getUniformLocation(this.coreProg, "uLevel"),
        amp: gl.getUniformLocation(this.coreProg, "uAmp"),
        tilt: gl.getUniformLocation(this.coreProg, "uTilt"),
        resolution: gl.getUniformLocation(this.coreProg, "uResolution"),
        scale: gl.getUniformLocation(this.coreProg, "uScale"),
        color1: gl.getUniformLocation(this.coreProg, "uColor1"),
        color2: gl.getUniformLocation(this.coreProg, "uColor2"),
      };
      this.uPart = {
        time: gl.getUniformLocation(this.partProg, "uTime"),
        level: gl.getUniformLocation(this.partProg, "uLevel"),
        tilt: gl.getUniformLocation(this.partProg, "uTilt"),
        resolution: gl.getUniformLocation(this.partProg, "uResolution"),
        scale: gl.getUniformLocation(this.partProg, "uScale"),
        color1: gl.getUniformLocation(this.partProg, "uColor1"),
        color2: gl.getUniformLocation(this.partProg, "uColor2"),
      };

      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
      gl.disable(gl.DEPTH_TEST);
    }

    _resize() {
      const w = Math.max(1, window.innerWidth || 1);
      const h = Math.max(1, window.innerHeight || 1);
      const dpr = window.devicePixelRatio || 1;
      const glScale = Math.min(dpr, 1280 / Math.max(w, h));
      this.glCanvas.width = Math.max(1, Math.round(w * glScale));
      this.glCanvas.height = Math.max(1, Math.round(h * glScale));
      const hudDpr = Math.min(dpr, 1.5);
      this.hudCanvas.width = Math.max(1, Math.round(w * hudDpr));
      this.hudCanvas.height = Math.max(1, Math.round(h * hudDpr));
      this.dpr = hudDpr;
      this._lastHudDraw = -1e9;
      if (this.gl) this.gl.viewport(0, 0, this.glCanvas.width, this.glCanvas.height);
    }

    setPaused(flag) { this.paused = !!flag; }

    setState(st) { this.state = STATE_PALETTES[st] ? st : "IDLE"; }
    setTheme(th) { this.theme = THEME_IDLE[th] ? th : "stark_gold"; }
    setMode(mode) {
      if (mode === "cinema") {
        this.scale = 1.25;
        this.centerOffsetX = 0;
      } else if (mode === "brain") {
        this.scale = 0.72;
        this.centerOffsetX = 0;
      } else {
        this.scale = 1.02;
        this.centerOffsetX = -0.02;
      }
    }
    setAudio(level, spec) {
      this.targetLevel = Math.max(0, Math.min(1, level || 0));
      if (Array.isArray(spec) && spec.length) {
        for (let i = 0; i < 64; i++) {
          this.targetSpectrum[i] = Math.max(0, Math.min(1, spec[Math.floor((i * spec.length) / 64)] || 0));
        }
      }
    }

    _targetColors() {
      if (this.state === "IDLE") {
        const th = THEME_IDLE[this.theme] || THEME_IDLE.stark_gold;
        return { c1: th.c1, c2: th.c2, speed: 0.50, amp: 0.045 };
      }
      return STATE_PALETTES[this.state];
    }

    _draw2DOverlay() {
      const ctx = this.hud;
      const w = this.hudCanvas.width, h = this.hudCanvas.height;
      ctx.clearRect(0, 0, w, h);
      const cx = w * (0.5 + this.centerOffsetX);
      const cy = h * 0.5;
      const R = Math.min(w, h) * 0.255 * this.scale;

      const rgb = (c, a) => `rgba(${Math.round(c[0] * 255)},${Math.round(c[1] * 255)},${Math.round(c[2] * 255)},${a})`;

      // Subtle holographic atmospheric halo behind the orb
      ctx.save();
      ctx.translate(cx, cy);
      const halo = ctx.createRadialGradient(0, 0, R * 0.45, 0, 0, R * 1.65);
      halo.addColorStop(0.0, rgb(this.c2, 0.08));
      halo.addColorStop(0.55, rgb(this.c1, 0.05));
      halo.addColorStop(1.0, "rgba(0,0,0,0)");
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(0, 0, R * 1.65, 0, Math.PI * 2);
      ctx.fill();

      // Rotating segmented outer vernier arc
      ctx.save();
      ctx.rotate(this.time * 0.16);
      ctx.strokeStyle = rgb(this.c2, 0.28);
      ctx.lineWidth = 1.25 * this.dpr;
      for (let i = 0; i < 3; i++) {
        const a0 = (i * Math.PI * 2) / 3;
        ctx.beginPath();
        ctx.arc(0, 0, R * 1.18, a0, a0 + 1.05);
        ctx.stroke();
      }
      ctx.restore();

      // Counter-rotating dashed precision ring
      ctx.save();
      ctx.rotate(-this.time * 0.24);
      ctx.setLineDash([4 * this.dpr, 8 * this.dpr]);
      ctx.strokeStyle = rgb(this.c1, 0.34);
      ctx.lineWidth = 1.1 * this.dpr;
      ctx.beginPath();
      ctx.arc(0, 0, R * 1.06, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();

      // 64-bar radial audio corona
      ctx.setLineDash([]);
      for (let i = 0; i < 64; i++) {
        const ang = (i / 64) * Math.PI * 2 - Math.PI / 2;
        const idle = 0.045 + 0.035 * Math.sin(this.time * 2.2 + i * 0.35);
        const val = Math.max(this.spectrum[i], idle);
        const r0 = R * 1.24;
        const r1 = r0 + val * R * 0.24;
        ctx.strokeStyle = i % 2 === 0 ? rgb(this.c2, 0.22 + val * 0.58) : rgb(this.c1, 0.22 + val * 0.58);
        ctx.lineWidth = 1.8 * this.dpr;
        ctx.beginPath();
        ctx.moveTo(Math.cos(ang) * r0, Math.sin(ang) * r0);
        ctx.lineTo(Math.cos(ang) * r1, Math.sin(ang) * r1);
        ctx.stroke();
      }

      // 72 precision ticks
      for (let i = 0; i < 72; i++) {
        const ang = (i / 72) * Math.PI * 2 + this.time * 0.04;
        const major = i % 6 === 0;
        const r0 = R * (major ? 1.54 : 1.57);
        const r1 = R * 1.62;
        ctx.strokeStyle = major ? rgb(this.c1, 0.44) : rgb(this.c2, 0.14);
        ctx.lineWidth = (major ? 1.4 : 0.85) * this.dpr;
        ctx.beginPath();
        ctx.moveTo(Math.cos(ang) * r0, Math.sin(ang) * r0);
        ctx.lineTo(Math.cos(ang) * r1, Math.sin(ang) * r1);
        ctx.stroke();
      }
      ctx.restore();
    }

    _loop(now) {
      requestAnimationFrame(this._loop);
      if (this.paused || (typeof document !== "undefined" && document.hidden)) {
        this.lastTs = now;
        return;
      }

      if (now - this._lastResizeCheck > 250) {
        this._lastResizeCheck = now;
        const cw = Math.max(1, window.innerWidth || 1);
        const ch = Math.max(1, window.innerHeight || 1);
        const dpr = window.devicePixelRatio || 1;
        const expW = Math.max(1, Math.round(cw * Math.min(dpr, 1280 / Math.max(cw, ch))));
        const expH = Math.max(1, Math.round(ch * Math.min(dpr, 1280 / Math.max(cw, ch))));
        if (Math.abs(this.glCanvas.width - expW) > 2 || Math.abs(this.glCanvas.height - expH) > 2) {
          this._resize();
        }
      }

      const dt = Math.min(0.05, (now - this.lastTs) / 1000);
      this.lastTs = now;
      const tgt = this._targetColors();
      const k = 0.06;
      for (let i = 0; i < 3; i++) {
        this.c1[i] += (tgt.c1[i] - this.c1[i]) * k;
        this.c2[i] += (tgt.c2[i] - this.c2[i]) * k;
      }
      this.speed += (tgt.speed - this.speed) * k;
      this.amp += (tgt.amp - this.amp) * k;
      this.time += dt * this.speed;
      this.level += (this.targetLevel - this.level) * 0.25;
      this.targetLevel *= 0.92;
      for (let i = 0; i < 64; i++) {
        this.spectrum[i] += (this.targetSpectrum[i] - this.spectrum[i]) * 0.30;
        this.targetSpectrum[i] *= 0.90;
      }
      this.tilt[0] += (this.targetTilt[0] - this.tilt[0]) * 0.07;
      this.tilt[1] += (this.targetTilt[1] - this.tilt[1]) * 0.07;

      const gl = this.gl;
      if (gl && !this.contextLost && !gl.isContextLost()) {
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        const res = [this.glCanvas.width, this.glCanvas.height];

        // Pass 1: Volumetric Glass-Plasma Core (back-face culled + premultiplied alpha so it never clips white)
        gl.enable(gl.CULL_FACE);
        gl.cullFace(gl.BACK);
        gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        gl.useProgram(this.coreProg);
        gl.bindVertexArray(this.coreVao);
        gl.uniform1f(this.uCore.time, this.time);
        gl.uniform1f(this.uCore.level, this.level);
        gl.uniform1f(this.uCore.amp, this.amp);
        gl.uniform2fv(this.uCore.tilt, this.tilt);
        gl.uniform2fv(this.uCore.resolution, res);
        gl.uniform1f(this.uCore.scale, this.scale * 0.85);
        gl.uniform3fv(this.uCore.color1, this.c1);
        gl.uniform3fv(this.uCore.color2, this.c2);
        gl.drawElements(gl.TRIANGLES, this.coreCount, gl.UNSIGNED_SHORT, 0);

        // Pass 2: 3,200 Additive Orbital Neural Particles
        gl.disable(gl.CULL_FACE);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
        gl.useProgram(this.partProg);
        gl.bindVertexArray(this.partVao);
        gl.uniform1f(this.uPart.time, this.time);
        gl.uniform1f(this.uPart.level, this.level);
        gl.uniform2fv(this.uPart.tilt, this.tilt);
        gl.uniform2fv(this.uPart.resolution, res);
        gl.uniform1f(this.uPart.scale, this.scale * 0.85);
        gl.uniform3fv(this.uPart.color1, this.c1);
        gl.uniform3fv(this.uPart.color2, this.c2);
        gl.drawArrays(gl.POINTS, 0, this.partCount);
      }
      if (now - this._lastHudDraw >= 32) {
        this._lastHudDraw = now;
        this._draw2DOverlay();
      }
    }
  }

  window.JarvisWebGLOrb = JarvisWebGLOrb;
})();
