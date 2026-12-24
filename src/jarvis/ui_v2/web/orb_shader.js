/* Jarvis Orb v2 — True 3D Perspective Single-Context WebGL Glass/Silk/Stardust Renderer.
 * Matches user's reference photo & video keyframes, sculpted MORE plump & 1:1 3D spherical.
 * 100% offline, zero external dependencies, single WebGL context, Canvas2D fallback.
 *
 * Render passes (all inside 1 WebGL context):
 *  1) Back half of tilted 3D orbital nebula ring (z < 0, behind sphere)
 *  2) Sweeping 3D upper-right dotted-mesh silk energy tail (⑦a)
 *  3) 3D crystal glass interior base shading
 *  4) Back-hemisphere 3D folded organza silk ribbons (②+③, z < 0, dimmed 42%)
 *  5) 3D hero focal starburst core (④) + 320 smooth Gaussian gl.POINTS stardust (⑤)
 *  6) Front-hemisphere 3D folded organza silk ribbons (②+③, z >= 0, crisp + prismatic hems)
 *  7) Front half of tilted 3D orbital nebula ring (⑧+⑦b, z >= 0, wraps in front of lower sphere)
 *  8) Front 3D crystal glass dome shell (① thick caustic arc, rim, glints, scan ring, 2.5% grain)
 */
