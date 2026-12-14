/**
 * Painterly Three.js material kit, procedural hand-painted CanvasTextures, toon cloud-shadow &
 * wind-sway shader patches, reflective water shader, sky dome, painted clouds, and Kuwahara + Grade
 * post-processing shaders (adapted from reference/style-test-02-painterly-village.html, ADR-006).
 */

import * as THREE from "three";

/* ---------- Deterministic PRNG & FBM Noise ---------- */

export function createSeededRng(initialSeed: number): () => number {
  let seed = initialSeed | 0;
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function hash2(x: number, y: number): number {
  const h = Math.sin(x * 127.1 + y * 311.7) * 43758.5453;
  return h - Math.floor(h);
}

export function vnoise(x: number, y: number): number {
  const xi = Math.floor(x);
  const yi = Math.floor(y);
  const xf = x - xi;
  const yf = y - yi;
  const u = xf * xf * (3 - 2 * xf);
  const v = yf * yf * (3 - 2 * yf);
  const a = hash2(xi, yi);
  const b = hash2(xi + 1, yi);
  const c = hash2(xi, yi + 1);
  const d = hash2(xi + 1, yi + 1);
  return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v;
}

export function fbm(x: number, y: number): number {
  let s = 0;
  let a = 0.5;
  let f = 1;
  for (let i = 0; i < 4; i++) {
    s += a * vnoise(x * f, y * f);
    f *= 2.03;
    a *= 0.5;
  }
  return s / 0.9375;
}

export function n3(x: number, y: number, z: number): number {
  return (vnoise(x + z * 1.7, y - z * 0.6) + vnoise(y + x * 1.3 + 5, z + 2)) * 0.5;
}

export function sstep(a: number, b: number, x: number): number {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
}

export const col = (hex: string): THREE.Color => new THREE.Color(hex);

/* ---------- Procedural Hand-Painted CanvasTextures ---------- */

function makeCanvas(w: number, h: number): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  return c;
}

function canvasToTex(c: HTMLCanvasElement, srgb = true): THREE.CanvasTexture {
  const t = new THREE.CanvasTexture(c);
  if (srgb) t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.anisotropy = 8;
  return t;
}

export function buildToonRampTex(): THREE.CanvasTexture {
  const c = makeCanvas(256, 1);
  const g = c.getContext("2d")!;
  const img = g.createImageData(256, 1);
  for (let i = 0; i < 256; i++) {
    const t = i / 255;
    const v = 0.44 + 0.30 * sstep(0.42, 0.5, t) + 0.26 * sstep(0.57, 0.67, t);
    const b = Math.round(v * 255);
    img.data.set([b, b, b, 255], i * 4);
  }
  g.putImageData(img, 0, 0);
  const tx = new THREE.CanvasTexture(c);
  tx.minFilter = tx.magFilter = THREE.LinearFilter;
  tx.generateMipmaps = false;
  return tx;
}

function drawStoneBlock(
  g: CanvasRenderingContext2D,
  rng: () => number,
  x: number,
  y: number,
  w: number,
  h: number,
  fill: string,
): void {
  const R = (a: number, b: number) => a + (b - a) * rng();
  const n = 12;
  const rx = w / 2 - 2.5;
  const ry = h / 2 - 2.5;
  const cx = x + w / 2;
  const cy = y + h / 2;
  g.beginPath();
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2;
    const ca = Math.cos(a);
    const sa = Math.sin(a);
    const k = R(0.9, 1.0);
    const px = cx + Math.sign(ca) * Math.abs(ca) ** 0.45 * rx * k;
    const py = cy + Math.sign(sa) * Math.abs(sa) ** 0.45 * ry * k;
    if (i > 0) g.lineTo(px, py);
    else g.moveTo(px, py);
  }
  g.closePath();
  g.fillStyle = fill;
  g.fill();
  g.save();
  g.clip();
  const gr = g.createLinearGradient(0, y, 0, y + h);
  gr.addColorStop(0, "rgba(255,250,230,.35)");
  gr.addColorStop(0.35, "rgba(255,250,230,0)");
  gr.addColorStop(0.7, "rgba(90,60,30,0)");
  gr.addColorStop(1, "rgba(90,60,30,.35)");
  g.fillStyle = gr;
  g.fillRect(x, y, w, h);
  for (let i = 0; i < 6; i++) {
    g.fillStyle = `rgba(110,80,50,${R(0.08, 0.2)})`;
    g.beginPath();
    g.arc(R(x, x + w), R(y, y + h), R(1, 3), 0, 7);
    g.fill();
  }
  g.restore();
}

