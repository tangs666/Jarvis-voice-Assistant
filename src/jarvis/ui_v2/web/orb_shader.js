/* Jarvis Orb v2 — Single-Context WebGL 9-Element Glass/Silk/Stardust Shader + Canvas2D Fallback.
 * 100% offline, zero external dependencies, single WebGL context.
 * Elements:
 *  ① Glass shell (bright #CFF6FF upper inner arc, soft violet lower inner arc, 15% rim, tiny glints)
 *  ② 3-4 primary internal silk ribbons (diagonal UL->LR, sheer center + 2-3x bright prismatic edges,
 *     front/back hemisphere depth occlusion in one fragment shader)
 *  ③ 5-8 secondary fine silk ribbons (1.6x speed, ~35% brightness)
 *  ④ Offset focal core light (-8%, +6%) with 3-layer bloom + micro starburst
 *  ⑤ ~300 internal stardust particles (pure shader hash noise, ~25% orbiting focal core)
 *  ⑥ Fine anisotropic silk/nebula fiber texture (~15% primary luminance)
 *  ⑦ 2 independent billboard external energy streamers (upper-right sweeping tail + bottom wrap)
 *  ⑧ Soft rotating outer nebula halo sprite (~0.25R width, low luminance)
 *  ⑨ Status text rendered strictly in HTML/CSS outside WebGL
 */