(function (global) {
  "use strict";

  const STATE_PRESETS = {
    idle: {
      speed: 0.28,
      coreBright: 0.78,
      widthBoost: 0.0,
      streamerAmp: 0.78,
      tintMix: 0.0,
      tintColor: [0.545, 0.361, 0.965],
      scanActive: 0.0,
      turbBoost: 0.0,
      label: ""
    },
    listening: {
      speed: 0.44,
      coreBright: 0.92,
      widthBoost: 0.14,
      streamerAmp: 1.18,
      tintMix: 0.0,
      tintColor: [0.373, 0.847, 0.941],
      scanActive: 0.0,
      turbBoost: 0.05,
      label: "我在听…"
    },
    thinking: {
      speed: 0.56,
      coreBright: 0.94,
      widthBoost: 0.08,
      streamerAmp: 1.05,
      tintMix: 0.0,
      tintColor: [0.545, 0.361, 0.965],
      scanActive: 1.0,
      turbBoost: 0.08,
      label: "正在处理…"
    },
    speaking: {
      speed: 0.50,
      coreBright: 0.98,
      widthBoost: 0.16,
      streamerAmp: 1.32,
      tintMix: 0.0,
      tintColor: [0.373, 0.847, 0.941],
      scanActive: 0.0,
      turbBoost: 0.06,
      label: "正在说…"
    },
    confirm: {
      speed: 0.30,
      coreBright: 0.92,
      widthBoost: 0.04,
      streamerAmp: 0.86,
      tintMix: 0.88,
      tintColor: [1.0, 0.690, 0.125], // #FFB020
      scanActive: 0.0,
      turbBoost: 0.0,
      label: "等你确认"
    },
    error: {
      speed: 0.42,
      coreBright: 0.90,
      widthBoost: 0.10,
      streamerAmp: 0.92,
      tintMix: 0.0,
      tintColor: [1.0, 0.361, 0.361], // #FF5C5C
      scanActive: 0.0,
      turbBoost: 0.50,
      label: "没做成"
    }
  };

  // True 1:1 3D sphere screen projection center & radius (leaves room for tail & bottom label!)
  const SPHERE_CX = 0.455;
  const SPHERE_CY = 0.535;
  const SPHERE_R = 0.340; // ~68% core circle, ~78% visually with luminous glass rim & aura

  // Matrix helpers (column-major 4x4 for WebGL)
  function mat4Perspective(fovRad, aspect, near, far) {
    const f = 1.0 / Math.tan(fovRad * 0.5);
    const nf = 1.0 / (near - far);
    return new Float32Array([
      f / aspect, 0, 0, 0,
      0, f, 0, 0,
      0, 0, (far + near) * nf, -1,
      0, 0, 2 * far * near * nf, 0
    ]);
  }

  function mat4Translation(x, y, z) {
    return new Float32Array([
      1, 0, 0, 0,
      0, 1, 0, 0,
      0, 0, 1, 0,
      x, y, z, 1
    ]);
  }

  // Matches screen center & radius EXACTLY: clip.y = (1 / tan(fov/2)) * p.y / CAM_Z = 2 * SPHERE_R * p.y
  const CAM_Z = 4.6;
  const FOV_RAD = 2.0 * Math.atan(1.0 / (2.0 * SPHERE_R * CAM_Z));
  // Shift sphere in clip space slightly left & up so upper-right tail & bottom text never clip
  const OFFSET_X = (SPHERE_CX - 0.5) * 2.0;
  const OFFSET_Y = (SPHERE_CY - 0.5) * 2.0;

  function buildOrbProjection() {
    const p = mat4Perspective(FOV_RAD, 1.0, 0.5, 20.0);
    // Offset NDC X, Y cleanly via column 2 (clip.xy += offset * clip.w -> column 2 is z, so add to -w? w = -z!)
    // Since camera looks down -Z, clip.w = -view.z -> column 2 gets -offset
    p[8] = -OFFSET_X;
    p[9] = -OFFSET_Y;
    return p;
  }

  const PROJ_MAT = buildOrbProjection();
  const VIEW_MAT = mat4Translation(0, 0, -CAM_Z);

  // Common GLSL tint helper
  const TINT_GLSL = `
    vec3 applyTint(vec3 c, float tintMix, vec3 tintColor, float errFlash) {
      float lum = dot(c, vec3(0.299, 0.587, 0.114));
      vec3 amb = mix(tintColor * (lum * 1.18 + 0.08), tintColor, 0.24);
      c = mix(c, amb, tintMix);
      c = mix(c, vec3(1.0, 0.26, 0.30) * (lum * 1.10 + 0.25), errFlash * 0.78);
      return c;
    }
  `;

  // Fullscreen quad shader for glass interior, focal starburst, and front glass dome shell
  const QUAD_VS = `
    attribute vec2 aPos;
    attribute vec2 aUv;
    varying vec2 vUv;
    void main() {
      vUv = aUv;
      gl_Position = vec4(aPos, 0.0, 1.0);
    }
  `;

  const GLASS_BASE_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uErrorFlash;
    uniform float uMaskCore;
    ${TINT_GLSL}

    void main() {
      vec2 q = (vUv - vec2(${SPHERE_CX.toFixed(4)}, ${SPHERE_CY.toFixed(4)})) / ${SPHERE_R.toFixed(4)};
      float r2 = dot(q, q);
      if (r2 > 1.03) discard;
      float r = sqrt(r2);
      float nz = sqrt(max(0.0, 1.0 - min(1.0, r2)));
      float mask = smoothstep(1.018, 0.986, r);

      // Plump cosmic-indigo translucent crystal body (darker core window, glowing Fresnel edge)
      vec3 col = mix(vec3(0.068, 0.095, 0.245), vec3(0.032, 0.036, 0.115), smoothstep(0.0, 0.72, r));
      float fresnel = pow(1.0 - nz, 2.2);
      col += mix(vec3(0.24, 0.40, 0.98), vec3(0.55, 0.34, 0.96), smoothstep(-0.6, 0.8, q.x - q.y * 0.5)) * fresnel * 0.34;
      // Soft upper-left translucent internal sheen for 3D roundness
      float sheen = exp(-pow(length(q - vec2(-0.32, 0.38)) / 0.55, 2.0)) * 0.16;
      col += vec3(0.373, 0.847, 0.941) * sheen;

      if (uMaskCore > 0.5) col = vec3(0.024, 0.030, 0.070);
      col = applyTint(col, uTintMix, uTintColor, uErrorFlash);
      float alpha = mask * mix(0.76, 0.92, fresnel);
      gl_FragColor = vec4(col * alpha, alpha);
    }
  `;

  const CORE_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform float uTime;
    uniform float uCoreBright;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uErrorFlash;
    ${TINT_GLSL}

    void main() {
      vec2 q = (vUv - vec2(${SPHERE_CX.toFixed(4)}, ${SPHERE_CY.toFixed(4)})) / ${SPHERE_R.toFixed(4)};
      float r = length(q);
      if (r > 0.99) discard;

      // Offset focal starburst slightly upper-left (-0.06, +0.05) — crisp jewel hero focal point
      vec2 fc = q - vec2(-0.04, 0.04);
      float fd = length(fc);
      float fa = atan(fc.y, fc.x);

      float coreDot = smoothstep(0.056, 0.012, fd);
      float innerRing = exp(-pow((fd - 0.115) / 0.018, 2.0)) * 0.68;
      float bloom1 = exp(-pow(fd / 0.115, 1.55));
      float bloom2 = exp(-pow(fd / 0.25, 1.72));
      float bloom3 = exp(-pow(fd / 0.50, 1.60));
      // Fine radiating starburst spikes matching reference photo!
      float rays1 = pow(abs(cos(fa * 14.0 + uTime * 0.12)), 14.0) * exp(-fd * 5.8) * 0.54;
      float rays2 = pow(abs(cos(fa * 6.0 - uTime * 0.08 + 0.5)), 18.0) * exp(-fd * 5.0) * 0.28;

      float breath = 0.94 + 0.06 * sin(uTime * 1.96);
      vec3 col = vec3(0.94, 0.99, 1.0) * coreDot * 1.65
               + vec3(0.725, 0.949, 1.0) * (bloom1 * 0.95 + innerRing + rays1 + rays2)
               + vec3(0.373, 0.847, 0.941) * bloom2 * 0.54
               + vec3(0.420, 0.340, 0.980) * bloom3 * 0.38;
      col *= uCoreBright * breath;
      col = applyTint(col, uTintMix, uTintColor, uErrorFlash);
      float edgeFade = smoothstep(0.99, 0.80, r);
      float alpha = clamp(max(coreDot, max(bloom1 * 0.85, bloom2 * 0.45 + bloom3 * 0.25)) * edgeFade, 0.0, 1.0);
      gl_FragColor = vec4(col * edgeFade, alpha);
    }
  `;

  const GLASS_FRONT_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform float uTime;
    uniform float uScanPhase;
    uniform float uScanActive;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uErrorFlash;
    uniform float uMaskCore;
    ${TINT_GLSL}

    float hash(vec2 p) {
      return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
    }

    void main() {
      vec2 q = (vUv - vec2(${SPHERE_CX.toFixed(4)}, ${SPHERE_CY.toFixed(4)})) / ${SPHERE_R.toFixed(4)};
      float r2 = dot(q, q);
      if (r2 > 1.04) discard;
      float r = sqrt(r2);
      float nz = sqrt(max(0.0, 1.0 - min(1.0, r2)));
      float mask = smoothstep(1.018, 0.986, r);

      // Thick 3D refractive glass dome crescent & bounce lighting
      float upperArc = exp(-pow((r - 0.935) / 0.048, 2.0))
                     * (0.36 + 0.64 * smoothstep(-0.25, 0.92, q.y * 0.78 - q.x * 0.56));
      float sharpUpper = exp(-pow((r - 0.968) / 0.013, 2.0))
                       * smoothstep(-0.08, 0.86, q.y * 0.75 - q.x * 0.62);
      float lowerArc = exp(-pow((r - 0.925) / 0.052, 2.0))
                     * smoothstep(0.05, 0.86, -q.y * 0.80 + q.x * 0.36) * 0.42;
      float rimHair = exp(-pow((r - 0.990) / 0.008, 2.0)) * 0.26;
      // Tight specular dome highlights (total white <= 3%)
      float glintUL = exp(-pow(length(q - vec2(-0.52, 0.55)) / 0.068, 2.0)) * 0.72;
      float glintLR = exp(-pow(length(q - vec2(0.56, -0.49)) / 0.056, 2.0)) * 0.32;
      float domeSheen = exp(-pow(length(q - vec2(-0.28, 0.46)) / 0.38, 2.0)) * 0.14;
      float fresnel = pow(1.0 - nz, 3.2);

      vec3 col = vec3(0.812, 0.965, 1.0) * (sharpUpper * 1.05 + glintUL + glintLR * 0.55 + domeSheen)
               + vec3(0.373, 0.847, 0.941) * upperArc * 0.62
               + vec3(0.545, 0.361, 0.965) * (lowerArc + fresnel * 0.30)
               + vec3(0.812, 0.965, 1.0) * rimHair;

      // Thinking-state 1.6s expanding radial scan ring
      if (uMaskCore < 0.5 && uScanActive > 0.01) {
        float ring = exp(-pow((r - uScanPhase) / 0.038, 2.0)) * (1.0 - uScanPhase * 0.50);
        col += vec3(0.45, 0.90, 1.0) * ring * 0.82 * uScanActive;
      }

      col = applyTint(col, uTintMix, uTintColor, uErrorFlash);
      // 2.5% subtle grain avoids banding
      float grain = (hash(vUv * 320.0 + fract(uTime * 5.3)) - 0.5) * 0.025;
      col = max(vec3(0.0), col + grain);
      float alpha = clamp(length(col) * 0.95, 0.0, 1.0) * mask;
      gl_FragColor = vec4(col * mask, alpha);
    }
  `;

  // True 3D folded organza silk ribbon vertex + fragment shaders
  const RIBBON_VS = `
    attribute vec3 aUvKind; // (u along ribbon [0..1], v across width [0..1], ribbonId)
    uniform mat4 uProj;
    uniform mat4 uView;
    uniform float uTime;
    uniform float uSpeed;
    uniform float uWidthBoost;
    uniform float uTurbBoost;
    uniform float uPhaseOffset;
    uniform float uRadius;
    uniform float uTiltX;
    uniform float uTiltY;
    uniform float uTiltZ;
    uniform float uBaseWidth;
    uniform float uFoldFreq;
    uniform float uFoldAmp;
    uniform float uLatBias;

    varying vec2 vUv;
    varying vec3 vPos;
    varying vec3 vNorm;
    varying float vFold;

    vec3 rotXYZ(vec3 p, float ax, float ay, float az) {
      float cx = cos(ax), sx = sin(ax);
      p = vec3(p.x, p.y * cx - p.z * sx, p.y * sx + p.z * cx);
      float cy = cos(ay), sy = sin(ay);
      p = vec3(p.x * cy + p.z * sy, p.y, -p.x * sy + p.z * cy);
      float cz = cos(az), sz = sin(az);
      p = vec3(p.x * cz - p.y * sz, p.x * sz + p.y * cz, p.z);
      return p;
    }

    vec3 evalRibbon(float u, float v) {
      float t = uTime * uSpeed + uPhaseOffset;
      // Dual-frequency organic phase modulation (14-18s loop, zero uniform spin)
      float ph = sin(t * 0.42) * 1.1 + sin(t * 0.23 + uPhaseOffset) * 0.7;
      // Full-arc spherical ribbon curving gracefully around the 3D interior
      float lon = mix(-2.25, 2.25, u) + 0.18 * sin(u * 6.28318 + ph);
      float latWave = uFoldAmp * (sin(lon * uFoldFreq + ph * 1.2) + 0.45 * sin(lon * (uFoldFreq * 1.7) - ph * 0.9));
      latWave += uTurbBoost * 0.18 * sin(lon * 8.0 + t * 5.0);
      float lat = uLatBias + latWave;

      // Cross-width ribbon spread with organic pinch & billow like real silk organza!
      float widthEnv = sin(u * 3.14159);
      float widthVar = 0.52 + 0.48 * sin(u * 4.5 + ph * 0.85 + uPhaseOffset);
      float w = uBaseWidth * (1.0 + uWidthBoost) * (0.28 + 0.72 * widthEnv) * widthVar;
      float latV = lat + (v - 0.5) * w;

      // Soft 3D radial billowing so ribbons visibly weave in front of AND behind core!
      float rad = uRadius * (0.82 + 0.16 * sin(lon * 1.8 - ph * 0.9) + 0.08 * cos((v - 0.5) * 4.2 + lon * 2.0));
      rad = min(rad, 0.955);

      float cl = cos(latV);
      vec3 p = vec3(
        rad * cl * sin(lon),
        rad * sin(latV),
        rad * cl * cos(lon)
      );
      return rotXYZ(p, uTiltX, uTiltY, uTiltZ);
    }

    void main() {
      float u = aUvKind.x;
      float v = aUvKind.y;
      vec3 p  = evalRibbon(u, v);
      vec3 pu = evalRibbon(u + 0.012, v);
      vec3 pv = evalRibbon(u, v + 0.025);
      vNorm = normalize(cross(pu - p, pv - p) + vec3(0.0, 0.0, 1e-5));
      vPos = p;
      vUv = vec2(u, v);
      vFold = abs(v - 0.5) * 2.0;
      gl_Position = uProj * uView * vec4(p, 1.0);
    }
  `;

  const RIBBON_FS = `
    precision highp float;
    varying vec2 vUv;
    varying vec3 vPos;
    varying vec3 vNorm;
    varying float vFold;

    uniform float uPassMode; // 0 = back hemisphere (z < 0), 1 = front hemisphere (z >= 0)
    uniform float uBrightness;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uErrorFlash;
    uniform float uIsSecondary;
    uniform float uColorBias;
    uniform float uTime;
    ${TINT_GLSL}

    vec3 ribbonPalette(float t) {
      vec3 cyan   = vec3(0.373, 0.847, 0.941); // #5FD8F0
      vec3 blue   = vec3(0.247, 0.420, 1.000); // #3F6BFF
      vec3 purple = vec3(0.545, 0.361, 0.965); // #8B5CF6
      vec3 pink   = vec3(0.753, 0.518, 0.988); // #C084FC
      vec3 c1 = mix(cyan, blue, smoothstep(0.0, 0.30, t));
      vec3 c2 = mix(c1, purple, smoothstep(0.24, 0.68, t));
      return mix(c2, pink, smoothstep(0.64, 1.0, t));
    }

    void main() {
      // Real 3D front/back depth split so core sits genuinely INSIDE the silk sphere!
      if (uPassMode < 0.5 && vPos.z >= 0.0) discard;
      if (uPassMode >= 0.5 && vPos.z < 0.0) discard;

      float u = vUv.x;
      float v = vUv.y;
      vec3 V = normalize(vec3(0.0, 0.0, 1.0) - vPos * 0.2);
      float ndv = abs(dot(normalize(vNorm), V));
      float fresnelFold = pow(1.0 - ndv, 2.1); // luminous grazing folds like real organza!

      // Translucent silk cloth body + RAZOR-CRISP luminous double hems + prismatic edge split!
      float endFade = smoothstep(0.0, 0.14, u) * smoothstep(1.0, 0.86, u);
      float edgeDist = min(v, 1.0 - v);
      float hemBright = exp(-pow(edgeDist / 0.072, 1.55));
      float hemPrismCyan = exp(-pow((edgeDist - 0.018) / 0.032, 2.0));
      float hemPrismPink = exp(-pow((edgeDist - 0.048) / 0.038, 2.0));

      // Element ⑥: Delicate woven parallel silk fiber threads running along each veil!
      float fibers = pow(abs(sin(v * 38.0 + sin(u * 9.0 + uTime * 0.4) * 1.3)), 4.5);
      float clothSheer = 0.28 + 0.34 * fresnelFold + 0.20 * fibers;

      // Color gradient locked 240°-285°: cyan upper-left -> blue -> purple -> pink-violet lower folds
      float cT = clamp(0.16 + 0.68 * fract(u * 0.85 + uColorBias) - 0.20 * vPos.y, 0.0, 1.0);
      vec3 baseCol = ribbonPalette(cT);
      vec3 hemCol = mix(vec3(0.84, 0.96, 1.0), vec3(0.84, 0.58, 1.0), smoothstep(-0.5, 0.6, -vPos.y));
      vec3 col = baseCol * (clothSheer * 1.28 + 0.26)
               + hemCol * hemBright * 1.05
               + vec3(0.373, 0.847, 0.941) * hemPrismCyan * 0.48
               + vec3(0.753, 0.518, 0.988) * hemPrismPink * 0.44
               + vec3(0.72, 0.78, 1.0) * fresnelFold * 0.42;

      // Back hemisphere dimmed 42% (Section 5.4: rear 40% dimmer for unmistakable 3D depth)
      float depthGain = uPassMode < 0.5 ? 0.56 : (0.88 + 0.30 * clamp(vPos.z, 0.0, 1.0));
      float secScale = uIsSecondary > 0.5 ? 0.45 : 1.0;
      col *= uBrightness * depthGain * secScale;
      col = applyTint(col, uTintMix, uTintColor, uErrorFlash);

      float alpha = clamp((clothSheer * 0.80 + hemBright * 0.86 + fresnelFold * 0.36) * endFade * depthGain * secScale, 0.0, 0.94);
      gl_FragColor = vec4(col * alpha, alpha);
    }
  `;

  // 3D Tilted Orbital Nebula Ring (split back/front passes around the plump sphere!)
  const RING_VS = `
    attribute vec2 aUv; // (angle [0..1], radius [0..1])
    uniform mat4 uProj;
    uniform mat4 uView;
    uniform float uTime;
    varying vec2 vUv;
    varying vec3 vPos;

    vec3 rotXYZ(vec3 p, float ax, float ay, float az) {
      float cx = cos(ax), sx = sin(ax);
      p = vec3(p.x, p.y * cx - p.z * sx, p.y * sx + p.z * cx);
      float cz = cos(az), sz = sin(az);
      p = vec3(p.x * cz - p.y * sz, p.x * sz + p.y * cz, p.z);
      return p;
    }

    void main() {
      float ang = aUv.x * 6.2831853;
      float rad = mix(1.06, 1.62, aUv.y);
      float ripple = 0.04 * sin(ang * 3.0 - uTime * 0.42) + 0.02 * cos(ang * 5.0 + uTime * 0.28);
      vec3 p = vec3(cos(ang) * rad, ripple, sin(ang) * rad);
      // Graceful tilt (~22° pitch, ~12° roll) so it wraps around sphere in crisp 3D perspective
      p = rotXYZ(p, 0.38, 0.0, 0.16);
      vPos = p;
      vUv = aUv;
      gl_Position = uProj * uView * vec4(p, 1.0);
    }
  `;

  const RING_FS = `
    precision highp float;
    varying vec2 vUv;
    varying vec3 vPos;
    uniform float uPassMode; // 0 = back (z < 0), 1 = front (z >= 0)
    uniform float uTime;
    uniform float uStreamAmp;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uErrorFlash;
    ${TINT_GLSL}

    float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123); }

    void main() {
      if (uPassMode < 0.5 && vPos.z >= 0.0) discard;
      if (uPassMode >= 0.5 && vPos.z < 0.0) discard;

      float u = vUv.x;
      float v = vUv.y;
      float radFade = sin(v * 3.14159);
      float band1 = exp(-pow((v - 0.32 + 0.06 * sin(u * 12.566 - uTime * 0.5)) / 0.10, 2.0));
      float band2 = exp(-pow((v - 0.68 - 0.05 * cos(u * 18.85 + uTime * 0.35)) / 0.12, 2.0)) * 0.65;
      float shimmer = 0.72 + 0.28 * sin(u * 31.4 - uTime * 0.8 + v * 12.0);
      // Screen-border safety fade so ring NEVER clips as a straight edge on left/right!
      float edgeGuard = smoothstep(1.56, 1.24, abs(vPos.x));

      vec3 col = mix(vec3(0.373, 0.847, 0.941), vec3(0.545, 0.361, 0.965), smoothstep(0.18, 0.82, v));
      col = mix(col, vec3(0.753, 0.518, 0.988), band2 * 0.45);
      float alpha = (band1 * 0.48 + band2 * 0.34) * radFade * shimmer * edgeGuard * (0.72 + 0.28 * uStreamAmp);
      alpha *= (uPassMode < 0.5 ? 0.58 : 0.92);
      col = applyTint(col, uTintMix, uTintColor, uErrorFlash);
      gl_FragColor = vec4(col * alpha, alpha);
    }
  `;

  // Sweeping 3D Upper-Right Dotted-Mesh Energy Tail (signature element from reference photo!)
  const TAIL_VS = `
    attribute vec2 aUv; // (u along tail [0..1], v across fan [0..1])
    uniform mat4 uProj;
    uniform mat4 uView;
    uniform float uTime;
    uniform float uStreamAmp;
    uniform float uTurbBoost;
    varying vec2 vUv;

    void main() {
      float u = aUv.x;
      float v = aUv.y - 0.5;
      float t = uTime * 0.6;
      // Start smoothly at sphere upper-right rim (x=0.72, y=0.22) and fan out rightward!
      float x = mix(0.74, 1.72, u);
      float wave = 0.16 * sin(u * 4.8 - t * 1.4) + 0.06 * sin(u * 9.0 + t * 0.8);
      wave += uTurbBoost * 0.08 * sin(u * 14.0 - t * 5.0);
      float yCenter = mix(0.24, 0.48, u) + wave * (0.4 + 0.6 * u);
      float fanH = mix(0.26, 0.62, pow(u, 0.55)) * (1.0 - 0.58 * pow(u, 1.65)) * (0.88 + 0.18 * uStreamAmp);
      float y = yCenter + v * fanH * 2.0;
      float z = -0.18 + 0.28 * sin(u * 3.14159) + v * 0.20;
      vUv = aUv;
      gl_Position = uProj * uView * vec4(x, y, z, 1.0);
    }
  `;

  const TAIL_FS = `
    precision highp float;
    varying vec2 vUv;
    uniform float uTime;
    uniform float uStreamAmp;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uErrorFlash;
    ${TINT_GLSL}

    float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123); }

    void main() {
      float u = vUv.x;
      float v = vUv.y;
      float t = uTime * 0.6;

      // Soft dreamy woven stardust net fanning like the reference photo (purple -> blue -> cyan)
      float warp = 0.14 * sin(u * 6.5 - t * 1.2 + v * 4.5) + 0.05 * sin(u * 13.0 + v * 8.0);
      float threadPhase = (v + warp) * 12.0;
      float threads = pow(abs(sin(threadPhase * 3.14159)), 5.0);
      float bead = smoothstep(0.32, 0.88, sin((u * 38.0 - t * 2.2) + floor(threadPhase) * 2.7) * sin(v * 29.0 + u * 17.0));
      float mist = exp(-pow((v - 0.52) / 0.32, 2.0)) * 0.34;
      float crest = exp(-pow((v - 0.82) / 0.13, 2.0)) * 0.88;
      float lowerVeil = exp(-pow((v - 0.26) / 0.24, 2.0)) * 0.46;

      float rootFade = smoothstep(0.0, 0.12, u);
      float tipFade = smoothstep(1.0, 0.14, u);
      float vFade = smoothstep(0.0, 0.16, v) * smoothstep(1.0, 0.86, v);

      float energy = (mist + threads * (0.38 + 0.90 * bead) + crest + lowerVeil) * rootFade * tipFade * vFade * (0.80 + 0.28 * uStreamAmp);
      vec3 col = mix(vec3(0.545, 0.361, 0.965), vec3(0.420, 0.380, 0.980), smoothstep(0.05, 0.65, u));
      col = mix(col, vec3(0.753, 0.518, 0.988), threads * (0.65 - 0.45 * v) + mist * 0.45);
      col = mix(col, vec3(0.373, 0.847, 0.941), crest * 0.38 + bead * 0.26);
      col = applyTint(col, uTintMix, uTintColor, uErrorFlash);

      float alpha = clamp(energy * 0.92, 0.0, 0.92);
      gl_FragColor = vec4(col * alpha, alpha);
    }
  `;

  // Smooth circular Gaussian stardust point sprites (ZERO square dots even at 400% zoom!)
  const DUST_VS = `
    attribute vec4 aSeed; // (r, theta, phi, speedAndOrbit)
    uniform mat4 uProj;
    uniform mat4 uView;
    uniform float uTime;
    varying float vLum;
    varying float vHue;

    void main() {
      float rad = aSeed.x;
      float th = aSeed.y;
      float ph = aSeed.z;
      float sp = aSeed.w;
      float isOrbit = step(0.72, fract(sp * 7.3));
      float dTh = uTime * (isOrbit > 0.5 ? 0.22 : 0.04) * (0.5 + fract(sp * 3.1));
      float thNow = th + dTh;
      vec3 p = vec3(
        rad * cos(ph) * sin(thNow),
        rad * sin(ph) + 0.03 * sin(uTime * 0.6 + sp * 19.0),
        rad * cos(ph) * cos(thNow)
      );
      vLum = 0.45 + 0.95 * fract(sp * 13.7);
      vHue = fract(sp * 5.9);
      gl_PointSize = (2.1 + 2.4 * fract(sp * 11.3)) * (0.85 + 0.30 * clamp(p.z, 0.0, 1.0));
      gl_Position = uProj * uView * vec4(p, 1.0);
    }
  `;

  const DUST_FS = `
    precision highp float;
    varying float vLum;
    varying float vHue;
    uniform float uTintMix;
    uniform vec3  uTintColor;
    uniform float uErrorFlash;
    ${TINT_GLSL}

    void main() {
      vec2 c = gl_PointCoord - 0.5;
      float d = length(c) * 2.0;
      if (d > 1.0) discard;
      float glow = exp(-d * d * 4.2);
      vec3 col = mix(vec3(0.725, 0.949, 1.0), vec3(0.753, 0.518, 0.988), vHue);
      col = applyTint(col, uTintMix, uTintColor, uErrorFlash);
      float a = glow * clamp(vLum * 0.72, 0.0, 0.95);
      gl_FragColor = vec4(col * a, a);
    }
  `;

  function compileShader(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      throw new Error("Shader compile error: " + gl.getShaderInfoLog(sh));
    }
    return sh;
  }

  function createProgram(gl, vsSrc, fsSrc) {
    const p = gl.createProgram();
    gl.attachShader(p, compileShader(gl, gl.VERTEX_SHADER, vsSrc));
    gl.attachShader(p, compileShader(gl, gl.FRAGMENT_SHADER, fsSrc));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      throw new Error("Program link error: " + gl.getProgramInfoLog(p));
    }
    return p;
  }

  function createGridMesh(gl, segU, segV, mode3d) {
    const verts = [];
    const idx = [];
    for (let j = 0; j <= segV; j++) {
      const v = j / segV;
      for (let i = 0; i <= segU; i++) {
        const u = i / segU;
        if (mode3d) verts.push(u, v, 0.0);
        else verts.push(u, v);
      }
    }
    const stride = segU + 1;
    for (let j = 0; j < segV; j++) {
      for (let i = 0; i < segU; i++) {
        const a = j * stride + i;
        const b = a + 1;
        const c = a + stride;
        const d = c + 1;
        idx.push(a, b, c, b, d, c);
      }
    }
    const vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.STATIC_DRAW);
    const ibo = gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibo);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(idx), gl.STATIC_DRAW);
    return { vbo, ibo, count: idx.length };
  }

  function createFullQuad(gl) {
    const data = new Float32Array([
      -1, -1, 0, 0,  1, -1, 1, 0,  -1, 1, 0, 1,
      -1,  1, 0, 1,  1, -1, 1, 0,   1, 1, 1, 1
    ]);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    return buf;
  }

  function seededRand(seed) {
    let s = seed >>> 0;
    return function () {
      s = (s * 1664525 + 1013904223) >>> 0;
      return s / 4294967296;
    };
  }

  // 7 sculpted 3D silk ribbons inside sphere (4 broad primary veils + 3 finer secondary strands)
  const RIBBON_DEFS = [
    // Primary veils (lush billowing folded diagonal & arched organza!)
    { phase: 0.4, radius: 0.91, tx:  0.34, ty: -0.25, tz: -0.58, width: 0.84, freq: 1.65, amp: 0.36, bias:  0.14, bright: 1.12, sec: 0, cb: 0.06 },
    { phase: 2.1, radius: 0.89, tx: -0.42, ty:  0.22, tz:  0.48, width: 0.78, freq: 1.85, amp: 0.38, bias: -0.24, bright: 1.05, sec: 0, cb: 0.44 },
    { phase: 3.7, radius: 0.84, tx:  0.86, ty: -0.30, tz:  0.28, width: 0.68, freq: 2.10, amp: 0.30, bias:  0.02, bright: 0.95, sec: 0, cb: 0.25 },
    { phase: 5.0, radius: 0.80, tx: -0.78, ty: -0.44, tz: -0.32, width: 0.64, freq: 2.25, amp: 0.32, bias:  0.18, bright: 0.90, sec: 0, cb: 0.68 },
    // Secondary fine strands (faster 1.6x, softer ~45%)
    { phase: 1.1, radius: 0.86, tx:  0.52, ty:  0.65, tz: -0.22, width: 0.36, freq: 2.8,  amp: 0.26, bias: -0.10, bright: 0.92, sec: 1, cb: 0.16 },
    { phase: 2.9, radius: 0.76, tx: -0.22, ty: -0.55, tz:  0.62, width: 0.32, freq: 3.1,  amp: 0.28, bias:  0.28, bright: 0.86, sec: 1, cb: 0.55 },
    { phase: 4.5, radius: 0.92, tx:  1.05, ty:  0.18, tz: -0.48, width: 0.30, freq: 2.6,  amp: 0.24, bias: -0.20, bright: 0.90, sec: 1, cb: 0.35 }
  ];

  class WebGLOrbRenderer {
    constructor(canvas) {
      this.canvas = canvas;
      const gl = canvas.getContext("webgl", {
        alpha: true,
        premultipliedAlpha: true,
        antialias: true,
        preserveDrawingBuffer: true
      });
      if (!gl) throw new Error("WebGL unavailable");
      this.gl = gl;
      this.kind = "webgl";

      this.progBase = createProgram(gl, QUAD_VS, GLASS_BASE_FS);
      this.progCore = createProgram(gl, QUAD_VS, CORE_FS);
      this.progFront = createProgram(gl, QUAD_VS, GLASS_FRONT_FS);
      this.progRibbon = createProgram(gl, RIBBON_VS, RIBBON_FS);
      this.progRing = createProgram(gl, RING_VS, RING_FS);
      this.progTail = createProgram(gl, TAIL_VS, TAIL_FS);
      this.progDust = createProgram(gl, DUST_VS, DUST_FS);

      this.quad = createFullQuad(gl);
      this.ribbonMesh = createGridMesh(gl, 72, 14, true);
      this.ringMesh = createGridMesh(gl, 96, 12, false);
      this.tailMesh = createGridMesh(gl, 64, 18, false);

      // 320 internal 3D stardust points (denser in lower-right half)
      const rand = seededRand(20261224);
      const dustData = new Float32Array(320 * 4);
      for (let i = 0; i < 320; i++) {
        const rad = 0.20 + 0.72 * Math.pow(rand(), 0.62);
        const th = rand() * Math.PI * 2.0;
        const ph = (rand() - 0.54) * Math.PI * 0.86;
        dustData[i * 4 + 0] = rad;
        dustData[i * 4 + 1] = th;
        dustData[i * 4 + 2] = ph;
        dustData[i * 4 + 3] = rand();
      }
      this.dustCount = 320;
      this.dustVbo = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.dustVbo);
      gl.bufferData(gl.ARRAY_BUFFER, dustData, gl.STATIC_DRAW);

      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.clearColor(0, 0, 0, 0);
    }

    _bindQuad(prog) {
      const gl = this.gl;
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      const aPos = gl.getAttribLocation(prog, "aPos");
      const aUv = gl.getAttribLocation(prog, "aUv");
      gl.enableVertexAttribArray(aPos);
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 16, 0);
      gl.enableVertexAttribArray(aUv);
      gl.vertexAttribPointer(aUv, 2, gl.FLOAT, false, 16, 8);
    }

    _drawRing(passMode, p) {
      const gl = this.gl;
      const pr = this.progRing;
      gl.useProgram(pr);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.ringMesh.vbo);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.ringMesh.ibo);
      const aUv = gl.getAttribLocation(pr, "aUv");
      gl.enableVertexAttribArray(aUv);
      gl.vertexAttribPointer(aUv, 2, gl.FLOAT, false, 8, 0);
      gl.uniformMatrix4fv(gl.getUniformLocation(pr, "uProj"), false, PROJ_MAT);
      gl.uniformMatrix4fv(gl.getUniformLocation(pr, "uView"), false, VIEW_MAT);
      gl.uniform1f(gl.getUniformLocation(pr, "uPassMode"), passMode);
      gl.uniform1f(gl.getUniformLocation(pr, "uTime"), p.time);
      gl.uniform1f(gl.getUniformLocation(pr, "uStreamAmp"), p.streamerAmp);
      gl.uniform1f(gl.getUniformLocation(pr, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(pr, "uTintColor"), p.tintColor);
      gl.uniform1f(gl.getUniformLocation(pr, "uErrorFlash"), p.errorFlash);
      gl.drawElements(gl.TRIANGLES, this.ringMesh.count, gl.UNSIGNED_SHORT, 0);
    }

    _drawRibbons(passMode, p) {
      const gl = this.gl;
      const pr = this.progRibbon;
      gl.useProgram(pr);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.ribbonMesh.vbo);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.ribbonMesh.ibo);
      const aAttr = gl.getAttribLocation(pr, "aUvKind");
      gl.enableVertexAttribArray(aAttr);
      gl.vertexAttribPointer(aAttr, 3, gl.FLOAT, false, 12, 0);
      gl.uniformMatrix4fv(gl.getUniformLocation(pr, "uProj"), false, PROJ_MAT);
      gl.uniformMatrix4fv(gl.getUniformLocation(pr, "uView"), false, VIEW_MAT);
      gl.uniform1f(gl.getUniformLocation(pr, "uPassMode"), passMode);
      gl.uniform1f(gl.getUniformLocation(pr, "uTime"), p.time);
      gl.uniform1f(gl.getUniformLocation(pr, "uWidthBoost"), p.widthBoost);
      gl.uniform1f(gl.getUniformLocation(pr, "uTurbBoost"), p.turbBoost);
      gl.uniform1f(gl.getUniformLocation(pr, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(pr, "uTintColor"), p.tintColor);
      gl.uniform1f(gl.getUniformLocation(pr, "uErrorFlash"), p.errorFlash);

      const defs = p.lowSpec ? RIBBON_DEFS.slice(0, 3) : RIBBON_DEFS;
      for (const d of defs) {
        const sp = d.sec ? p.speed * 1.6 : p.speed;
        gl.uniform1f(gl.getUniformLocation(pr, "uSpeed"), sp);
        gl.uniform1f(gl.getUniformLocation(pr, "uPhaseOffset"), d.phase);
        gl.uniform1f(gl.getUniformLocation(pr, "uRadius"), d.radius);
        gl.uniform1f(gl.getUniformLocation(pr, "uTiltX"), d.tx);
        gl.uniform1f(gl.getUniformLocation(pr, "uTiltY"), d.ty);
        gl.uniform1f(gl.getUniformLocation(pr, "uTiltZ"), d.tz);
        gl.uniform1f(gl.getUniformLocation(pr, "uBaseWidth"), d.width);
        gl.uniform1f(gl.getUniformLocation(pr, "uFoldFreq"), d.freq);
        gl.uniform1f(gl.getUniformLocation(pr, "uFoldAmp"), d.amp);
        gl.uniform1f(gl.getUniformLocation(pr, "uLatBias"), d.bias);
        gl.uniform1f(gl.getUniformLocation(pr, "uBrightness"), d.bright);
        gl.uniform1f(gl.getUniformLocation(pr, "uIsSecondary"), d.sec);
        gl.uniform1f(gl.getUniformLocation(pr, "uColorBias"), d.cb);
        gl.drawElements(gl.TRIANGLES, this.ribbonMesh.count, gl.UNSIGNED_SHORT, 0);
      }
    }

    _drawTail(p) {
      const gl = this.gl;
      const pr = this.progTail;
      gl.useProgram(pr);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.tailMesh.vbo);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.tailMesh.ibo);
      const aUv = gl.getAttribLocation(pr, "aUv");
      gl.enableVertexAttribArray(aUv);
      gl.vertexAttribPointer(aUv, 2, gl.FLOAT, false, 8, 0);
      gl.uniformMatrix4fv(gl.getUniformLocation(pr, "uProj"), false, PROJ_MAT);
      gl.uniformMatrix4fv(gl.getUniformLocation(pr, "uView"), false, VIEW_MAT);
      gl.uniform1f(gl.getUniformLocation(pr, "uTime"), p.time);
      gl.uniform1f(gl.getUniformLocation(pr, "uStreamAmp"), p.streamerAmp);
      gl.uniform1f(gl.getUniformLocation(pr, "uTurbBoost"), p.turbBoost);
      gl.uniform1f(gl.getUniformLocation(pr, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(pr, "uTintColor"), p.tintColor);
      gl.uniform1f(gl.getUniformLocation(pr, "uErrorFlash"), p.errorFlash);
      gl.drawElements(gl.TRIANGLES, this.tailMesh.count, gl.UNSIGNED_SHORT, 0);
    }

    _drawDust(p) {
      const gl = this.gl;
      const pr = this.progDust;
      gl.useProgram(pr);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.dustVbo);
      const aSeed = gl.getAttribLocation(pr, "aSeed");
      gl.enableVertexAttribArray(aSeed);
      gl.vertexAttribPointer(aSeed, 4, gl.FLOAT, false, 16, 0);
      gl.uniformMatrix4fv(gl.getUniformLocation(pr, "uProj"), false, PROJ_MAT);
      gl.uniformMatrix4fv(gl.getUniformLocation(pr, "uView"), false, VIEW_MAT);
      gl.uniform1f(gl.getUniformLocation(pr, "uTime"), p.time);
      gl.uniform1f(gl.getUniformLocation(pr, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(pr, "uTintColor"), p.tintColor);
      gl.uniform1f(gl.getUniformLocation(pr, "uErrorFlash"), p.errorFlash);
      gl.drawArrays(gl.POINTS, 0, this.dustCount);
    }

    render(p) {
      const gl = this.gl;
      gl.viewport(0, 0, this.canvas.width, this.canvas.height);
      gl.clear(gl.COLOR_BUFFER_BIT);
      const maskCore = p.maskCore ? 1.0 : 0.0;

      // 1) Back half of 3D tilted orbital nebula ring
      if (!p.lowSpec && !p.maskCore) this._drawRing(0.0, p);

      // 2) Upper-right sweeping 3D dotted-mesh tail
      if (!p.lowSpec && !p.maskCore) this._drawTail(p);

      // 3) Translucent 3D crystal interior base
      this._bindQuad(this.progBase);
      gl.uniform1f(gl.getUniformLocation(this.progBase, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(this.progBase, "uTintColor"), p.tintColor);
      gl.uniform1f(gl.getUniformLocation(this.progBase, "uErrorFlash"), p.errorFlash);
      gl.uniform1f(gl.getUniformLocation(this.progBase, "uMaskCore"), maskCore);
      gl.drawArrays(gl.TRIANGLES, 0, 6);

      if (!p.maskCore) {
        // 4) Back-hemisphere 3D folded silk ribbons (dimmed 48% behind focal core)
        this._drawRibbons(0.0, p);

        // 5) 3D hero focal starburst core + smooth circular Gaussian stardust
        this._bindQuad(this.progCore);
        gl.uniform1f(gl.getUniformLocation(this.progCore, "uTime"), p.time);
        gl.uniform1f(gl.getUniformLocation(this.progCore, "uCoreBright"), p.coreBright);
        gl.uniform1f(gl.getUniformLocation(this.progCore, "uTintMix"), p.tintMix);
        gl.uniform3fv(gl.getUniformLocation(this.progCore, "uTintColor"), p.tintColor);
        gl.uniform1f(gl.getUniformLocation(this.progCore, "uErrorFlash"), p.errorFlash);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
        if (!p.lowSpec) this._drawDust(p);

        // 6) Front-hemisphere 3D folded silk ribbons (crisp + prismatic hems!)
        this._drawRibbons(1.0, p);
      }

      // 7) Front half of 3D tilted orbital nebula ring wrapping over lower sphere
      if (!p.lowSpec && !p.maskCore) this._drawRing(1.0, p);

      // 8) Front 3D crystal glass dome shell (thick caustic arc, rim, glints, scan, grain)
      this._bindQuad(this.progFront);
      gl.uniform1f(gl.getUniformLocation(this.progFront, "uTime"), p.time);
      gl.uniform1f(gl.getUniformLocation(this.progFront, "uScanPhase"), p.scanPhase);
      gl.uniform1f(gl.getUniformLocation(this.progFront, "uScanActive"), p.scanActive);
      gl.uniform1f(gl.getUniformLocation(this.progFront, "uTintMix"), p.tintMix);
      gl.uniform3fv(gl.getUniformLocation(this.progFront, "uTintColor"), p.tintColor);
      gl.uniform1f(gl.getUniformLocation(this.progFront, "uErrorFlash"), p.errorFlash);
      gl.uniform1f(gl.getUniformLocation(this.progFront, "uMaskCore"), maskCore);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
    }
  }

  // Graceful Canvas2D fallback when WebGL is unavailable (keeps glass shell + 3 ribbons + core)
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
      const cx = w * SPHERE_CX, cy = h * (1.0 - SPHERE_CY), r = w * SPHERE_R;
      const t = p.time;

      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.clip();

      const bg = ctx.createRadialGradient(cx, cy, r * 0.1, cx, cy, r);
      bg.addColorStop(0, "#111A3A");
      bg.addColorStop(1, "#070914");
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, w, h);

      const baseCol = p.tintMix > 0.3 ? "#FFB020" : (p.errorFlash > 0.2 ? "#FF5C5C" : "#8B5CF6");
      const edgeCol = p.tintMix > 0.3 ? "#FFE0A3" : (p.errorFlash > 0.2 ? "#FFA3A3" : "#5FD8F0");
      for (let i = 0; i < 3; i++) {
        ctx.beginPath();
        for (let s = -1.2; s <= 1.2; s += 0.08) {
          const ang = -0.58 + i * 0.38;
          const lx = s * r;
          const ly = (Math.sin(s * 2.5 + t * (0.45 + i * 0.12) + i * 2.0) * 0.34) * r;
          const px = cx + lx * Math.cos(ang) - ly * Math.sin(ang);
          const py = cy + lx * Math.sin(ang) + ly * Math.cos(ang);
          if (s <= -1.19) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        }
        ctx.strokeStyle = baseCol + "55";
        ctx.lineWidth = r * (0.16 - i * 0.02);
        ctx.lineCap = "round";
        ctx.stroke();
        ctx.strokeStyle = edgeCol + "CC";
        ctx.lineWidth = 2.0;
        ctx.stroke();
      }

      const fx = cx - r * 0.04, fy = cy - r * 0.04;
      const cg = ctx.createRadialGradient(fx, fy, 1, fx, fy, r * 0.42);
      cg.addColorStop(0, "#EAFBFF");
      cg.addColorStop(0.24, "#B9F2FFAA");
      cg.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = cg;
      ctx.beginPath();
      ctx.arc(fx, fy, r * 0.42, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      ctx.strokeStyle = "rgba(207, 246, 255, 0.24)";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.stroke();

      ctx.strokeStyle = "#CFF6FF";
      ctx.lineWidth = 2.8;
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
        try { return new WebGLOrbRenderer(this.canvas); } catch (_) {}
      }
      return new Canvas2DOrbRenderer(this.canvas);
    }

    getRendererKind() { return this.renderer.kind; }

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

    setRms(rms) { this.targetRms = Math.max(0, Math.min(1, Number(rms || 0))); }
    setLowSpec(flag) { this.lowSpec = !!flag; }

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
        coreBright: preset.coreBright + (key === "listening" || key === "speaking" ? vRms * 0.28 : (key === "confirm" ? 0.14 * Math.sin(timeSec * 5.2) : 0)),
        widthBoost: preset.widthBoost + (key === "listening" ? vRms * 0.20 : 0),
        streamerAmp: preset.streamerAmp + (key === "speaking" ? vRms * 0.35 : vRms * 0.16),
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
        coreBright: this.cur.coreBright + rmsBoost * 0.28 + (this.state === "confirm" ? 0.12 * Math.sin(this.elapsed * 5.23) : 0),
        widthBoost: this.cur.widthBoost + (this.state === "listening" ? rmsBoost * 0.20 : 0),
        streamerAmp: this.cur.streamerAmp + (this.state === "speaking" ? rmsBoost * 0.35 : rmsBoost * 0.16),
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