export function buildStoneTex(rng: () => number): THREE.CanvasTexture {
  const R = (a: number, b: number) => a + (b - a) * rng();
  const pick = <T,>(arr: T[]): T => arr[(rng() * arr.length) | 0];
  const S = 512;
  const c = makeCanvas(S, S);
  const g = c.getContext("2d")!;
  g.fillStyle = "#b3a184";
  g.fillRect(0, 0, S, S);
  const pal = [
    "#ead5ad",
    "#dcc39c",
    "#d2b48a",
    "#efe2c4",
    "#c9ad86",
    "#ddc7a4",
    "#c4b296",
    "#e6d0a8",
    "#d3cab6",
    "#cbbfa6",
    "#bfae92",
    "#e2cfae",
  ];
  const rows: number[] = [];
  let tot = 0;
  while (tot < S) {
    let h = Math.round(R(24, 62));
    if (S - tot - h < 24) h = S - tot;
    rows.push(h);
    tot += h;
  }
  let y = 0;
  for (const h of rows) {
    let x = -R(0, 60);
    while (x < S) {
      const w = R(30, 130);
      const c2 = pick(pal);
      for (const ox of [0, -S]) drawStoneBlock(g, rng, x + ox, y, w, h, c2);
      x += w;
    }
    y += h;
  }
  return canvasToTex(c);
}

export function buildRoofTex(
  rng: () => number,
  palette?: Array<[string, string]>,
  baseFill = "#7e3020",
): THREE.CanvasTexture {
  const pick = <T,>(arr: T[]): T => arr[(rng() * arr.length) | 0];
  const S = 256;
  const c = makeCanvas(S, S);
  const g = c.getContext("2d")!;
  const th = 32;
  const tw = 32;
  g.fillStyle = baseFill;
  g.fillRect(0, 0, S, S);
  const pal: Array<[string, string]> = palette ?? [
    ["#e07a50", "#b04a2e"],
    ["#d86d44", "#a54028"],
    ["#e8875a", "#b85434"],
    ["#cf633c", "#9c3a24"],
    ["#dd7448", "#aa452c"],
  ];
  for (let r = -1; r <= S / th; r++) {
    const off = ((r & 1) * tw) / 2;
    for (let i = -1; i <= S / tw; i++) {
      const x = i * tw + off;
      const y = r * th;
      const [a, b] = pick(pal);
      const gr = g.createLinearGradient(0, y, 0, y + th);
      gr.addColorStop(0, a);
      gr.addColorStop(1, b);
      g.fillStyle = gr;
      g.beginPath();
      g.moveTo(x + 1.5, y);
      g.lineTo(x + tw - 1.5, y);
      g.lineTo(x + tw - 1.5, y + th * 0.72);
      g.quadraticCurveTo(x + tw / 2, y + th + 5, x + 1.5, y + th * 0.72);
      g.closePath();
      g.fill();
      g.fillStyle = "rgba(255,230,200,.18)";
      g.fillRect(x + 4, y + 2, 3, th * 0.6);
    }
  }
  return canvasToTex(c);
}

export function buildWoodTex(rng: () => number): THREE.CanvasTexture {
  const R = (a: number, b: number) => a + (b - a) * rng();
  const pick = <T,>(arr: T[]): T => arr[(rng() * arr.length) | 0];
  const S = 256;
  const c = makeCanvas(S, S);
  const g = c.getContext("2d")!;
  let x = 0;
  while (x < S) {
    let w = Math.round(R(30, 48));
    if (S - x - w < 24) w = S - x;
    g.fillStyle = pick(["#7d4c2c", "#8a5633", "#6f4327", "#94613b", "#7a4a30"]);
    g.fillRect(x, 0, w, S);
    for (let k = 0; k < 7; k++) {
      g.strokeStyle = `rgba(${rng() < 0.5 ? "40,20,10" : "255,220,170"},${R(0.08, 0.18)})`;
      g.lineWidth = R(1, 2.5);
      g.beginPath();
      const sx = x + R(3, w - 3);
      g.moveTo(sx, 0);
      for (let yy = 0; yy <= S; yy += 32) {
        g.lineTo(sx + Math.sin(yy * 0.05 + k) * 2, yy);
      }
      g.stroke();
    }
    g.fillStyle = "#3a2314";
    g.fillRect(x, 0, 2, S);
    x += w;
  }
  return canvasToTex(c);
}

