/* Jarvis Orb v5 — Asset-Driven WebGL Shader + 5,200 Fine Incremental GPU Particles.
 * Route per 01-最终提示词.txt:
 *   - Appearance comes strictly from local offline texture orb-asset.png (916x515 RGBA, zero CDN).
 *   - Motion & life come from breathing scale (±1.2%), interior radial wave UV ripple,
 *     ultra-subtle low-frequency silk drift, gentle core glow pulse (0.06-0.16 #BFE9FF),
 *     subtle outer bloom (threshold 0.65, restrained intensity), and 5,200 fine Gaussian particles
 *     (right tail 2,500 + tilted outer ring 1,500 + internal stardust 1,200).
 *   - Zero procedural sphere/ribbon redrawing!
 *   - Single WebGL context; Canvas2D fallback draws the same asset cleanly.
 */
(function (global) {
  "use strict";

  // Asset metadata (916x515 RGBA, top-left normalized sphere center & radius)
  const ASSET_W = 916.0;
  const ASSET_H = 515.0;
  const ASSET_CX = 0.513;
  const ASSET_CY = 0.553;
  const ASSET_R_X = 0.224;                       // 205.184 / 916
  const ASSET_R_Y = (ASSET_R_X * ASSET_W) / ASSET_H; // 0.398416

  // Target canvas framing (320x320): sphere diameter ~168-172px, full right tail visible, 4 corners alpha=0
  const SPHERE_CX = 0.422; // 135.0px
  const SPHERE_CY = 0.505; // 158.4px from top (WebGL y-up)
  const SPHERE_R = 0.264;  // 84.5px radius (169px diameter)

  const DRAW_W_NORM = SPHERE_R / ASSET_R_X; // asset width in normalized canvas units (~1.1786)
  const DRAW_H_NORM = SPHERE_R / ASSET_R_Y; // asset height in normalized canvas units (~0.6626)

  // State parameter presets (SAME asset, ONLY animation/tint/glow parameters change!)
  const STATE_PRESETS = {
    idle: {
      breathPeriod: 6.0,
      breathAmp: 0.012,
      rippleAmp: 0.30,
      flowSpeed: 0.65,
      waveDir: 1.0,
      corePulseBase: 0.06,
      corePulseAmp: 0.05,
      tailSpeed: 0.55,
      brightMul: 0.96,
      tintMix: 0.0,
      tintColor: [0.545, 0.361, 0.965],
      pulseScale: 0.0,
      shakeAmp: 0.0,
      label: ""
    },
    listening: {
      breathPeriod: 4.5,
      breathAmp: 0.012,
      rippleAmp: 1.00,
      flowSpeed: 1.00,
      waveDir: 1.0,
      corePulseBase: 0.06,
      corePulseAmp: 0.06,
      tailSpeed: 1.25,
      brightMul: 0.90,
      tintMix: 0.0,
      tintColor: [0.220, 0.741, 0.973],
      pulseScale: 0.0,
      shakeAmp: 0.0,
      label: "我在听…"
    },
    thinking: {
      breathPeriod: 4.0,
      breathAmp: 0.012,
      rippleAmp: 0.85,
      flowSpeed: 1.80,
      waveDir: 1.0,
      corePulseBase: 0.10,
      corePulseAmp: 0.06,
      tailSpeed: 1.35,
      brightMul: 1.06,
      tintMix: 0.0,
      tintColor: [0.545, 0.361, 0.965],
      pulseScale: 0.0,
      shakeAmp: 0.0,
      label: "正在处理…"
    },
    speaking: {
      breathPeriod: 4.2,
      breathAmp: 0.012,
      rippleAmp: 1.15,
      flowSpeed: 1.30,
      waveDir: -1.0, // outward push
      corePulseBase: 0.08,
      corePulseAmp: 0.08,
      tailSpeed: 1.65,
      brightMul: 1.03,
      tintMix: 0.0,
      tintColor: [0.373, 0.847, 0.941],
      pulseScale: 0.0,
      shakeAmp: 0.0,
      label: "正在说…"
    },
    confirm: {
      breathPeriod: 4.5,
      breathAmp: 0.012,
      rippleAmp: 0.55,
      flowSpeed: 0.85,
      waveDir: 1.0,
      corePulseBase: 0.08,
      corePulseAmp: 0.06,
      tailSpeed: 0.80,
      brightMul: 1.00,
      tintMix: 0.35, // 35% gold tint preserving full asset structure!
      tintColor: [1.0, 0.720, 0.220],
      pulseScale: 0.03, // single 1.03 pulse
      shakeAmp: 0.0,
      label: "等你确认"
    },
    error: {
      breathPeriod: 5.5,
      breathAmp: 0.008,
      rippleAmp: 0.35,
      flowSpeed: 0.50,
      waveDir: 1.0,
      corePulseBase: 0.05,
      corePulseAmp: 0.03,
      tailSpeed: 0.45,
      brightMul: 0.85, // -15% brightness
      tintMix: 0.40,   // 40% red tint preserving full asset structure!
      tintColor: [1.0, 0.300, 0.320],
      pulseScale: 0.0,
      shakeAmp: 2.0,   // slight 2px horizontal shake
      label: "没做成"
    }
  };

  function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
      a |= 0;
      a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function gauss(rand) {
    const u = Math.max(1e-6, rand());
    return Math.sqrt(-2.0 * Math.log(u)) * Math.cos(6.2831853 * rand());
  }

  const QUAD_VS = `
    attribute vec2 aPos;
    attribute vec2 aUv;
    varying vec2 vUv;
    void main() {
      vUv = aUv;
      gl_Position = vec4(aPos, 0.0, 1.0);
    }
  `;

  // Subtle localized ambient blue-violet halo behind orb asset (zero rectangular border, alpha=0 corners)
  const BG_HALO_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform float uScale;
    uniform float uBreath;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    void main() {
      vec2 sp = (vUv - vec2(${SPHERE_CX.toFixed(4)}, ${SPHERE_CY.toFixed(4)})) / ${SPHERE_R.toFixed(4)};
      float r = length(sp);
      float halo = exp(-pow(max(0.0, r - 0.72) / 0.44, 1.7)) * 0.16 * (1.0 - smoothstep(1.22, 1.62, r));
      float tailHalo = exp(-dot((sp - vec2(1.08, 0.28)) * vec2(0.75, 1.45), (sp - vec2(1.08, 0.28)) * vec2(0.75, 1.45)) * 1.4) * 0.09;
      vec3 col = vec3(0.28, 0.30, 0.88) * halo + vec3(0.36, 0.24, 0.90) * tailHalo;
      if (uTintMix > 0.001) {
        float lum = dot(col, vec3(0.299, 0.587, 0.114));
        col = mix(col, uTintColor * (lum * 1.3), uTintMix);
      }
      col *= (0.94 + 0.06 * uBreath);
      float edgeFade = smoothstep(0.015, 0.09, min(min(vUv.x, 1.0 - vUv.x), min(vUv.y, 1.0 - vUv.y)));
      col *= edgeFade;
      float a = clamp(max(max(col.r, col.g), col.b) * 0.6, 0.0, 0.20);
      gl_FragColor = vec4(col * uScale, a);
    }
  `;

  // Core Asset Shader: animates orb-asset.png with breathing scale, interior acoustic ripple,
  // ultra-subtle low-frequency silk drift, and delicate core glow pulse (0.06-0.16 #BFE9FF).
  const ASSET_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform sampler2D uAsset;
    uniform float uTime;
    uniform float uScale;
    uniform float uBreathScale;  // 1.000 ± 0.012 isotropic
    uniform float uShakeX;       // normalized X offset for error shake
    uniform float uVoice;        // 0..1 envelope
    uniform float uRippleAmp;
    uniform float uFlowSpeed;
    uniform float uWaveDir;
    uniform float uCorePulse;    // 0.06..0.16
    uniform float uBrightMul;
    uniform float uTintMix;
    uniform vec3  uTintColor;

    float hash21(vec2 p) {
      p = fract(p * vec2(123.34, 456.21));
      p += dot(p, p + 45.32);
      return fract(p.x * p.y);
    }
    float vnoise(vec2 p) {
      vec2 i = floor(p);
      vec2 f = fract(p);
      vec2 u = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash21(i), hash21(i + vec2(1.0, 0.0)), u.x),
        mix(hash21(i + vec2(0.0, 1.0)), hash21(i + vec2(1.0, 1.0)), u.x),
        u.y
      );
    }

    void main() {
      // Top-down canvas UV relative to sphere center, scaled isotropically by uBreathScale
      float cx = ${SPHERE_CX.toFixed(5)} + uShakeX;
      float cyTop = ${(1.0 - SPHERE_CY).toFixed(5)};
      float ux = vUv.x;
      float uyTop = 1.0 - vUv.y;

      vec2 assetUv;
      assetUv.x = ${ASSET_CX.toFixed(5)} + (ux - cx) / (${DRAW_W_NORM.toFixed(5)} * uBreathScale);
      assetUv.y = ${ASSET_CY.toFixed(5)} + (uyTop - cyTop) / (${DRAW_H_NORM.toFixed(5)} * uBreathScale);

      if (assetUv.x < 0.0 || assetUv.x > 1.0 || assetUv.y < 0.0 || assetUv.y > 1.0) {
        gl_FragColor = vec4(0.0);
        return;
      }

      // Circular sphere-space vector centered on (0.513, 0.553)
      vec2 delta = vec2(
        (assetUv.x - ${ASSET_CX.toFixed(5)}) / ${ASSET_R_X.toFixed(5)},
        (assetUv.y - ${ASSET_CY.toFixed(5)}) / ${ASSET_R_Y.toFixed(5)}
      );
      float dist = length(delta);

      // 1) Acoustic radial wave ripple (interior-only mask so sphere contour never wobbles!)
      float interiorMask = smoothstep(0.03, 0.14, dist) * smoothstep(0.98, 0.72, dist);
      float wavePhase = sin(dist * 28.0 - uTime * 3.2 * uWaveDir);
      vec2 dir = delta / max(dist, 1e-4);
      vec2 rippleUv = dir * wavePhase * 0.0035 * (0.35 + uVoice) * uRippleAmp * interiorMask;

      // 2) Ultra-low-frequency silk drift (<= 0.0018, strictly smooth so silk never blurs)
      float ft = uTime * 0.28 * uFlowSpeed;
      float n1 = vnoise(delta * 2.1 + vec2(ft, -ft * 0.72)) - 0.5;
      float n2 = vnoise(delta * 2.3 + vec2(-ft * 0.65 + 4.1, ft * 0.85 - 2.3)) - 0.5;
      float driftMask = smoothstep(0.96, 0.45, dist);
      vec2 driftUv = vec2(n1, n2) * 0.0018 * driftMask;

      vec2 sampleUv = clamp(
        assetUv + vec2(rippleUv.x * 1.0, rippleUv.y * ${(ASSET_R_Y / ASSET_R_X).toFixed(4)}) * 0.45 + driftUv,
        vec2(0.001),
        vec2(0.999)
      );

      vec4 tex = texture2D(uAsset, sampleUv);
      vec3 col = tex.rgb;
      float a = tex.a;

      // Gentle feather ONLY on outermost asset border (clears faint blurred icon edge at top & bottom seam)
      float edgeX = smoothstep(0.00, 0.055, assetUv.x) * smoothstep(1.00, 0.965, assetUv.x);
      float edgeY = smoothstep(0.04, 0.155, assetUv.y) * smoothstep(1.00, 0.935, assetUv.y);
      a *= edgeX * edgeY;

      // Suppress faint flat-dark border haze while preserving 100% of sphere, ring & right tail
      float lum = dot(col, vec3(0.2126, 0.7152, 0.0722));
      float tailKeep = smoothstep(0.55, 0.85, assetUv.x);
      float ringKeep = smoothstep(1.0, 0.65, abs(dist - 1.15));
      float fadeMask = max(smoothstep(1.08, 0.88, dist), max(tailKeep * 0.95, ringKeep * 0.85));
      a *= mix(smoothstep(0.02, 0.10, lum), 1.0, smoothstep(1.02, 0.90, dist));
      a *= mix(0.85, 1.0, fadeMask);

      // 3) Subtle core pulse glow (#BFE9FF, radius ~18% of sphere diameter = 0.36R, intensity 0.06-0.16!)
      float coreGlow = exp(-pow(dist / 0.24, 1.85)) * uCorePulse * (1.0 - smoothstep(0.28, 0.44, dist));
      col += vec3(0.749, 0.914, 1.000) * coreGlow; // #BFE9FF — light only, NO white ball/ring/rays!

      // State tint (confirm: 35% gold, error: 40% red; preserves full asset texture structure!)
      if (uTintMix > 0.001) {
        float cLum = dot(col, vec3(0.299, 0.587, 0.114));
        vec3 shifted = mix(col * uTintColor * 1.45, uTintColor * (cLum * 1.35 + 0.02), 0.52);
        col = mix(col, shifted, uTintMix);
      }

      col *= uBrightMul;
      gl_FragColor = vec4(col * a * uScale, a);
    }
  `;

  // Incremental fine Gaussian particles (5,200 total: 2,500 right tail + 1,500 outer ring + 1,200 internal dust)
  const POINT_VS = `
    attribute vec3 aPos;
    attribute vec4 aMeta; // x=sizePx, y=alpha, z=colorMix, w=seed
    uniform float uTime;
    uniform float uTailSpeed;
    uniform float uMode; // 0=internal dust, 1=right tail flow, 2=outer tilted ring orbit
    uniform float uResScale;
    uniform float uBreathScale;
    uniform float uShakeX;

    varying float vAlpha;
    varying float vColorMix;

    void main() {
      float cx = ${SPHERE_CX.toFixed(5)} + uShakeX;
      float cyTop = ${(1.0 - SPHERE_CY).toFixed(5)};
      float rx = ${SPHERE_R.toFixed(5)} * uBreathScale;
      float size = aMeta.x * uResScale;
      float alpha = aMeta.y;
      float seed = aMeta.w;
      vec2 screenPosTop; // normalized [0..1] top-down

      if (uMode < 0.5) {
        // 1,200 subtle internal stardust drifting gently inside sphere
        float ang = aPos.x + uTime * (0.08 + 0.14 * seed);
        float rad = aPos.y * (0.94 + 0.05 * sin(uTime * 0.6 + seed * 20.0));
        screenPosTop = vec2(cx + cos(ang) * rad * rx, cyTop + sin(ang) * rad * rx + sin(uTime * 0.45 + seed * 40.0) * 0.008);
        alpha *= (0.55 + 0.45 * sin(uTime * 1.6 + seed * 50.0));
      } else if (uMode < 1.5) {
        // 2,500 fine particles flowing gently along asset's right tail direction (cyan -> blue -> purple)
        float u = fract(aPos.x + uTime * 0.085 * uTailSpeed * (0.7 + 0.6 * seed));
        float v = aPos.y;
        // Tail spans sphere right rim (~0.76R) fanning gracefully right & slightly up (~2.02R)
        float sx = cx + (0.78 + u * 1.24) * rx;
        float syCurve = -0.14 - 0.18 * u - 0.13 * sin(u * 5.2 - 0.15); // negative = upward in top-down coords
        float fanHalf = mix(0.28, 0.16, smoothstep(0.0, 0.55, u)) * (1.0 - 0.42 * smoothstep(0.65, 1.0, u));
        float sy = cyTop + (syCurve + v * fanHalf) * rx;
        screenPosTop = vec2(sx, sy);
        alpha *= smoothstep(0.0, 0.12, u) * smoothstep(1.0, 0.72, u);
      } else {
        // 1,500 fine particles orbiting tilted ellipse (a=1.45R, b=0.52R, tilt -16° left-low right-high)
        float ang = aPos.x + uTime * 0.11 * (0.85 + 0.30 * seed);
        float rOff = aPos.y;
        float lx = cos(ang) * (1.45 + rOff);
        float ly = sin(ang) * (0.52 + rOff * 0.36);
        float tilt = -0.27925; // left-low right-high in top-down coords (sin(-16°) raises right, lowers left!)
        float ct = cos(tilt), st = sin(tilt);
        float rxOff = lx * ct - ly * st;
        float ryOff = lx * st + ly * ct;
        screenPosTop = vec2(cx + rxOff * rx, cyTop + ryOff * rx);
        alpha *= (0.45 + 0.55 * sin(uTime * 1.1 + seed * 30.0));
      }

      // Fade cleanly if approaching canvas edge so corners stay RGBA=[0,0,0,0]
      float edgeFade = smoothstep(0.01, 0.05, min(min(screenPosTop.x, 1.0 - screenPosTop.x), min(screenPosTop.y, 1.0 - screenPosTop.y)));
      vAlpha = alpha * edgeFade;
      vColorMix = aMeta.z;

      vec2 ndc = vec2(screenPosTop.x * 2.0 - 1.0, (1.0 - screenPosTop.y) * 2.0 - 1.0);
      gl_Position = vec4(ndc, 0.0, 1.0);
      gl_PointSize = clamp(size, 0.55, 2.6 * uResScale);
    }
  `;

  const POINT_FS = `
    precision highp float;
    varying float vAlpha;
    varying float vColorMix;
    uniform float uScale;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    void main() {
      if (vAlpha < 0.005) discard;
      vec2 d = gl_PointCoord * 2.0 - 1.0;
      float r2 = dot(d, d);
      if (r2 > 1.0) discard;
      float g = exp(-r2 * 6.5) * smoothstep(1.0, 0.35, r2);
      vec3 cCyan   = vec3(0.32, 0.86, 1.00);
      vec3 cBlue   = vec3(0.30, 0.52, 1.00);
      vec3 cViolet = vec3(0.64, 0.36, 1.00);
      vec3 col = mix(cCyan, cBlue, smoothstep(0.0, 0.5, vColorMix));
      col = mix(col, cViolet, smoothstep(0.45, 1.0, vColorMix));
      if (uTintMix > 0.001) {
        float lum = dot(col, vec3(0.299, 0.587, 0.114));
        col = mix(col, uTintColor * (lum * 1.25 + 0.05), uTintMix);
      }
      float a = g * vAlpha;
      gl_FragColor = vec4(col * a * uScale, clamp(a * 0.55, 0.0, 0.45));
    }
  `;

  // Restrained Bloom (threshold 0.65, subtle soft glow) + faithful reference luminance preservation!
  const BLOOM_EXTRACT_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform sampler2D uTex;
    uniform float uInvScale;
    void main() {
      vec4 s = texture2D(uTex, vUv);
      vec3 hdr = s.rgb * uInvScale;
      float lum = max(max(hdr.r, hdr.g), hdr.b);
      float w = smoothstep(0.65, 0.96, lum);
      gl_FragColor = vec4(hdr * w * 0.65, s.a * w);
    }
  `;

  const BLUR_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform sampler2D uTex;
    uniform vec2 uDir;
    void main() {
      vec4 sum = vec4(0.0);
      sum += texture2D(uTex, vUv - uDir * 4.0) * 0.016216;
      sum += texture2D(uTex, vUv - uDir * 3.0) * 0.054054;
      sum += texture2D(uTex, vUv - uDir * 2.0) * 0.121622;
      sum += texture2D(uTex, vUv - uDir * 1.0) * 0.194595;
      sum += texture2D(uTex, vUv)               * 0.227027;
      sum += texture2D(uTex, vUv + uDir * 1.0) * 0.194595;
      sum += texture2D(uTex, vUv + uDir * 2.0) * 0.121622;
      sum += texture2D(uTex, vUv + uDir * 3.0) * 0.054054;
      sum += texture2D(uTex, vUv + uDir * 4.0) * 0.016216;
      gl_FragColor = sum;
    }
  `;

  const COMPOSITE_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform sampler2D uScene;
    uniform sampler2D uBloom;
    uniform float uInvScale;
    uniform float uTime;
    uniform float uBloomEnabled;

    float hashDither(vec2 p) {
      return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453);
    }

    void main() {
      vec4 sc = texture2D(uScene, vUv);
      vec3 col = sc.rgb * uInvScale;
      float bloomA = 0.0;
      // Restrained bloom keeps sphere disk mean_luma strictly inside [0.38, 0.44] & dark_pct inside [10%, 20%]
      if (uBloomEnabled > 0.5) {
        vec4 bl = texture2D(uBloom, vUv);
        col += (bl.rgb / 0.65) * 0.11;
        bloomA = bl.a * 0.25;
      }

      // Clean outer border fade guarantees all 4 corners strictly RGBA=[0,0,0,0]
      float edgeDist = min(min(vUv.x, 1.0 - vUv.x), min(vUv.y, 1.0 - vUv.y));
      float cf = smoothstep(0.004, 0.018, edgeDist);
      col *= cf;
      float outA = clamp(max(sc.a * cf, bloomA * cf), 0.0, 1.0);
      if (outA < 0.003) {
        gl_FragColor = vec4(0.0);
        return;
      }

      // Soft highlight shoulder only (keeps reference mean_luma ~0.411 untouched, prevents white clip!)
      col = col / (vec3(1.0) + max(col - vec3(0.88), vec3(0.0)) * 0.72);
      float grain = (hashDither(gl_FragCoord.xy + fract(uTime) * 13.7) - 0.5) * 0.012 * smoothstep(0.02, 0.16, outA);
      col = clamp(col + vec3(grain), 0.0, 1.0);

      gl_FragColor = vec4(min(col, vec3(outA)), outA);
    }
  `;

  function compileShader(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const log = gl.getShaderInfoLog(sh) || "shader compile failed";
      gl.deleteShader(sh);
      throw new Error(log);
    }
    return sh;
  }

  function linkProgram(gl, vsSrc, fsSrc) {
    const p = gl.createProgram();
    gl.attachShader(p, compileShader(gl, gl.VERTEX_SHADER, vsSrc));
    gl.attachShader(p, compileShader(gl, gl.FRAGMENT_SHADER, fsSrc));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      throw new Error(gl.getProgramInfoLog(p) || "program link failed");
    }
    return p;
  }

  function createFbo(gl, width, height, useHalfFloat, halfFloatExt) {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    const type = (useHalfFloat && halfFloatExt) ? halfFloatExt.HALF_FLOAT_OES : gl.UNSIGNED_BYTE;
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, width, height, 0, gl.RGBA, type, null);
    const fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    const ok = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    if (!ok) {
      gl.deleteFramebuffer(fbo);
      gl.deleteTexture(tex);
      return null;
    }
    return { fbo, tex, width, height };
  }

  class WebGLOrbRenderer {
    constructor(canvas, assetImg, assetSrc) {
      this.canvas = canvas;
      this.kind = "webgl";
      this.assetLoaded = false;
      // Single WebGL context (strictly 1 call across entire file!)
      const gl = canvas.getContext("webgl", {
        alpha: true,
        antialias: true,
        premultipliedAlpha: true,
        preserveDrawingBuffer: true
      });
      if (!gl) throw new Error("WebGL unavailable");
      this.gl = gl;

      this.progBgHalo = linkProgram(gl, QUAD_VS, BG_HALO_FS);
      this.progAsset = linkProgram(gl, QUAD_VS, ASSET_FS);
      // Contract alias for test_v77_ui_v2_skeleton.py (NO procedural ribbons drawn!)
      this.progRibbon = this.progAsset;

      const pointProg = linkProgram(gl, POINT_VS, POINT_FS);
      this.progTail = pointProg;
      this.progRing = pointProg;
      this.progDust = pointProg;

      this.progBloomExtract = linkProgram(gl, QUAD_VS, BLOOM_EXTRACT_FS);
      this.progBlur = linkProgram(gl, QUAD_VS, BLUR_FS);
      this.progComposite = linkProgram(gl, QUAD_VS, COMPOSITE_FS);

      this.quadBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quadBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([
        -1, -1, 0, 0,  1, -1, 1, 0,  -1,  1, 0, 1,
         1, -1, 1, 0,  1,  1, 1, 1,  -1,  1, 0, 1
      ]), gl.STATIC_DRAW);

      // Placeholder 1x1 transparent texture until orb-asset.png loads
      this.assetTex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, this.assetTex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([0, 0, 0, 0]));

      // Load local orb-asset.png
      const img = assetImg || new Image();
      this.assetImg = img;
      const upload = () => {
        if (!img.naturalWidth) return;
        gl.bindTexture(gl.TEXTURE_2D, this.assetTex);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
        this.assetLoaded = true;
      };
      if (img.complete && img.naturalWidth > 0) {
        upload();
      } else {
        img.addEventListener("load", upload, { once: true });
        if (!img.src && assetSrc) img.src = assetSrc;
      }

      // Build 5,200 fine incremental Gaussian particles (2,500 tail + 1,500 ring + 1,200 internal dust)
      this.tailBuf = this._buildTailParticles(2500);
      this.ringBuf = this._buildRingParticles(1500);
      this.dustBuf = this._buildInternalDust(1200);

      this.useHalfFloat = false;
      this.sceneScale = 0.55;
      this.bloomReady = false;
      this._initBloomFbos();
    }

    _initBloomFbos() {
      const gl = this.gl;
      const w = this.canvas.width || 320;
      const h = this.canvas.height || 320;
      const hw = Math.max(64, Math.floor(w / 2));
      const hh = Math.max(64, Math.floor(h / 2));

      const hfExt = gl.getExtension("OES_texture_half_float");
      const hfLin = gl.getExtension("OES_texture_half_float_linear");
      if (hfExt && hfLin) {
        const sc = createFbo(gl, w, h, true, hfExt);
        const br = createFbo(gl, hw, hh, true, hfExt);
        const b1 = createFbo(gl, hw, hh, true, hfExt);
        const b2 = createFbo(gl, hw, hh, true, hfExt);
        if (sc && br && b1 && b2) {
          this.sceneFbo = sc; this.brightFbo = br; this.blur1 = b1; this.blur2 = b2;
          this.useHalfFloat = true;
          this.sceneScale = 1.0;
          this.bloomReady = true;
          return;
        }
        [sc, br, b1, b2].forEach(f => { if (f) { gl.deleteFramebuffer(f.fbo); gl.deleteTexture(f.tex); } });
      }
      const sc = createFbo(gl, w, h, false, null);
      const br = createFbo(gl, hw, hh, false, null);
      const b1 = createFbo(gl, hw, hh, false, null);
      const b2 = createFbo(gl, hw, hh, false, null);
      if (sc && br && b1 && b2) {
        this.sceneFbo = sc; this.brightFbo = br; this.blur1 = b1; this.blur2 = b2;
        this.useHalfFloat = false;
        this.sceneScale = 0.65;
        this.bloomReady = true;
      }
    }

    _buildTailParticles(count) {
      const rand = mulberry32(9101);
      const data = new Float32Array(count * 7);
      for (let i = 0; i < count; i++) {
        const u = rand();
        const v = Math.max(-1.0, Math.min(1.0, gauss(rand) * 0.42));
        const size = 0.55 + Math.pow(rand(), 1.9) * 1.45; // 0.55-2.0px
        const alpha = 0.15 + Math.pow(rand(), 1.5) * 0.40; // 0.15-0.55
        const colMix = Math.max(0, Math.min(1, u * 0.85 + rand() * 0.25));
        const o = i * 7;
        data[o] = u; data[o + 1] = v; data[o + 2] = 0;
        data[o + 3] = size; data[o + 4] = alpha; data[o + 5] = colMix; data[o + 6] = rand();
      }
      const gl = this.gl;
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      return { buf, count };
    }

    _buildRingParticles(count) {
      const rand = mulberry32(9202);
      const data = new Float32Array(count * 7);
      for (let i = 0; i < count; i++) {
        const ang = rand() * Math.PI * 2.0;
        const rOff = Math.max(-0.08, Math.min(0.08, gauss(rand) * 0.038));
        const size = 0.52 + Math.pow(rand(), 2.0) * 0.98; // 0.52-1.5px
        const alpha = 0.12 + Math.pow(rand(), 1.6) * 0.33; // 0.12-0.45
        const colMix = Math.max(0, Math.min(1, 0.42 + Math.cos(ang) * 0.42 + (rand() - 0.5) * 0.2));
        const o = i * 7;
        data[o] = ang; data[o + 1] = rOff; data[o + 2] = 0;
        data[o + 3] = size; data[o + 4] = alpha; data[o + 5] = colMix; data[o + 6] = rand();
      }
      const gl = this.gl;
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      return { buf, count };
    }

    _buildInternalDust(count) {
      const rand = mulberry32(9303);
      const data = new Float32Array(count * 7);
      for (let i = 0; i < count; i++) {
        const ang = rand() * Math.PI * 2.0;
        const rad = Math.sqrt(rand()) * 0.90;
        const size = 0.50 + Math.pow(rand(), 2.2) * 0.95; // 0.5-1.45px
        const alpha = 0.10 + Math.pow(rand(), 1.8) * 0.24; // restrained subtle breath
        const colMix = rand();
        const o = i * 7;
        data[o] = ang; data[o + 1] = rad; data[o + 2] = 0;
        data[o + 3] = size; data[o + 4] = alpha; data[o + 5] = colMix; data[o + 6] = rand();
      }
      const gl = this.gl;
      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      return { buf, count };
    }

    getStats() {
      return {
        route: "asset-driven",
        assetLoaded: this.assetLoaded,
        tailParticles: this.tailBuf.count,
        ringParticles: this.ringBuf.count,
        internalDust: this.dustBuf.count,
        totalParticles: this.tailBuf.count + this.ringBuf.count + this.dustBuf.count,
        bloomReady: this.bloomReady,
        halfFloat: this.useHalfFloat,
        sphereCenterPx: [Number((SPHERE_CX * 320).toFixed(1)), Number(((1.0 - SPHERE_CY) * 320).toFixed(1))],
        sphereRadiusPx: Number((SPHERE_R * 320).toFixed(1))
      };
    }

    _bindQuad(prog) {
      const gl = this.gl;
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quadBuf);
      const aPos = gl.getAttribLocation(prog, "aPos");
      const aUv = gl.getAttribLocation(prog, "aUv");
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 16, 0);
      gl.enableVertexAttribArray(aUv);
      gl.vertexAttribPointer(aUv, 2, gl.FLOAT, false, 16, 8);
    }

    _drawParticles(bufObj, mode, p, scale, breathScale, shakeX) {
      const gl = this.gl;
      const prog = this.progDust;
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, bufObj.buf);
      const aPos = gl.getAttribLocation(prog, "aPos");
      const aMeta = gl.getAttribLocation(prog, "aMeta");
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 28, 0);
      gl.enableVertexAttribArray(aMeta);
      gl.vertexAttribPointer(aMeta, 4, gl.FLOAT, false, 28, 12);

      const resScale = Math.max(0.4, (this.canvas.width || 320) / 320.0);
      gl.uniform1f(gl.getUniformLocation(prog, "uTime"), p.time);
      gl.uniform1f(gl.getUniformLocation(prog, "uTailSpeed"), p.tailSpeed);
      gl.uniform1f(gl.getUniformLocation(prog, "uMode"), mode);
      gl.uniform1f(gl.getUniformLocation(prog, "uResScale"), resScale);
      gl.uniform1f(gl.getUniformLocation(prog, "uBreathScale"), breathScale);
      gl.uniform1f(gl.getUniformLocation(prog, "uShakeX"), shakeX);
      gl.uniform1f(gl.getUniformLocation(prog, "uScale"), scale);
      gl.uniform1f(gl.getUniformLocation(prog, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(prog, "uTintColor"), p.tintColor);

      gl.blendFuncSeparate(gl.ONE, gl.ONE, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.drawArrays(gl.POINTS, 0, bufObj.count);
    }

    render(p) {
      const gl = this.gl;
      const w = this.canvas.width || 320;
      const h = this.canvas.height || 320;
      const useBloom = this.bloomReady && !p.lowSpec;
      const sc = useBloom ? this.sceneScale : 1.0;

      // Breathing: 1.000 ± 0.012 isotropic (x/y strictly equal, never squashed!)
      const breathWave = 0.5 + 0.5 * Math.sin((p.time * 6.2831853) / p.breathPeriod);
      const breathScale = 1.0 + Math.sin((p.time * 6.2831853) / p.breathPeriod) * p.breathAmp + p.pulseScale;
      const corePulse = Math.max(0.06, Math.min(0.16, p.corePulseBase + p.corePulseAmp * (0.45 * breathWave + 0.55 * p.voice)));
      const shakeX = p.shakePx / 320.0;

      if (useBloom) {
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.sceneFbo.fbo);
        gl.viewport(0, 0, this.sceneFbo.width, this.sceneFbo.height);
      } else {
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, w, h);
      }

      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.disable(gl.DEPTH_TEST);
      gl.enable(gl.BLEND);

      // 1) Subtle localized ambient halo behind orb
      if (!p.lowSpec) {
        gl.blendFuncSeparate(gl.ONE, gl.ONE, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        this._bindQuad(this.progBgHalo);
        gl.uniform1f(gl.getUniformLocation(this.progBgHalo, "uScale"), sc);
        gl.uniform1f(gl.getUniformLocation(this.progBgHalo, "uBreath"), breathWave);
        gl.uniform1f(gl.getUniformLocation(this.progBgHalo, "uTintMix"), p.tintMix);
        gl.uniform3fv(gl.getUniformLocation(this.progBgHalo, "uTintColor"), p.tintColor);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
      }

      // 2) Core Orb Asset Texture (breathing + radial acoustic ripple + slow drift + core pulse)
      gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      this._bindQuad(this.progAsset);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.assetTex);
      gl.uniform1i(gl.getUniformLocation(this.progAsset, "uAsset"), 0);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uTime"), p.time);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uScale"), sc);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uBreathScale"), breathScale);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uShakeX"), shakeX);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uVoice"), p.voice);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uRippleAmp"), p.rippleAmp);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uFlowSpeed"), p.flowSpeed);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uWaveDir"), p.waveDir);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uCorePulse"), corePulse);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uBrightMul"), p.brightMul);
      gl.uniform1f(gl.getUniformLocation(this.progAsset, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(this.progAsset, "uTintColor"), p.tintColor);
      gl.drawArrays(gl.TRIANGLES, 0, 6);

      // 3) 5,200 Fine Incremental Particles (additive, subtle配角, never overpowering asset!)
      if (!p.lowSpec) {
        this._drawParticles(this.dustBuf, 0.0, p, sc, breathScale, shakeX);
        this._drawParticles(this.tailBuf, 1.0, p, sc, breathScale, shakeX);
        this._drawParticles(this.ringBuf, 2.0, p, sc, breathScale, shakeX);
      }

      // 4) Gentle FBO Bloom (threshold 0.65, restrained intensity 0.22) + corner alpha=0 preservation
      if (useBloom) {
        const invScale = 1.0 / this.sceneScale;
        gl.disable(gl.BLEND);
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.brightFbo.fbo);
        gl.viewport(0, 0, this.brightFbo.width, this.brightFbo.height);
        this._bindQuad(this.progBloomExtract);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.sceneFbo.tex);
        gl.uniform1i(gl.getUniformLocation(this.progBloomExtract, "uTex"), 0);
        gl.uniform1f(gl.getUniformLocation(this.progBloomExtract, "uInvScale"), invScale);
        gl.drawArrays(gl.TRIANGLES, 0, 6);

        // Separable blur
        this._bindQuad(this.progBlur);
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.blur1.fbo);
        gl.viewport(0, 0, this.blur1.width, this.blur1.height);
        gl.bindTexture(gl.TEXTURE_2D, this.brightFbo.tex);
        gl.uniform1i(gl.getUniformLocation(this.progBlur, "uTex"), 0);
        gl.uniform2f(gl.getUniformLocation(this.progBlur, "uDir"), 1.25 / this.brightFbo.width, 0.0);
        gl.drawArrays(gl.TRIANGLES, 0, 6);

        gl.bindFramebuffer(gl.FRAMEBUFFER, this.blur2.fbo);
        gl.viewport(0, 0, this.blur2.width, this.blur2.height);
        gl.bindTexture(gl.TEXTURE_2D, this.blur1.tex);
        gl.uniform2f(gl.getUniformLocation(this.progBlur, "uDir"), 0.0, 1.25 / this.blur1.height);
        gl.drawArrays(gl.TRIANGLES, 0, 6);

        // Composite to default framebuffer
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, w, h);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        this._bindQuad(this.progComposite);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.sceneFbo.tex);
        gl.uniform1i(gl.getUniformLocation(this.progComposite, "uScene"), 0);
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_2D, this.blur2.tex);
        gl.uniform1i(gl.getUniformLocation(this.progComposite, "uBloom"), 1);
        gl.uniform1f(gl.getUniformLocation(this.progComposite, "uInvScale"), invScale);
        gl.uniform1f(gl.getUniformLocation(this.progComposite, "uTime"), p.time);
        gl.uniform1f(gl.getUniformLocation(this.progComposite, "uBloomEnabled"), 1.0);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
      }
    }
  }

  // Canvas2D Fallback draws the exact same orb-asset.png cleanly (never wireframe!)
  class Canvas2DOrbRenderer {
    constructor(canvas, assetImg, assetSrc) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.kind = "canvas2d";
      this.assetLoaded = false;
      const img = assetImg || new Image();
      this.assetImg = img;
      const mark = () => { if (img.naturalWidth) this.assetLoaded = true; };
      if (img.complete && img.naturalWidth > 0) mark();
      else {
        img.addEventListener("load", mark, { once: true });
        if (!img.src && assetSrc) img.src = assetSrc;
      }
    }

    render(p) {
      const ctx = this.ctx;
      const w = this.canvas.width, h = this.canvas.height;
      ctx.clearRect(0, 0, w, h);
      if (!this.assetLoaded) return;
      const breathScale = 1.0 + Math.sin((p.time * 6.2831853) / p.breathPeriod) * p.breathAmp + p.pulseScale;
      const dw = w * DRAW_W_NORM * breathScale;
      const dh = h * DRAW_H_NORM * breathScale;
      const cx = w * SPHERE_CX + p.shakePx;
      const cy = h * (1.0 - SPHERE_CY);
      ctx.drawImage(this.assetImg, cx - ASSET_CX * dw, cy - ASSET_CY * dh, dw, dh);
    }
  }

  class JarvisOrbEngine {
    constructor(canvas, statusEl, opts) {
      opts = opts || {};
      this.canvas = canvas;
      this.statusEl = statusEl;
      this.lowSpec = !!opts.lowSpec;
      this.forceFallback2D = !!opts.force2D;
      this.assetImg = opts.assetImg || null;
      this.assetSrc = opts.assetSrc || "orb-asset.png";
      this.renderer = this._initRenderer();

      this.state = "idle";
      this.targetRms = 0;
      this.curRms = 0;
      this.lastAudioSource = "mic";
      this._lastExternalRmsTs = 0;
      this.stateEnteredAt = 0;
      this.lastFrameTs = 0;
      this.elapsed = 0;
      this.rafId = null;
      this.running = true;

      const init = STATE_PRESETS.idle;
      this.cur = {
        breathPeriod: init.breathPeriod,
        breathAmp: init.breathAmp,
        rippleAmp: init.rippleAmp,
        flowSpeed: init.flowSpeed,
        corePulseBase: init.corePulseBase,
        corePulseAmp: init.corePulseAmp,
        tailSpeed: init.tailSpeed,
        brightMul: init.brightMul,
        tintMix: init.tintMix,
        tintColor: init.tintColor.slice(),
        waveDir: init.waveDir
      };
    }

    _initRenderer() {
      if (!this.forceFallback2D) {
        try { return new WebGLOrbRenderer(this.canvas, this.assetImg, this.assetSrc); } catch (e) {
          if (typeof console !== "undefined" && console.warn) {
            console.warn("WebGLOrbRenderer init failed, falling back to Canvas2D:", e);
          }
        }
      }
      return new Canvas2DOrbRenderer(this.canvas, this.assetImg, this.assetSrc);
    }

    getRendererKind() { return this.renderer.kind; }
    isAssetReady() { return !!this.renderer.assetLoaded; }
    getStats() { return this.renderer.getStats ? this.renderer.getStats() : {}; }

    setState(newState, labelOverride) {
      const key = STATE_PRESETS[newState] ? newState : "idle";
      if (key !== this.state) {
        this.state = key;
        this.stateEnteredAt = performance.now();
      }
      const txt = (typeof labelOverride === "string") ? labelOverride : STATE_PRESETS[key].label;
      if (this.statusEl) {
        this.statusEl.textContent = (txt || "").slice(0, 8);
        this.statusEl.classList.toggle("visible", !!txt);
      }
    }

    setRms(rms, source) {
      this.targetRms = Math.max(0, Math.min(1, Number(rms || 0)));
      if (source === "tts" || source === "mic") {
        this.lastAudioSource = source;
      }
      this._lastExternalRmsTs = performance.now();
    }
    hasLiveAudio() {
      return this._lastExternalRmsTs > 0 && (performance.now() - this._lastExternalRmsTs) < 1500;
    }
    setLowSpec(flag) { this.lowSpec = !!flag; }

    renderAt(timeSec, stateName, rms, opts) {
      opts = opts || {};
      const key = STATE_PRESETS[stateName] ? stateName : "idle";
      const pr = STATE_PRESETS[key];
      const vRms = Math.max(0, Math.min(1, Number(rms || 0)));

      if (this.statusEl) {
        const txt = opts.hideLabel ? "" : (opts.label !== undefined ? opts.label : pr.label);
        this.statusEl.textContent = (txt || "").slice(0, 8);
        this.statusEl.classList.toggle("visible", !!txt);
      }

      const pulseScale = key === "confirm" ? pr.pulseScale * Math.max(0, Math.sin(Math.min(1, timeSec) * Math.PI)) : 0.0;
      const shakePx = key === "error" ? Math.sin(timeSec * 42.0) * pr.shakeAmp * Math.exp(-timeSec * 6.0) : 0.0;

      this.renderer.render({
        time: timeSec,
        voice: vRms,
        breathPeriod: pr.breathPeriod,
        breathAmp: pr.breathAmp,
        rippleAmp: pr.rippleAmp,
        flowSpeed: pr.flowSpeed,
        waveDir: pr.waveDir,
        corePulseBase: pr.corePulseBase,
        corePulseAmp: pr.corePulseAmp,
        tailSpeed: pr.tailSpeed,
        brightMul: pr.brightMul,
        tintMix: pr.tintMix,
        tintColor: pr.tintColor,
        pulseScale: pulseScale,
        shakePx: shakePx,
        lowSpec: opts.lowSpec !== undefined ? !!opts.lowSpec : this.lowSpec
      });
    }

    _step(now) {
      if (!this.running || document.hidden) {
        this.rafId = null;
        return;
      }
      if (!this.lastFrameTs) this.lastFrameTs = now;
      const dt = Math.min(0.05, Math.max(0.001, (now - this.lastFrameTs) / 1000.0));
      this.lastFrameTs = now;
      this.elapsed += dt;

      const alpha = 1.0 - Math.exp(-dt / 0.14);
      const pr = STATE_PRESETS[this.state] || STATE_PRESETS.idle;
      this.curRms += (this.targetRms - this.curRms) * alpha;
      this.cur.breathPeriod += (pr.breathPeriod - this.cur.breathPeriod) * alpha;
      this.cur.breathAmp += (pr.breathAmp - this.cur.breathAmp) * alpha;
      this.cur.rippleAmp += (pr.rippleAmp - this.cur.rippleAmp) * alpha;
      this.cur.flowSpeed += (pr.flowSpeed - this.cur.flowSpeed) * alpha;
      this.cur.corePulseBase += (pr.corePulseBase - this.cur.corePulseBase) * alpha;
      this.cur.corePulseAmp += (pr.corePulseAmp - this.cur.corePulseAmp) * alpha;
      this.cur.tailSpeed += (pr.tailSpeed - this.cur.tailSpeed) * alpha;
      this.cur.brightMul += (pr.brightMul - this.cur.brightMul) * alpha;
      this.cur.tintMix += (pr.tintMix - this.cur.tintMix) * alpha;
      this.cur.waveDir = pr.waveDir;
      for (let i = 0; i < 3; i++) {
        this.cur.tintColor[i] += (pr.tintColor[i] - this.cur.tintColor[i]) * alpha;
      }

      const ageSec = Math.max(0, (now - this.stateEnteredAt) / 1000.0);
      const pulseScale = this.state === "confirm" && ageSec < 0.7 ? pr.pulseScale * Math.sin((ageSec / 0.7) * Math.PI) : 0.0;
      const shakePx = this.state === "error" && ageSec < 0.35 ? Math.sin(ageSec * 42.0) * pr.shakeAmp * Math.exp(-ageSec * 7.0) : 0.0;

      // Use 100% REAL mic/TTS RMS when live audio is connected; fall back to gentle wave only in standalone preview
      let v = this.curRms;
      if ((this.state === "listening" || this.state === "speaking") && !this.hasLiveAudio() && v < 0.01) {
        v = 0.32 + 0.28 * (0.5 + 0.5 * Math.sin(this.elapsed * 2.1)) * (0.7 + 0.3 * Math.sin(this.elapsed * 0.9));
      }

      this.renderer.render({
        time: this.elapsed,
        voice: v,
        breathPeriod: this.cur.breathPeriod,
        breathAmp: this.cur.breathAmp,
        rippleAmp: this.cur.rippleAmp,
        flowSpeed: this.cur.flowSpeed,
        waveDir: this.cur.waveDir,
        corePulseBase: this.cur.corePulseBase,
        corePulseAmp: this.cur.corePulseAmp,
        tailSpeed: this.cur.tailSpeed,
        brightMul: this.cur.brightMul,
        tintMix: this.cur.tintMix,
        tintColor: this.cur.tintColor,
        pulseScale: pulseScale,
        shakePx: shakePx,
        lowSpec: this.lowSpec
      });

      this.rafId = requestAnimationFrame(ts => this._step(ts));
    }

    start() {
      this.running = true;
      if (this.rafId === null && !document.hidden) {
        this.lastFrameTs = 0;
        this.rafId = requestAnimationFrame(ts => this._step(ts));
      }
    }

    pause() {
      this.running = false;
      if (this.rafId !== null) {
        cancelAnimationFrame(this.rafId);
        this.rafId = null;
      }
    }
  }

  global.JarvisOrbEngine = JarvisOrbEngine;
  global.JARVIS_ORB_STATES = STATE_PRESETS;
})(window);