(function (global) {
  "use strict";

  const STATE_PRESETS = {
    idle: {
      speed: 0.22,
      coreBright: 0.60,
      widthBoost: 0.0,
      streamerAmp: 0.60,
      tintMix: 0.0,
      tintColor: [0.545, 0.361, 0.965],
      scanActive: 0.0,
      turbBoost: 0.0,
      label: ""
    },
    listening: {
      speed: 0.38,
      coreBright: 0.72,
      widthBoost: 0.14,
      streamerAmp: 1.20,
      tintMix: 0.0,
      tintColor: [0.373, 0.847, 0.941],
      scanActive: 0.0,
      turbBoost: 0.05,
      label: "我在听…"
    },
    thinking: {
      speed: 0.50,
      coreBright: 0.74,
      widthBoost: 0.08,
      streamerAmp: 1.05,
      tintMix: 0.0,
      tintColor: [0.545, 0.361, 0.965],
      scanActive: 1.0,
      turbBoost: 0.08,
      label: "正在处理…"
    },
    speaking: {
      speed: 0.44,
      coreBright: 0.78,
      widthBoost: 0.18,
      streamerAmp: 1.38,
      tintMix: 0.0,
      tintColor: [0.373, 0.847, 0.941],
      scanActive: 0.0,
      turbBoost: 0.06,
      label: "正在说…"
    },
    confirm: {
      speed: 0.28,
      coreBright: 0.80,
      widthBoost: 0.04,
      streamerAmp: 0.85,
      tintMix: 0.88,
      tintColor: [1.0, 0.690, 0.125], // #FFB020
      scanActive: 0.0,
      turbBoost: 0.0,
      label: "等你确认"
    },
    error: {
      speed: 0.36,
      coreBright: 0.72,
      widthBoost: 0.12,
      streamerAmp: 0.95,
      tintMix: 0.0,
      tintColor: [1.0, 0.361, 0.361], // #FF5C5C
      scanActive: 0.0,
      turbBoost: 0.55,
      label: "没做成"
    }
  };

  // Shared sphere geometry in normalized GL UV [0, 1]^2 (true circle!)
  const SPHERE_CX = 0.455;
  const SPHERE_CY = 0.515;
  const SPHERE_R = 0.365; // ~73% core diameter, ~78% incl. luminous glass rim

  const QUAD_VS = `
    attribute vec2 aPos;
    attribute vec2 aUv;
    varying vec2 vUv;
    void main() {
      vUv = aUv;
      gl_Position = vec4(aPos, 0.0, 1.0);
    }
  `;

  // Program 1: Element ⑧ — Soft rotating outer nebula halo sprite
  const HALO_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform float uTime;
    uniform float uHueShift;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uCoreBright;
    uniform float uErrorFlash;
    uniform float uMaskCore;

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }
    float noise(vec2 p) {
      vec2 i = floor(p);
      vec2 f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
        mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x),
        f.y
      );
    }
    float fbm(vec2 p) {
      float s = 0.0;
      float a = 0.5;
      mat2 rot = mat2(0.8, 0.6, -0.6, 0.8);
      for (int i = 0; i < 4; i++) {
        s += a * noise(p);
        p = rot * p * 2.04 + 0.3;
        a *= 0.5;
      }
      return s;
    }

    vec3 applyTint(vec3 c) {
      float lum = dot(c, vec3(0.299, 0.587, 0.114));
      vec3 amb = mix(uTintColor * (lum * 1.15 + 0.08), uTintColor, 0.25);
      c = mix(c, amb, uTintMix);
      c = mix(c, vec3(1.0, 0.28, 0.30) * (lum * 1.1 + 0.22), uErrorFlash * 0.72);
      return c;
    }

    void main() {
      vec2 p = vUv - vec2(${SPHERE_CX.toFixed(4)}, ${SPHERE_CY.toFixed(4)});
      float d = length(p) / ${SPHERE_R.toFixed(4)};
      // Very subtle outer nebula wreath width ~0.25R around contour
      float wreath = exp(-pow((d - 1.10) / 0.22, 2.0));
      float outerFade = smoothstep(1.48, 0.92, d);
      float ang = atan(p.y, p.x);
      vec2 swirl = vec2(ang * 1.6 - uTime * 0.11, d * 2.8 + uTime * 0.05);
      float neb = fbm(swirl) * 0.7 + fbm(swirl * 1.9 - uTime * 0.08) * 0.3;

      vec3 purple = vec3(0.545, 0.361, 0.965); // #8B5CF6
      vec3 blue   = vec3(0.247, 0.420, 1.000); // #3F6BFF
      vec3 cyan   = vec3(0.373, 0.847, 0.941); // #5FD8F0
      vec3 col = mix(blue, purple, smoothstep(0.25, 0.78, neb));
      col = mix(col, cyan, smoothstep(0.75, 1.0, neb) * 0.32);

      // Zero rectangular edge clipping near canvas borders
      float border = smoothstep(0.0, 0.08, vUv.x) * smoothstep(1.0, 0.92, vUv.x)
                   * smoothstep(0.0, 0.08, vUv.y) * smoothstep(1.0, 0.92, vUv.y);
      float breath = 0.88 + 0.12 * sin(uTime * 1.96);
      float alpha = wreath * outerFade * border * (0.14 + 0.22 * neb) * (0.72 + 0.28 * uCoreBright) * breath;
      if (uMaskCore > 0.5) alpha *= 0.25;
      col = applyTint(col);
      gl_FragColor = vec4(col * alpha, alpha);
    }
  `;

  // Program 2: Element ⑦ — Independent Billboard External Energy Streamers (Upper-Right Tail & Bottom Wrap)
  const STREAMER_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform float uTime;
    uniform float uStreamKind; // 0.0 = upper-right sweeping tail, 1.0 = bottom/bottom-left wrap
    uniform float uStreamAmp;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uErrorFlash;
    uniform float uTurbBoost;

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }
    float noise(vec2 p) {
      vec2 i = floor(p);
      vec2 f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
        mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x),
        f.y
      );
    }
    float fbm(vec2 p) {
      float s = 0.0, a = 0.5;
      for (int i = 0; i < 4; i++) {
        s += a * noise(p);
        p = p * 2.07 + vec2(1.7, -1.2);
        a *= 0.5;
      }
      return s;
    }

    vec3 applyTint(vec3 c) {
      float lum = dot(c, vec3(0.299, 0.587, 0.114));
      vec3 amb = mix(uTintColor * (lum * 1.1 + 0.08), uTintColor, 0.28);
      c = mix(c, amb, uTintMix);
      c = mix(c, vec3(1.0, 0.30, 0.32) * (lum + 0.18), uErrorFlash * 0.65);
      return c;
    }

    float dustLayer(vec2 p, float scale, float t) {
      vec2 g = p * scale;
      vec2 id = floor(g);
      vec2 f = fract(g) - 0.5;
      float r = hash(id);
      if (r < 0.72) return 0.0;
      vec2 offs = vec2(hash(id + 3.1) - 0.5, hash(id + 7.7) - 0.5) * 0.58;
      offs.x += sin(t * (0.6 + r) + r * 20.0) * 0.08;
      float d = length(f - offs);
      float sz = 0.055 + 0.065 * hash(id + 11.3);
      return smoothstep(sz, 0.0, d) * (0.55 + 0.9 * fract(r * 17.3));
    }

    void main() {
      float t = uTime * 0.6; // Element ⑦: ~0.6x primary speed
      vec3 purple = vec3(0.545, 0.361, 0.965); // #8B5CF6
      vec3 blue   = vec3(0.247, 0.420, 1.000); // #3F6BFF
      vec3 cyan   = vec3(0.373, 0.847, 0.941); // #5FD8F0
      vec3 pink   = vec3(0.753, 0.518, 0.988); // #C084FC

      if (uStreamKind < 0.5) {
        // Billboard #1: Upper-Right sweeping energy tail (broad silk root tapering gracefully off edge)
        float u = vUv.x; // 0 = emerging from sphere upper-right rim, 1 = outer tip
        float v = vUv.y - 0.5;

        // Graceful silk S-wave flowing outward (zero uniform spin)
        float wave = 0.14 * sin(u * 4.4 - t * 1.25) + 0.05 * sin(u * 7.8 + t * 0.72);
        wave += uTurbBoost * 0.08 * sin(u * 14.0 - t * 5.0);
        float center = wave - 0.04 * (1.0 - u) + 0.10 * u;
        float dv = v - center;

        // Bold root (~12%+ diameter) tapering cleanly into a shimmering point (visible even at 48px!)
        float halfW = mix(0.28, 0.065, pow(u, 0.68)) * (0.94 + 0.14 * uStreamAmp);
        float env = exp(-pow(abs(dv) / halfW, 1.75));

        float wNoise = fbm(vec2(u * 3.0 - t * 0.7, dv * 4.5 + sin(u * 3.5) * 0.6));
        float strand1 = pow(1.0 - abs(sin((dv / max(0.05, halfW)) * 2.6 + wNoise * 2.8 - t * 1.0)), 3.0);
        float strand2 = pow(1.0 - abs(sin((dv / max(0.05, halfW)) * 4.6 - wNoise * 2.4 + t * 0.8)), 4.5) * 0.75;
        float edgeBright = smoothstep(0.22, 0.90, abs(dv) / halfW) * smoothstep(1.38, 0.86, abs(dv) / halfW);

        float rootFade = smoothstep(0.0, 0.10, u);
        float tipFade  = pow(smoothstep(1.0, 0.04, u), 0.72);
        float vEdge = smoothstep(0.50, 0.30, abs(v));

        float dust = dustLayer(vec2(u * 1.5 - t * 0.07, v), 17.0, t) * env * smoothstep(0.0, 0.16, u);
        float intensity = (0.58 * env + 0.92 * env * strand1 + 0.56 * env * strand2 + 0.68 * edgeBright * env);
        intensity *= rootFade * tipFade * vEdge * (0.85 + 0.30 * uStreamAmp);
        intensity += dust * 1.35 * tipFade * vEdge;

        vec3 col = mix(purple, blue, smoothstep(0.06, 0.48, u));
        col = mix(col, cyan, smoothstep(0.32, 0.88, u) * 0.58 + strand2 * 0.28);
        col = mix(col, pink, strand1 * 0.36 * (1.0 - u * 0.6));
        col = applyTint(col);

        float alpha = clamp(intensity * 0.98, 0.0, 0.96);
        gl_FragColor = vec4(col * alpha, alpha);
      } else {
        // Billboard #2: Thinner lower & bottom-left wrapping energy ribbon with stardust veil
        float u = vUv.x; // 0 = left edge, 1 = right edge beneath sphere
        float v = vUv.y - 0.5;
        float arc = -0.18 * (1.0 - pow((u - 0.50) * 1.95, 2.0));
        float wave = 0.055 * sin(u * 6.2 + t * 1.05) + 0.03 * cos(u * 9.5 - t * 0.8);
        float dv = v - (arc + wave + 0.04);

        float w1 = mix(0.125, 0.085, abs(u - 0.5) * 1.6);
        float rib1 = exp(-pow(abs(dv) / w1, 1.7));
        float brightEdge = pow(1.0 - clamp(abs(abs(dv) - w1 * 0.55) / (w1 * 0.55), 0.0, 1.0), 2.5);

        float dv2 = v - (arc * 0.72 - 0.08 + 0.04 * sin(u * 5.2 - t * 0.9));
        float rib2 = exp(-pow(abs(dv2) / 0.062, 1.9)) * 0.68;

        float xFade = smoothstep(0.0, 0.18, u) * smoothstep(1.0, 0.82, u);
        float yFade = smoothstep(0.50, 0.26, abs(v));
        float dust = dustLayer(vec2(u * 1.8 + t * 0.05, v * 0.9), 21.0, t) * (rib1 + rib2);

        float intensity = (rib1 * 0.48 + rib1 * brightEdge * 0.78 + rib2 * 0.62 + dust * 1.15);
        intensity *= xFade * yFade * (0.82 + 0.28 * uStreamAmp);

        vec3 col = mix(cyan, purple, smoothstep(0.12, 0.72, u));
        col = mix(col, pink, brightEdge * 0.40);
        col = mix(col, blue, rib2 * 0.48);
        col = applyTint(col);

        float alpha = clamp(intensity * 0.95, 0.0, 0.92);
        gl_FragColor = vec4(col * alpha, alpha);
      }
    }
  `;

  // Program 3: Main Sphere Fragment Shader (Elements ① ② ③ ④ ⑤ ⑥ + depth occlusion + scan + grain)
  const SPHERE_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform float uTime;
    uniform float uSpeed;
    uniform float uCoreBright;
    uniform float uWidthBoost;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uScanPhase;
    uniform float uScanActive;
    uniform float uErrorFlash;
    uniform float uTurbBoost;
    uniform float uLowSpec;
    uniform float uMaskCore;

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }
    float noise(vec2 p) {
      vec2 i = floor(p);
      vec2 f = fract(p);
      f = f * f * (3.0 - 2.0 * f);
      return mix(
        mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x),
        mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x),
        f.y
      );
    }
    float fbm(vec2 p) {
      float s = 0.0, a = 0.5;
      mat2 rot = mat2(0.80, 0.60, -0.60, 0.80);
      for (int i = 0; i < 4; i++) {
        s += a * noise(p);
        p = rot * p * 2.05 + vec2(0.45, -0.25);
        a *= 0.5;
      }
      return s;
    }

    // Smooth flowing organza silk ribbon sheet (sheer dark interior, 2-3x luminous feathered edges)
    vec2 silkRibbon(vec2 uv, float phase, float freq, float width, float turb, float angle) {
      float c = cos(angle), s = sin(angle);
      vec2 p = mat2(c, -s, s, c) * uv;
      float w1 = sin(p.x * freq + phase);
      float w2 = sin(p.x * (freq * 1.48) - phase * 0.65 + 1.3);
      float warp = (fbm(p * 1.15 + vec2(phase * 0.16, -phase * 0.10)) - 0.5) * (0.24 + turb * 0.45);
      float center = 0.30 * w1 + 0.14 * w2 + warp;
      float halfW = width * (0.62 + 0.52 * (0.5 + 0.5 * sin(p.x * 1.7 + phase * 0.55)));
      float d = abs(p.y - center) / max(0.018, halfW);
      // Translucent sheer body + crisp luminous feathered edges (never blown-out solid lightning!)
      float body = smoothstep(1.10, 0.12, d) * 0.18;
      float edge = exp(-pow((d - 0.90) / 0.20, 2.0)) * 0.72;
      float innerFold = exp(-pow((d - 0.36) / 0.18, 2.0)) * 0.16;
      return vec2(body, edge + innerFold);
    }

    // Prismatic palette strictly locked to 240°-285° (cyan <= 15% area)
    vec3 ribbonPalette(float t) {
      vec3 cyan   = vec3(0.373, 0.847, 0.941); // #5FD8F0
      vec3 blue   = vec3(0.247, 0.420, 1.000); // #3F6BFF
      vec3 purple = vec3(0.545, 0.361, 0.965); // #8B5CF6
      vec3 pink   = vec3(0.753, 0.518, 0.988); // #C084FC
      vec3 c1 = mix(cyan, blue, smoothstep(0.0, 0.28, t));
      vec3 c2 = mix(c1, purple, smoothstep(0.24, 0.68, t));
      return mix(c2, pink, smoothstep(0.65, 1.0, t));
    }

    // Shader-only stardust grid (zero vertex buffers)
    float stardustField(vec2 p, float gridN, float t, float orbitFrac) {
      float acc = 0.0;
      vec2 g = p * gridN;
      vec2 id = floor(g);
      vec2 f = fract(g) - 0.5;
      float r = hash(id + 17.3);
      // Denser in lower and right half
      float density = 0.62 + 0.16 * smoothstep(-0.3, 0.8, p.x) + 0.16 * smoothstep(0.3, -0.8, p.y);
      if (r < (1.0 - density * 0.46)) return 0.0;
      vec2 offs = vec2(hash(id + 3.7) - 0.5, hash(id + 9.1) - 0.5) * 0.56;
      if (orbitFrac > 0.5) {
        float oa = t * 0.18 + r * 6.28318;
        offs += vec2(cos(oa), sin(oa)) * 0.08;
      } else {
        offs += vec2(sin(t * 0.22 + r * 12.0), cos(t * 0.18 + r * 9.0)) * 0.05;
      }
      float d = length(f - offs);
      float rad = 0.055 + 0.075 * hash(id + 23.1);
      float lum = 0.5 + hash(id + 41.9); // 0.5x ~ 1.5x random brightness
      float twinkle = 0.82 + 0.18 * sin(t * (1.2 + r * 2.0) + r * 18.0);
      acc += smoothstep(rad, 0.0, d) * lum * twinkle;
      return acc;
    }

    vec3 applyStateTint(vec3 c) {
      float lum = dot(c, vec3(0.299, 0.587, 0.114));
      vec3 amb = mix(uTintColor * (lum * 1.12 + 0.06), uTintColor, 0.22);
      c = mix(c, amb, uTintMix);
      c = mix(c, vec3(1.0, 0.24, 0.28) * (lum * 1.05 + 0.30), uErrorFlash * 0.78);
      return c;
    }

    void main() {
      vec2 q = (vUv - vec2(${SPHERE_CX.toFixed(4)}, ${SPHERE_CY.toFixed(4)})) / ${SPHERE_R.toFixed(4)};
      float r2 = dot(q, q);
      if (r2 > 1.04) {
        gl_FragColor = vec4(0.0);
        return;
      }
      float r = sqrt(max(0.0, r2));
      float mask = smoothstep(1.015, 0.985, r);
      float nz = sqrt(max(0.0, 1.0 - min(1.0, r2)));
      float t = uTime;

      // Dual-frequency phase drivers (12-20s full organic cycle, zero uniform rotation)
      float ph1 = sin(t * 0.39) * 1.4 + sin(t * 0.21 + 0.8) * 0.9 + t * uSpeed * 0.55;
      float ph2 = sin(t * 0.33 + 1.5) * 1.2 + sin(t * 0.17) * 1.1 - t * uSpeed * 0.42;
      float wScale = 1.0 + uWidthBoost;
      float turb = 0.08 + uTurbBoost;

      // Deep translucent glass interior base (moderately dark with radial depth)
      vec3 baseCol = mix(vec3(0.048, 0.062, 0.145), vec3(0.022, 0.024, 0.065), smoothstep(0.0, 0.95, r));
      vec3 acc = baseCol;

      // --- Mask-core inspection mode shows pure glass contour thickness only ---
      if (uMaskCore < 0.5) {
        vec2 focal = vec2(-0.08, 0.06);
        float fd_pre = length(q - focal);
        // Gentle clear-window right around focal core dot so the starburst remains the hero focal point!
        float coreClear = 0.44 + 0.56 * smoothstep(0.07, 0.38, fd_pre);

        // 3D spherical projection for BACK hemisphere (dimmed 40% + softer ~1.5px blur)
        vec2 backUv = q / (1.0 + (1.0 - nz) * 0.35) * 0.92;
        vec3 backCol = vec3(0.0);
        float bw = 1.42;
        vec2 br1 = silkRibbon(backUv + vec2(0.05, -0.04), ph1 * 0.85, 2.3, 0.25 * wScale * bw, turb, -0.68);
        vec2 br2 = silkRibbon(backUv + vec2(-0.08, 0.10), ph2 * 0.90 + 1.7, 2.7, 0.21 * wScale * bw, turb, -0.45);
        backCol += ribbonPalette(0.68 + 0.25 * backUv.x) * (br1.x * 0.55 + br1.y * 0.65);
        backCol += ribbonPalette(0.35 + 0.35 * backUv.y) * (br2.x * 0.48 + br2.y * 0.58);
        acc += backCol * 0.55 * coreClear; // back hemisphere dimmed 40%+

        // Element ③: Secondary fine silk ribbons (6 strands, 1.6x speed, ~35% primary luminance)
        float secSpeed = t * uSpeed * 1.6;
        vec3 secCol = vec3(0.0);
        vec2 frontUv = q / (0.72 + 0.38 * nz);
        if (uLowSpec < 0.5) {
          for (int i = 0; i < 6; i++) {
            float fi = float(i);
            float ang = -0.78 + fi * 0.26 + 0.10 * sin(secSpeed * 0.28 + fi);
            float ph = secSpeed * (0.45 + fi * 0.08) + fi * 2.1;
            vec2 off = vec2(sin(fi * 3.1) * 0.32, cos(fi * 2.7) * 0.30);
            vec2 sr = silkRibbon(frontUv + off, ph, 3.2 + fi * 0.4, 0.095 * wScale, turb * 0.65, ang);
            secCol += ribbonPalette(fract(fi * 0.18 + 0.25)) * (sr.x * 0.25 + sr.y * 0.42);
          }
          acc += secCol * 0.34 * (0.60 + 0.40 * nz) * coreClear;
        }

        // Element ②: Front-hemisphere Primary Silk Ribbons (3 sweeping organza sheets with prismatic edge dispersion)
        float disp = 0.013; // clear cyan/pink chromatic split at 400% zoom
        vec2 rA_c = silkRibbon(frontUv + vec2(disp, disp * 0.5) + vec2(-0.08, 0.22), ph1, 2.05, 0.26 * wScale, turb, -0.58);
        vec2 rA_m = silkRibbon(frontUv + vec2(-0.08, 0.22), ph1, 2.05, 0.26 * wScale, turb, -0.58);
        vec2 rA_p = silkRibbon(frontUv - vec2(disp, disp * 0.5) + vec2(-0.08, 0.22), ph1, 2.05, 0.26 * wScale, turb, -0.58);
        vec3 colA = vec3(
          ribbonPalette(0.14 + 0.52 * (frontUv.x * 0.5 + 0.5)).r * (rA_c.x + rA_c.y * 1.15),
          ribbonPalette(0.22 + 0.52 * (frontUv.x * 0.5 + 0.5)).g * (rA_m.x + rA_m.y * 1.15),
          ribbonPalette(0.48 + 0.42 * (frontUv.x * 0.5 + 0.5)).b * (rA_p.x + rA_p.y * 1.15)
        );
        colA += vec3(0.753, 0.518, 0.988) * rA_p.y * 0.32;

        vec2 rB = silkRibbon(frontUv + vec2(0.10, -0.26), ph2 + 2.2, 2.35, 0.22 * wScale, turb, -0.78);
        vec2 rB_p = silkRibbon(frontUv + vec2(0.10 - disp, -0.26 + disp), ph2 + 2.2, 2.35, 0.22 * wScale, turb, -0.78);
        vec3 colB = ribbonPalette(0.40 + 0.48 * (0.5 - frontUv.y * 0.5)) * (rB.x * 0.72 + rB.y * 1.25);
        colB += vec3(0.373, 0.847, 0.941) * rB_p.y * 0.28;

        vec2 rC = silkRibbon(frontUv + vec2(-0.02, -0.02), ph1 * 0.68 - ph2 * 0.42 + 4.1, 1.95, 0.19 * wScale, turb, -0.24);
        vec3 colC = ribbonPalette(0.74 - 0.38 * (frontUv.x * 0.5 + 0.5)) * (rC.x * 0.55 + rC.y * 1.10);

        float frontBoost = (0.72 + 0.42 * nz) * coreClear;
        vec3 primarySilk = (colA * 0.64 + colB * 0.60 + colC * 0.48) * frontBoost;

        if (uLowSpec > 0.5) {
          acc += primarySilk * 0.95;
        } else {
          // Element ⑥: Fine anisotropic silk/nebula fiber texture (~15% primary luminance)
          vec2 fibUv = mat2(0.78, -0.62, 0.62, 0.78) * frontUv;
          float fib = sin(fibUv.y * 58.0 + fbm(fibUv * 4.5 + ph1 * 0.35) * 7.0) * 0.5 + 0.5;
          fib = pow(fib, 4.5) * (0.20 + 0.80 * clamp(rA_m.x * 2.0 + rB.x * 2.0 + rC.x * 2.0, 0.0, 1.0));
          acc += primarySilk + ribbonPalette(0.55) * fib * 0.16 * coreClear;

          // Element ⑤: Internal stardust (~300 shader hash particles, denser lower-right, ~25% orbiting core)
          float d1 = stardustField(q, 11.0, t, 0.0);
          float d2 = stardustField(q - focal, 14.0, t, 1.0); // orbiting core
          float d3 = stardustField(q + vec2(0.21, 0.13), 16.0, t * 0.8, 0.0);
          float dustTot = d1 * 0.82 + d2 * 1.05 + d3 * 0.68;
          vec3 dustCol = mix(vec3(0.725, 0.949, 1.0), vec3(0.753, 0.518, 0.988), hash(floor(q * 11.0)));
          acc += dustCol * dustTot * (0.48 + 0.52 * nz);
        }

        // Thinking state: 1.6s expanding radial scan ring from core to rim
        if (uScanActive > 0.01) {
          float sRad = uScanPhase;
          float ring = exp(-pow((r - sRad) / 0.042, 2.0)) * (1.0 - sRad * 0.50);
          acc += vec3(0.42, 0.86, 1.0) * ring * 0.78 * uScanActive;
        }

        // Element ④: Hero Focal Core Light offset upper-left (-8%, +6%) with crisp dot + 3-layer bloom + starburst
        vec2 fc = q - focal;
        float fd = length(fc);
        float coreDot = smoothstep(0.056, 0.012, fd); // ~3.5% diameter crisp #EAFBFF dot
        float innerRing = exp(-pow((fd - 0.105) / 0.018, 2.0)) * 0.58; // delicate glowing reticle halo like reference!
        float bloom1 = exp(-pow(fd / 0.115, 1.55));    // tight #B9F2FF (~8% radius)
        float bloom2 = exp(-pow(fd / 0.24, 1.75));     // mid soft cyan (~18%)
        float bloom3 = exp(-pow(fd / 0.48, 1.65));     // outer blue-violet (~35%)
        float fa = atan(fc.y, fc.x);
        float rays = pow(abs(cos(fa * 10.0 + t * 0.12)), 8.0) * exp(-fd * 5.8) * 0.62;
        float coreGain = uCoreBright * (0.94 + 0.06 * sin(t * 1.96)); // subtle 3.2s idle breath
        vec3 coreCol = vec3(0.918, 0.984, 1.0) * coreDot * 1.85
                     + vec3(0.725, 0.949, 1.0) * (bloom1 * 0.95 + innerRing + rays)
                     + vec3(0.373, 0.847, 0.941) * bloom2 * 0.48
                     + vec3(0.360, 0.340, 0.980) * bloom3 * 0.30;
        acc += coreCol * coreGain;
      } else {
        // Pure glass shell silhouette inspection view (core & ribbons masked)
        acc = vec3(0.025, 0.032, 0.072);
      }

      // Element ①: Thick Refractive Glass Shell (upper #CFF6FF bright arc, subtle purple lower rim, 15% hairline)
      float ang = atan(q.y, q.x); // -pi..pi
      // Upper-left bright inner caustic arc (60°..168°)
      float upperArc = exp(-pow((r - 0.945) / 0.038, 2.0))
                     * (0.42 + 0.58 * smoothstep(-0.2, 0.95, q.y * 0.78 - q.x * 0.55));
      float sharpUpper = exp(-pow((r - 0.968) / 0.011, 2.0))
                       * smoothstep(-0.1, 0.85, q.y * 0.75 - q.x * 0.62);
      // Lower inner faint violet reflection
      float lowerArc = exp(-pow((r - 0.935) / 0.042, 2.0))
                     * smoothstep(0.1, 0.88, -q.y * 0.82 + q.x * 0.35) * 0.32;
      // Outer crisp 1px silhouette hairline at ~15% white-cyan
      float rimHair = exp(-pow((r - 0.990) / 0.008, 2.0)) * 0.24;
      // Tiny tight specular glints (upper-left & lower-right, total white <= 3%)
      float glintUL = exp(-pow(length(q - vec2(-0.54, 0.56)) / 0.068, 2.0)) * 0.62;
      float glintLR = exp(-pow(length(q - vec2(0.56, -0.50)) / 0.052, 2.0)) * 0.30;
      // Subtle Fresnel glass depth shadow on inner lip
      float fresnel = pow(1.0 - nz, 3.0);

      vec3 glassCol = vec3(0.812, 0.965, 1.0) * (sharpUpper * 0.98 + glintUL + glintLR * 0.6)
                    + vec3(0.373, 0.847, 0.941) * upperArc * 0.55
                    + vec3(0.545, 0.361, 0.965) * (lowerArc + fresnel * 0.28)
                    + vec3(0.812, 0.965, 1.0) * rimHair;
      acc += glassCol;

      // Apply state tint (confirm amber / error red flash)
      acc = applyStateTint(acc);

      // Soft highlight shoulder (keeps rich jewel tones, never blows out to flat white)
      acc = acc / (1.0 + acc * 0.42);

      // Film grain 2.5% to prevent color banding (Section 5.4)
      float grain = (hash(vUv * 320.0 + fract(t * 7.1)) - 0.5) * 0.028;
      acc = max(vec3(0.0), acc + grain);

      // Alpha is cleanly circular with subtle outer feathered glow (zero rectangular edge)
      float alpha = mask * clamp(0.86 + fresnel * 0.14 + sharpUpper * 0.20, 0.0, 1.0);
      gl_FragColor = vec4(acc * alpha, alpha);
    }
  `;

  function compileShader(gl, type, source) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, source);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      throw new Error("Shader compile error: " + gl.getShaderInfoLog(sh));
    }
    return sh;
  }

  function createProgram(gl, vsSrc, fsSrc) {
    const prog = gl.createProgram();
    gl.attachShader(prog, compileShader(gl, gl.VERTEX_SHADER, vsSrc));
    gl.attachShader(prog, compileShader(gl, gl.FRAGMENT_SHADER, fsSrc));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      throw new Error("Program link error: " + gl.getProgramInfoLog(prog));
    }
    return prog;
  }

  function createQuadBuffer(gl, x0, y0, x1, y1) {
    // Interleaved [clipX, clipY, u, v] for two triangles
    const data = new Float32Array([
      x0, y0, 0, 0,
      x1, y0, 1, 0,
      x0, y1, 0, 1,
      x0, y1, 0, 1,
      x1, y0, 1, 0,
      x1, y1, 1, 1
    ]);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    return buf;
  }

  class WebGLOrbRenderer {
    constructor(canvas) {
      this.canvas = canvas;
      const gl = canvas.getContext("webgl", {
        alpha: true,
        premultipliedAlpha: true,
        antialias: true,
        preserveDrawingBuffer: true
      });
      if (!gl) {
        throw new Error("WebGL unavailable");
      }
      this.gl = gl;
      this.kind = "webgl";
      this.progHalo = createProgram(gl, QUAD_VS, HALO_FS);
      this.progStream = createProgram(gl, QUAD_VS, STREAMER_FS);
      this.progSphere = createProgram(gl, QUAD_VS, SPHERE_FS);

      // Full quad for halo & sphere
      this.quadFull = createQuadBuffer(gl, -1, -1, 1, 1);
      // Billboard #1: upper-right sweeping energy tail (emerges clearly from upper-right rim)
      this.quadTailRight = createQuadBuffer(gl, 0.24, -0.02, 1.00, 0.68);
      // Billboard #2: lower & bottom-left wrapping energy ribbon
      this.quadTailBottom = createQuadBuffer(gl, -0.96, -0.94, 0.78, -0.28);

      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.clearColor(0, 0, 0, 0);
    }

    _bindQuad(prog, buf) {
      const gl = this.gl;
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      const aPos = gl.getAttribLocation(prog, "aPos");
      const aUv = gl.getAttribLocation(prog, "aUv");
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 16, 0);
      gl.enableVertexAttribArray(aUv);
      gl.vertexAttribPointer(aUv, 2, gl.FLOAT, false, 16, 8);
    }

    render(p) {
      const gl = this.gl;
      gl.viewport(0, 0, this.canvas.width, this.canvas.height);
      gl.clear(gl.COLOR_BUFFER_BIT);

      const lowSpec = p.lowSpec ? 1.0 : 0.0;
      const maskCore = p.maskCore ? 1.0 : 0.0;

      // 1) Element ⑧ Outer Nebula Halo Sprite
      if (!p.lowSpec) {
        this._bindQuad(this.progHalo, this.quadFull);
        gl.uniform1f(gl.getUniformLocation(this.progHalo, "uTime"), p.time);
        gl.uniform1f(gl.getUniformLocation(this.progHalo, "uHueShift"), 0.0);
        gl.uniform1f(gl.getUniformLocation(this.progHalo, "uTintMix"), p.tintMix);
        gl.uniform3fv(gl.getUniformLocation(this.progHalo, "uTintColor"), p.tintColor);
        gl.uniform1f(gl.getUniformLocation(this.progHalo, "uCoreBright"), p.coreBright);
        gl.uniform1f(gl.getUniformLocation(this.progHalo, "uErrorFlash"), p.errorFlash);
        gl.uniform1f(gl.getUniformLocation(this.progHalo, "uMaskCore"), maskCore);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
      }

      // 2) Element ⑦ External Energy Streamers (TWO independent billboard quads)
      if (!p.lowSpec && !p.maskCore) {
        const sProg = this.progStream;
        this._bindQuad(sProg, this.quadTailBottom);
        gl.uniform1f(gl.getUniformLocation(sProg, "uTime"), p.time);
        gl.uniform1f(gl.getUniformLocation(sProg, "uStreamKind"), 1.0);
        gl.uniform1f(gl.getUniformLocation(sProg, "uStreamAmp"), p.streamerAmp);
        gl.uniform1f(gl.getUniformLocation(sProg, "uTintMix"), p.tintMix);
        gl.uniform3fv(gl.getUniformLocation(sProg, "uTintColor"), p.tintColor);
        gl.uniform1f(gl.getUniformLocation(sProg, "uErrorFlash"), p.errorFlash);
        gl.uniform1f(gl.getUniformLocation(sProg, "uTurbBoost"), p.turbBoost);
        gl.drawArrays(gl.TRIANGLES, 0, 6);

        this._bindQuad(sProg, this.quadTailRight);
        gl.uniform1f(gl.getUniformLocation(sProg, "uStreamKind"), 0.0);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
      }

      // 3) Main Sphere (Elements ① ② ③ ④ ⑤ ⑥ + depth occlusion + scan + grain)
      const sp = this.progSphere;
      this._bindQuad(sp, this.quadFull);
      gl.uniform1f(gl.getUniformLocation(sp, "uTime"), p.time);
      gl.uniform1f(gl.getUniformLocation(sp, "uSpeed"), p.speed);
      gl.uniform1f(gl.getUniformLocation(sp, "uCoreBright"), p.coreBright);
      gl.uniform1f(gl.getUniformLocation(sp, "uWidthBoost"), p.widthBoost);
      gl.uniform1f(gl.getUniformLocation(sp, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(sp, "uTintColor"), p.tintColor);
      gl.uniform1f(gl.getUniformLocation(sp, "uScanPhase"), p.scanPhase);
      gl.uniform1f(gl.getUniformLocation(sp, "uScanActive"), p.scanActive);
      gl.uniform1f(gl.getUniformLocation(sp, "uErrorFlash"), p.errorFlash);
      gl.uniform1f(gl.getUniformLocation(sp, "uTurbBoost"), p.turbBoost);
      gl.uniform1f(gl.getUniformLocation(sp, "uLowSpec"), lowSpec);
      gl.uniform1f(gl.getUniformLocation(sp, "uMaskCore"), maskCore);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
    }
  }

  // Fallback renderer when WebGL is unavailable (keeps glass shell, 3 flowing ribbons & core!)
  class Canvas2DOrbRenderer {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.kind = "canvas2d";
    }

    render(p) {
      const ctx = this.ctx;
      const w = this.canvas.width, h = this.canvas.height;
      ctx.clearRect(0, 0, w, h);
      const cx = w * SPHERE_CX;
      const cy = h * (1.0 - SPHERE_CY);
      const r = w * SPHERE_R;
      const t = p.time;

      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.clip();

      const bg = ctx.createRadialGradient(cx, cy, r * 0.1, cx, cy, r);
      bg.addColorStop(0, "#101630");
      bg.addColorStop(1, "#060812");
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, w, h);

      // 3 translucent-center / bright-edge dual-sine silk ribbons
      const baseColor = p.tintMix > 0.3 ? "#FFB020" : (p.errorFlash > 0.2 ? "#FF5C5C" : "#8B5CF6");
      const edgeColor = p.tintMix > 0.3 ? "#FFE0A3" : (p.errorFlash > 0.2 ? "#FF9E9E" : "#5FD8F0");
      for (let i = 0; i < 3; i++) {
        ctx.beginPath();
        for (let s = -1.2; s <= 1.2; s += 0.08) {
          const ang = -0.62 + i * 0.35;
          const lx = s * r;
          const ly = (Math.sin(s * 2.8 + t * (0.45 + i * 0.12) + i * 2.1) * 0.32 + Math.sin(s * 4.5 - t * 0.3) * 0.12) * r;
          const px = cx + lx * Math.cos(ang) - ly * Math.sin(ang);
          const py = cy + lx * Math.sin(ang) + ly * Math.cos(ang);
          if (s <= -1.19) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        }
        ctx.strokeStyle = baseColor + "66";
        ctx.lineWidth = r * (0.16 - i * 0.025) * (1 + p.widthBoost);
        ctx.lineCap = "round";
        ctx.stroke();

        ctx.strokeStyle = edgeColor + "CC";
        ctx.lineWidth = 2.4;
        ctx.stroke();
      }

      // Offset focal core light (-8%, +6%)
      const fx = cx - r * 0.08, fy = cy - r * 0.06;
      const cg = ctx.createRadialGradient(fx, fy, 1, fx, fy, r * 0.42);
      cg.addColorStop(0, "#EAFBFF");
      cg.addColorStop(0.22, "#B9F2FFAA");
      cg.addColorStop(0.55, "#5FD8F044");
      cg.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = cg;
      ctx.beginPath();
      ctx.arc(fx, fy, r * 0.42, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      // Glass shell rim + upper inner caustic arc
      ctx.strokeStyle = "rgba(207, 246, 255, 0.22)";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.stroke();

      ctx.strokeStyle = "#CFF6FF";
      ctx.lineWidth = 2.6;
      ctx.beginPath();
      ctx.arc(cx, cy, r - 3, Math.PI * 1.05, Math.PI * 1.62);
      ctx.stroke();
    }
  }

  class JarvisOrbEngine {
    constructor(canvas, statusEl, opts) {
      opts = opts || {};
      this.canvas = canvas;
      this.statusEl = statusEl;
      this.lowSpec = !!opts.lowSpec;
      this.forceFallback2D = !!opts.force2D;
      this.renderer = this._initRenderer();

      this.state = "idle";
      this.targetRms = 0;
      this.curRms = 0;
      this.stateEnteredAt = 0;
      this.lastFrameTs = 0;
      this.elapsed = 0;
      this.rafId = null;
      this.running = true;

      const init = STATE_PRESETS.idle;
      this.cur = {
        speed: init.speed,
        coreBright: init.coreBright,
        widthBoost: init.widthBoost,
        streamerAmp: init.streamerAmp,
        tintMix: init.tintMix,
        tintColor: init.tintColor.slice(),
        scanActive: init.scanActive,
        turbBoost: init.turbBoost
      };
    }

    _initRenderer() {
      if (!this.forceFallback2D) {
        try {
          return new WebGLOrbRenderer(this.canvas);
        } catch (_) {
          // Graceful automatic Canvas2D fallback (Section 8.7)
        }
      }
      return new Canvas2DOrbRenderer(this.canvas);
    }

    getRendererKind() {
      return this.renderer.kind;
    }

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

    setRms(rms) {
      this.targetRms = Math.max(0, Math.min(1, Number(rms || 0)));
    }

    setLowSpec(flag) {
      this.lowSpec = !!flag;
    }

    renderAt(timeSec, stateName, rms, opts) {
      opts = opts || {};
      const key = STATE_PRESETS[stateName] ? stateName : "idle";
      const preset = STATE_PRESETS[key];
      const vRms = Math.max(0, Math.min(1, Number(rms || 0)));
      const scanPhase = opts.scanPhase !== undefined ? opts.scanPhase : ((timeSec % 1.6) / 1.6);
      const errorFlash = opts.errorFlash !== undefined ? opts.errorFlash : (key === "error" ? 0.92 : 0.0);

      if (this.statusEl) {
        const txt = opts.hideLabel ? "" : (opts.label !== undefined ? opts.label : preset.label);
        this.statusEl.textContent = (txt || "").slice(0, 8);
        this.statusEl.classList.toggle("visible", !!txt);
      }

      this.renderer.render({
        time: timeSec,
        speed: preset.speed,
        coreBright: preset.coreBright + (key === "listening" || key === "speaking" ? vRms * 0.34 : (key === "confirm" ? 0.14 * Math.sin(timeSec * 5.2) : 0)),
        widthBoost: preset.widthBoost + (key === "listening" ? vRms * 0.25 : 0),
        streamerAmp: preset.streamerAmp + (key === "speaking" ? vRms * 0.48 : vRms * 0.18),
        tintMix: preset.tintMix,
        tintColor: preset.tintColor,
        scanPhase: scanPhase,
        scanActive: preset.scanActive,
        errorFlash: errorFlash,
        turbBoost: preset.turbBoost,
        lowSpec: opts.lowSpec !== undefined ? !!opts.lowSpec : this.lowSpec,
        maskCore: !!opts.maskCore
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

      // Smooth 300ms transition (no jumps, no reset!)
      const alpha = 1.0 - Math.exp(-dt / 0.12);
      const preset = STATE_PRESETS[this.state] || STATE_PRESETS.idle;
      this.curRms += (this.targetRms - this.curRms) * alpha;
      this.cur.speed += (preset.speed - this.cur.speed) * alpha;
      this.cur.coreBright += (preset.coreBright - this.cur.coreBright) * alpha;
      this.cur.widthBoost += (preset.widthBoost - this.cur.widthBoost) * alpha;
      this.cur.streamerAmp += (preset.streamerAmp - this.cur.streamerAmp) * alpha;
      this.cur.tintMix += (preset.tintMix - this.cur.tintMix) * alpha;
      this.cur.scanActive += (preset.scanActive - this.cur.scanActive) * alpha;
      this.cur.turbBoost += (preset.turbBoost - this.cur.turbBoost) * alpha;
      for (let i = 0; i < 3; i++) {
        this.cur.tintColor[i] += (preset.tintColor[i] - this.cur.tintColor[i]) * alpha;
      }

      // Error state: two rapid flashes inside 300ms
      let errFlash = 0.0;
      if (this.state === "error") {
        const ms = now - this.stateEnteredAt;
        if (ms < 300) {
          errFlash = Math.sin((ms / 300.0) * Math.PI * 2.0) > 0 ? 0.95 : 0.08;
        }
      }

      const rmsBoost = (this.state === "listening" || this.state === "speaking") ? this.curRms : 0.0;
      this.renderer.render({
        time: this.elapsed,
        speed: this.cur.speed,
        coreBright: this.cur.coreBright + rmsBoost * 0.36 + (this.state === "confirm" ? 0.12 * Math.sin(this.elapsed * 5.23) : 0),
        widthBoost: this.cur.widthBoost + (this.state === "listening" ? rmsBoost * 0.25 : 0),
        streamerAmp: this.cur.streamerAmp + (this.state === "speaking" ? rmsBoost * 0.48 : rmsBoost * 0.18),
        tintMix: this.cur.tintMix,
        tintColor: this.cur.tintColor,
        scanPhase: (this.elapsed % 1.6) / 1.6,
        scanActive: this.cur.scanActive,
        errorFlash: errFlash,
        turbBoost: this.cur.turbBoost,
        lowSpec: this.lowSpec,
        maskCore: false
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