export function buildShutterTex(): THREE.CanvasTexture {
  const S = 64;
  const c = makeCanvas(S, S);
  const g = c.getContext("2d")!;
  g.fillStyle = "#4aa597";
  g.fillRect(0, 0, S, S);
  for (let y = 0; y < S; y += 8) {
    g.fillStyle = "#76c9b8";
    g.fillRect(0, y, S, 2);
    g.fillStyle = "#2f7a70";
    g.fillRect(0, y + 6, S, 2);
  }
  return canvasToTex(c);
}

export function buildPaintedCloudTex(rng: () => number): THREE.CanvasTexture {
  const R = (a: number, b: number) => a + (b - a) * rng();
  const W = 512;
  const Hc = 320;
  const A = Hc / W;
  const c = makeCanvas(W, Hc);
  const g = c.getContext("2d")!;
  const img = g.createImageData(W, Hc);
  const D = img.data;
  const puffs: Array<[number, number, number]> = [];
  const n = 16 + ((rng() * 10) | 0);
  const o = R(0, 99);

  // Continuous soft cumulus base puffs so clouds never develop hollow cave-like arches underneath
  const baseCount = 8;
  for (let i = 0; i < baseCount; i++) {
    const t = i / (baseCount - 1);
    const x = 0.20 + t * 0.60 + R(-0.03, 0.03);
    const edgeFade = 1 - Math.abs(t - 0.5) * 1.15;
    const r = R(0.065, 0.095) * (0.65 + 0.45 * edgeFade);
    puffs.push([x, A * 0.73 - R(0.0, 0.03), r]);
  }
  for (let i = 0; i < n; i++) {
    const x = R(0.20, 0.80);
    const top = Math.max(0, 1 - Math.abs(x - 0.5) * 1.85);
    const r = R(0.05, 0.105) * (0.55 + top * 0.75);
    puffs.push([x, A * 0.73 - r * R(0.35, 0.95) - top * R(0.03, 0.16), r]);
  }
  const field = (x: number, y: number): number => {
    let f = 0;
    for (const [px, py, r] of puffs) {
      const dx = x - px;
      const dy = (y - py) * 1.25;
      const q = 1 - Math.sqrt(dx * dx + dy * dy) / r;
      if (q > 0) f += q * q * (3 - 2 * q);
    }
    return (1 - Math.exp(-2.2 * f)) * sstep(A * 0.84, A * 0.70, y);
  };
  const SH = [178, 192, 218];
  const MD = [230, 236, 246];
  const HI = [255, 253, 248];
  const lerp3 = (a: number[], b: number[], k: number) => a.map((v, idx) => v + (b[idx] - v) * k);

  for (let j = 0; j < Hc; j++) {
    for (let i = 0; i < W; i++) {
      const x = i / W;
      const y = j / W;
      const base = field(x, y);
      if (base < 0.03) continue;
      const f = base + (fbm(x * 11 + o, y * 11) - 0.5) * 0.55 * Math.min(1, base * 2 + 0.15);
      const a = sstep(0.1, 0.3, f);
      if (a <= 0) continue;
      const lit = base - field(x - 0.03, y - 0.045);
      const b = Math.min(
        1,
        Math.max(
          0,
          0.62 +
            lit * 3.2 +
            (fbm(x * 26 + o, y * 26) - 0.5) * 0.28 -
            sstep(A * 0.45, A * 0.82, y) * 0.38 +
            sstep(A * 0.5, A * 0.12, y) * 0.2,
        ),
      );
      const cc = lerp3(lerp3(SH, MD, sstep(0.12, 0.55, b)), HI, sstep(0.55, 0.9, b));
      const p = (j * W + i) * 4;
      D[p] = cc[0];
      D[p + 1] = cc[1];
      D[p + 2] = cc[2];
      D[p + 3] = a * 255;
    }
  }
  g.putImageData(img, 0, 0);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

export function buildSoftSpriteTex(
  c0 = "rgba(255,255,255,0.9)",
  c1 = "rgba(255,255,255,0.4)",
  c2 = "rgba(255,255,255,0)",
): THREE.CanvasTexture {
  const c = makeCanvas(64, 64);
  const g = c.getContext("2d")!;
  const gr = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  gr.addColorStop(0, c0);
  gr.addColorStop(0.5, c1);
  gr.addColorStop(1, c2);
  g.fillStyle = gr;
  g.fillRect(0, 0, 64, 64);
  return canvasToTex(c);
}

/* ---------- Cloud-Shadow & Wind-Sway Toon Shader Patch ---------- */

const GLNOISE = `
float h21(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}
float vn(vec2 p){vec2 i=floor(p),f=fract(p);vec2 u=f*f*(3.-2.*f);return mix(mix(h21(i),h21(i+vec2(1.,0.)),u.x),mix(h21(i+vec2(0.,1.)),h21(i+vec2(1.,1.)),u.x),u.y);}
float cloudK(vec2 p){p=p*.022+vec2(uTime*.018,uTime*.007);float n=vn(p)*.55+vn(p*2.13+7.)*.3+vn(p*4.7+3.)*.15;return smoothstep(.50,.64,n);}
`;

type SwayMode = "none" | "grass" | "tree";

function swayGlsl(mode: SwayMode, amp: number): string {
  if (mode === "grass") {
    return `
    vec3 ip = vec3(0.0);
    #ifdef USE_INSTANCING
      ip = instanceMatrix[3].xyz;
    #endif
    float gust = 0.3 + 1.4 * vn(ip.xz * 0.09 - vec2(uTime * 0.45, uTime * 0.15));
    float sw = (sin(uTime * 1.7 + ip.x * 0.55 + ip.z * 0.35) * 0.5 + 0.5) * gust + 0.2 * sin(uTime * 3.3 + ip.x * 1.7);
    transformed.x += sw * ${amp.toFixed(4)} * max(0.0, position.y);
    transformed.z += sw * ${(amp * 0.45).toFixed(4)} * max(0.0, position.y);
    `;
  }
  if (mode === "tree") {
    return `
    vec3 tw = (modelMatrix * vec4(transformed, 1.0)).xyz;
    float gust = 0.45 + vn(tw.xz * 0.05 - vec2(uTime * 0.35, uTime * 0.12));
    float sw = sin(uTime * 1.25 + tw.x * 0.35 + tw.z * 0.25 + tw.y * 0.45) * gust + 0.35 * sin(uTime * 2.4 + tw.y * 1.3 + tw.x);
    transformed.x += sw * ${amp.toFixed(4)};
    transformed.z += sw * ${(amp * 0.6).toFixed(4)};
    transformed.y += sin(uTime * 1.9 + tw.x * 2.0) * ${(amp * 0.2).toFixed(4)};
    `;
  }
  return "";
}

export function patchToonMaterial(
  mat: THREE.MeshToonMaterial,
  uTime: { value: number },
  mode: SwayMode = "none",
  amp = 0,
): THREE.MeshToonMaterial {
  mat.onBeforeCompile = (shader) => {
    shader.uniforms.uTime = uTime;
    shader.vertexShader =
      "uniform float uTime;\nvarying vec2 vCW;\n" +
      GLNOISE +
      shader.vertexShader
        .replace("#include <begin_vertex>", "#include <begin_vertex>\n" + swayGlsl(mode, amp))
        .replace(
          "#include <worldpos_vertex>",
          "#include <worldpos_vertex>\n{vec4 cwp=vec4(transformed,1.);\n#ifdef USE_INSTANCING\ncwp=instanceMatrix*cwp;\n#endif\nvCW=(modelMatrix*cwp).xz;}",
        );
    shader.fragmentShader =
      "uniform float uTime;\nvarying vec2 vCW;\n" +
      GLNOISE +
      shader.fragmentShader.replace(
        "#include <opaque_fragment>",
        "#include <opaque_fragment>\ngl_FragColor.rgb *= mix(vec3(1.0), vec3(0.64, 0.72, 0.90), cloudK(vCW));",
      );
  };
  mat.customProgramCacheKey = () => `painterly_${mode}_${amp.toFixed(4)}`;
  return mat;
}

/* ---------- Natural Lowland River & Still Muddy Paddy Water Shaders ---------- */

export function createReflectiveWaterMaterial(
  uTime: { value: number },
  uSunDir: { value: THREE.Vector3 },
): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    side: THREE.DoubleSide,
    uniforms: {
      uTime,
      uSunDir,
      uSkyTop: { value: col("#1f74d1") },
      uSkyMid: { value: col("#6bb2ea") },
      uSkyHor: { value: col("#d5eaf5") },
      uDeepWater: { value: col("#224945") },
      uMidWater: { value: col("#39614f") },
      uShallowWater: { value: col("#6c6f48") },
      uBankMud: { value: col("#7a6849") },
      uFoamColor: { value: col("#ebe6d5") },
      uFogColor: { value: col("#cfe6f3") },
      uFogNear: { value: 140.0 },
      uFogFar: { value: 680.0 },
    },
    vertexShader: `
      attribute float aFade;
      varying vec3 vWorldPos;
      varying vec2 vUv;
      varying float vFade;
      void main() {
        vUv = uv;
        vFade = aFade;
        vec4 wp = modelMatrix * vec4(position, 1.0);
        vWorldPos = wp.xyz;
        gl_Position = projectionMatrix * viewMatrix * wp;
      }
    `,
    fragmentShader: `
      uniform float uTime;
      uniform vec3 uSunDir;
      uniform vec3 uSkyTop, uSkyMid, uSkyHor;
      uniform vec3 uDeepWater, uMidWater, uShallowWater, uBankMud, uFoamColor;
      uniform vec3 uFogColor;
      uniform float uFogNear, uFogFar;
      varying vec3 vWorldPos;
      varying vec2 vUv;
      varying float vFade;
      ${GLNOISE}

      void main() {
        vec2 p = vWorldPos.xz;
        // Gentle downstream flow strictly along the river polyline (vUv.y = arc-length)
        float flow1 = uTime * 0.22;
        float flow2 = uTime * 0.36;
        float r1 = vn(vec2(vUv.x * 4.8, vUv.y * 4.2 - flow1));
        float r2 = vn(vec2(vUv.x * 9.5 + 2.3, vUv.y * 8.6 - flow2));
        float ripple = (r1 * 0.62 + r2 * 0.38) - 0.5;

        // Soft organic normal perturbation
        vec3 N = normalize(vec3(ripple * 0.16, 1.0, (r2 - 0.5) * 0.15));
        vec3 V = normalize(cameraPosition - vWorldPos);
        vec3 R = reflect(-V, N);

        // Soft, natural Fresnel sky reflection (never harsh mirror-cyan)
        float fres = pow(1.0 - clamp(dot(N, V), 0.0, 1.0), 2.8);
        float rh = clamp(R.y, 0.0, 1.0);
        vec3 reflSky = mix(uSkyHor, uSkyMid, smoothstep(0.0, 0.28, rh));
        reflSky = mix(reflSky, uSkyTop, smoothstep(0.28, 0.85, rh));
        // Warm, slightly desaturated natural reflection tint
        reflSky = mix(reflSky, vec3(0.76, 0.82, 0.78), 0.28);

        // Depth colour profile from vUv.x in [0..1]: muddy bank -> earthy greenish shallows -> deep olive-teal center
        float bankDist = min(vUv.x, 1.0 - vUv.x) * 2.0; // 0 at shore, 1 at center
        float depthNoise = (vn(p * 0.18) - 0.5) * 0.14;
        float effDepth = clamp(bankDist + depthNoise, 0.0, 1.0);

        vec3 bodyCol = mix(uBankMud, uShallowWater, smoothstep(0.0, 0.24, effDepth));
        bodyCol = mix(bodyCol, uMidWater, smoothstep(0.22, 0.62, effDepth));
        bodyCol = mix(bodyCol, uDeepWater, smoothstep(0.58, 0.96, effDepth));

        float reflAmt = clamp(0.11 + 0.44 * fres, 0.0, 0.54) * smoothstep(0.04, 0.26, bankDist);
        vec3 waterCol = mix(bodyCol, reflSky, reflAmt);

        // Gentle sun shimmer along slow current ripples
        vec3 H = normalize(normalize(uSunDir) + V);
        float spec = pow(max(dot(N, H), 0.0), 38.0);
        float toonSparkle = smoothstep(0.38, 0.50, spec) * 0.40 + smoothstep(0.72, 0.82, spec) * 0.30;
        waterCol += vec3(1.0, 0.95, 0.82) * toonSparkle * 0.42 * smoothstep(0.10, 0.35, bankDist);

        // Subtle drifting downstream current streaks & soft muddy-bank ripple foam
        float streakNoise = vn(vec2(vUv.x * 11.0, vUv.y * 2.4 - uTime * 0.28));
        float streak = smoothstep(0.66, 0.80, streakNoise) * 0.20 * smoothstep(0.16, 0.52, bankDist);
        float shoreFoam = (1.0 - smoothstep(0.02, 0.11, bankDist + ripple * 0.05)) * 0.36;
        waterCol = mix(waterCol, uFoamColor, clamp(shoreFoam + streak, 0.0, 0.55));

        // Moving cloud shadow matching terrain
        waterCol *= mix(vec3(1.0), vec3(0.68, 0.75, 0.88), cloudK(p));

        // Distance fog blend
        float camDist = length(cameraPosition - vWorldPos);
        float fogF = smoothstep(uFogNear, uFogFar, camDist);
        waterCol = mix(waterCol, uFogColor, fogF);

        float edgeAlpha = mix(0.0, 0.95, smoothstep(0.0, 0.16, bankDist));
        float alpha = edgeAlpha * clamp(vFade, 0.0, 1.0);
        if (alpha < 0.01) discard;
        gl_FragColor = vec4(waterCol, alpha);
      }
    `,
  });
}

/**
 * Shallow, still, muddy-brown flooded rice paddy water with subtle sky & rice-stalk reflections.
 */
export function createPaddyWaterMaterial(
  uTime: { value: number },
  uSunDir: { value: THREE.Vector3 },
): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    side: THREE.DoubleSide,
    uniforms: {
      uTime,
      uSunDir,
      uSkyHor: { value: col("#d5eaf5") },
      uSkyMid: { value: col("#6bb2ea") },
      uMudDark: { value: col("#4d3e2c") },
      uMudLight: { value: col("#705d42") },
      uRiceRefl: { value: col("#5d7536") },
      uFogColor: { value: col("#cfe6f3") },
      uFogNear: { value: 140.0 },
      uFogFar: { value: 680.0 },
    },
    vertexShader: `
      varying vec3 vWorldPos;
      varying vec2 vUv;
      void main() {
        vUv = uv;
        vec4 wp = modelMatrix * vec4(position, 1.0);
        vWorldPos = wp.xyz;
        gl_Position = projectionMatrix * viewMatrix * wp;
      }
    `,
    fragmentShader: `
      uniform float uTime;
      uniform vec3 uSunDir;
      uniform vec3 uSkyHor, uSkyMid;
      uniform vec3 uMudDark, uMudLight, uRiceRefl;
      uniform vec3 uFogColor;
      uniform float uFogNear, uFogFar;
      varying vec3 vWorldPos;
      varying vec2 vUv;
      ${GLNOISE}

      void main() {
        vec2 p = vWorldPos.xz;
        // Still water: only the faintest slow breeze shimmer
        float s1 = vn(p * 0.9 + vec2(uTime * 0.05, -uTime * 0.04));
        float s2 = vn(p * 2.1 - vec2(uTime * 0.04, uTime * 0.03));
        float shimmer = (s1 * 0.6 + s2 * 0.4) - 0.5;

        vec3 N = normalize(vec3(shimmer * 0.05, 1.0, shimmer * 0.05));
        vec3 V = normalize(cameraPosition - vWorldPos);
        float fres = pow(1.0 - clamp(dot(N, V), 0.0, 1.0), 2.4);

        // Shallow warm muddy-brown bed with organic silt patches
        float silt = vn(p * 0.42);
        vec3 mudCol = mix(uMudDark, uMudLight, smoothstep(0.25, 0.78, silt));

        // Subtle reflection of standing rice stalks in the still muddy water
        float stalkRefl = smoothstep(0.32, 0.72, vn(p * 1.65 + vec2(0.0, shimmer * 0.25)));
        vec3 waterCol = mix(mudCol, uRiceRefl, stalkRefl * 0.42);

        // Muted sky sheen at grazing angles
        vec3 softSky = mix(uSkyHor, uSkyMid, 0.35);
        waterCol = mix(waterCol, softSky, clamp(0.08 + 0.34 * fres, 0.0, 0.40));

        // Faint warm sunlit glint
        vec3 H = normalize(normalize(uSunDir) + V);
        float spec = pow(max(dot(N, H), 0.0), 48.0);
        waterCol += vec3(1.0, 0.95, 0.80) * smoothstep(0.55, 0.75, spec) * 0.18;

        // Moving cloud shadow & distance fog
        waterCol *= mix(vec3(1.0), vec3(0.70, 0.76, 0.88), cloudK(p));
        float camDist = length(cameraPosition - vWorldPos);
        float fogF = smoothstep(uFogNear, uFogFar, camDist);
        waterCol = mix(waterCol, uFogColor, fogF);

        gl_FragColor = vec4(waterCol, 0.88);
      }
    `,
  });
}

/* ---------- Sky Dome Shader ---------- */

export function createPainterlySkyDome(): THREE.Mesh<THREE.SphereGeometry, THREE.ShaderMaterial> {
  const mat = new THREE.ShaderMaterial({
    side: THREE.BackSide,
    depthWrite: false,
    fog: false,
    uniforms: {
      top: { value: col("#1f74d1") },
      mid: { value: col("#5eaae8") },
      hor: { value: col("#cfe6f3") },
    },
    vertexShader:
      "varying vec3 vP;void main(){vP=normalize(position);gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",
    fragmentShader:
      "uniform vec3 top,mid,hor;varying vec3 vP;void main(){float h=max(vP.y,0.);vec3 c=mix(hor,mid,smoothstep(0.,.18,h));c=mix(c,top,smoothstep(.18,.75,h));gl_FragColor=vec4(c,1.);}",
  });
  const sky = new THREE.Mesh(new THREE.SphereGeometry(920, 32, 16), mat);
  sky.renderOrder = -1;
  return sky;
}

/* ---------- Kuwahara Painterly Filter & Color Grade Post-Pass Shaders ---------- */

export const KuwaharaShader = {
  uniforms: {
    tDiffuse: { value: null as THREE.Texture | null },
    resolution: { value: new THREE.Vector2(1, 1) },
  },
  vertexShader:
    "varying vec2 vUv;void main(){vUv=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",
  fragmentShader: `
    uniform sampler2D tDiffuse;
    uniform vec2 resolution;
    varying vec2 vUv;
    #define RAD 4
    void q(vec2 o0, inout vec3 m, inout float sg) {
      vec2 px = 1.0 / max(resolution, vec2(1.0));
      vec3 s = vec3(0.0), s2 = vec3(0.0);
      for (int j = 0; j <= RAD; j++) {
        for (int i = 0; i <= RAD; i++) {
          vec3 c = texture2D(tDiffuse, vUv + (o0 * vec2(float(i), float(j))) * px).rgb;
          s += c;
          s2 += c * c;
        }
      }
      float n = float((RAD + 1) * (RAD + 1));
      m = s / n;
      vec3 v = abs(s2 / n - m * m);
      sg = v.r + v.g + v.b;
    }
    void main() {
      vec3 m0, m1, m2, m3;
      float a, b, c, d;
      q(vec2(-1.0, -1.0), m0, a);
      q(vec2( 1.0, -1.0), m1, b);
      q(vec2(-1.0,  1.0), m2, c);
      q(vec2( 1.0,  1.0), m3, d);
      vec4 w = 1.0 / pow(vec4(a, b, c, d) * 60.0 + 1e-3, vec4(2.0));
      vec3 col = (m0 * w.x + m1 * w.y + m2 * w.z + m3 * w.w) / (w.x + w.y + w.z + w.w);
      gl_FragColor = vec4(col, 1.0);
    }
  `,
};

export const GradeShader = {
  uniforms: {
    tDiffuse: { value: null as THREE.Texture | null },
    sat: { value: 1.15 },
    warm: { value: 0.045 },
    vig: { value: 0.28 },
    resolution: { value: new THREE.Vector2(1, 1) },
  },
  vertexShader: KuwaharaShader.vertexShader,
  fragmentShader: `
    uniform sampler2D tDiffuse;
    uniform float sat, warm, vig;
    uniform vec2 resolution;
    varying vec2 vUv;
    float hash(vec2 p){return fract(sin(dot(p,vec2(12.9898,78.233)))*43758.5453);}
    void main() {
      vec3 c = texture2D(tDiffuse, vUv).rgb;
      float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
      c = max(mix(vec3(l), c, sat), 0.0);
      c *= vec3(1.0 + warm, 1.0, 1.0 - warm * 1.2);
      vec2 d = vUv - 0.5;
      c *= 1.0 - vig * dot(d, d) * 1.4;
      c *= 1.0 + (hash(floor(vUv * max(resolution, vec2(1.0)) / 2.0)) - 0.5) * 0.032;
      gl_FragColor = vec4(c, 1.0);
    }
  `,
};

/* ---------- Shared Material Kit Bundle ---------- */

export interface PainterlyMaterialKit {
  uTime: { value: number };
  uSunDir: { value: THREE.Vector3 };
  rampTex: THREE.CanvasTexture;
  cloudTextures: THREE.CanvasTexture[];
  smokeTex: THREE.CanvasTexture;
  moteTex: THREE.CanvasTexture;
  materials: {
    stone: THREE.MeshToonMaterial;
    roof: THREE.MeshToonMaterial;
    woodRoof: THREE.MeshToonMaterial;
    wood: THREE.MeshToonMaterial;
    shutter: THREE.MeshToonMaterial;
    glass: THREE.MeshToonMaterial;
    teal: THREE.MeshToonMaterial;
    trim: THREE.MeshToonMaterial;
    ridge: THREE.MeshToonMaterial;
    iron: THREE.MeshToonMaterial;
    pot: THREE.MeshToonMaterial;
    barrel: THREE.MeshToonMaterial;
    sack: THREE.MeshToonMaterial;
    bark: THREE.MeshToonMaterial;
    leaf: THREE.MeshToonMaterial;
    grassBlade: THREE.MeshToonMaterial;
    flower: THREE.MeshToonMaterial;
    cropStalk: THREE.MeshToonMaterial;
    riceStalk: THREE.MeshToonMaterial;
    rock: THREE.MeshToonMaterial;
    ground: THREE.MeshToonMaterial;
    cobble: THREE.MeshToonMaterial;
    water: THREE.ShaderMaterial;
    paddyWater: THREE.ShaderMaterial;
  };
  uvScales: Record<string, number>;
  getColorToonMaterial: (hex: string) => THREE.MeshToonMaterial;
  dispose: () => void;
}

export function createPainterlyMaterialKit(): PainterlyMaterialKit {
  const rng = createSeededRng(11);
  const uTime = { value: 0 };
  const uSunDir = { value: new THREE.Vector3(-0.48, 0.72, 0.42).normalize() };
  const rampTex = buildToonRampTex();

  const stoneMap = buildStoneTex(rng);
  const roofMap = buildRoofTex(rng);
  const woodRoofMap = buildRoofTex(
    rng,
    [
      ["#b66f43", "#854a28"],
      ["#a9633a", "#784021"],
      ["#c47c4e", "#8f522e"],
      ["#9e5a34", "#6e391c"],
    ],
    "#582d16",
  );
  const woodMap = buildWoodTex(rng);
  const shutterMap = buildShutterTex();
  const cloudTextures = Array.from({ length: 6 }, () => buildPaintedCloudTex(rng));
  const smokeTex = buildSoftSpriteTex(
    "rgba(255,255,255,0.88)",
    "rgba(255,255,255,0.38)",
    "rgba(255,255,255,0)",
  );
  const moteTex = buildSoftSpriteTex(
    "rgba(255,250,200,1)",
    "rgba(255,250,200,0.45)",
    "rgba(255,250,200,0)",
  );

  const toon = (
    opts: THREE.MeshToonMaterialParameters,
    mode: SwayMode = "none",
    amp = 0,
  ): THREE.MeshToonMaterial =>
    patchToonMaterial(new THREE.MeshToonMaterial({ gradientMap: rampTex, ...opts }), uTime, mode, amp);

  const materials = {
    stone: toon({ map: stoneMap }),
    roof: toon({ map: roofMap }),
    woodRoof: toon({ map: woodRoofMap }),
    wood: toon({ map: woodMap }),
    shutter: toon({ map: shutterMap }),
    glass: toon({ color: "#2d4352" }),
    teal: toon({ color: "#3f9a8e" }),
    trim: toon({ color: "#f0e3c6" }),
    ridge: toon({ color: "#9a3f27" }),
    iron: toon({ color: "#3b3632" }),
    pot: toon({ color: "#cf6a40" }),
    barrel: toon({ color: "#8c5a35" }),
    sack: toon({ color: "#d6c197" }),
    bark: toon({ color: "#6c4a33" }),
    leaf: toon({ vertexColors: true }, "tree", 0.07),
    grassBlade: toon({ vertexColors: true, side: THREE.DoubleSide }, "grass", 0.14),
    flower: toon({}, "grass", 0.05),
    cropStalk: toon({ vertexColors: true, side: THREE.DoubleSide }, "tree", 0.045),
    riceStalk: toon({ vertexColors: true, side: THREE.DoubleSide }, "grass", 0.085),
    rock: toon({ vertexColors: true }),
    ground: toon({ vertexColors: true }),
    cobble: toon({}),
    water: createReflectiveWaterMaterial(uTime, uSunDir),
    paddyWater: createPaddyWaterMaterial(uTime, uSunDir),
  };

  const colorCache = new Map<string, THREE.MeshToonMaterial>();
  const getColorToonMaterial = (hex: string): THREE.MeshToonMaterial => {
    const k = hex.toLowerCase();
    let m = colorCache.get(k);
    if (!m) {
      m = toon({ color: k });
      colorCache.set(k, m);
    }
    return m;
  };

  const texturesToDispose: THREE.Texture[] = [
    rampTex,
    stoneMap,
    roofMap,
    woodRoofMap,
    woodMap,
    shutterMap,
    smokeTex,
    moteTex,
    ...cloudTextures,
  ];

  return {
    uTime,
    uSunDir,
    rampTex,
    cloudTextures,
    smokeTex,
    moteTex,
    materials,
    uvScales: {
      stone: 3.0,
      roof: 1.7,
      woodRoof: 1.7,
      wood: 1.3,
      shutter: 0.55,
    },
    getColorToonMaterial,
    dispose: () => {
      for (const m of Object.values(materials)) m.dispose();
      for (const m of colorCache.values()) m.dispose();
      for (const t of texturesToDispose) t.dispose();
    },
  };
}
