/**
 * Milestone 4b — Painterly Three.js Village Renderer (ADR-006).
 *
 * Implements the Three.js visual pipeline from reference/style-test-02-painterly-village.html:
 * - 42° FOV Y-up camera with damped OrbitControls, ground-hugging eye-level walking mode,
 *   WASD/Arrow walking, smooth preset tweens, and "From Above" overview.
 * - MeshToonMaterial ramp shading + moving cloud-shadow & wind-sway vertex patches.
 * - Soft PCF directional sun shadows + hemisphere sky/meadow fill + painted sky dome & drifting clouds.
 * - EffectComposer post-processing: RenderPass -> Kuwahara painterly filter -> Grade (saturation/warmth/grain) -> OutputPass.
 * - Differential static vs. dynamic world groups so daily/seasonal simulation playback stays smooth.
 */

import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { ShaderPass } from "three/examples/jsm/postprocessing/ShaderPass.js";
import { VillageAmbientAudio } from "./ambientAudio";
import {
  type AnimatedLivestockHandle,
  buildAnimalShelterAsset,
  buildBarrierAsset,
  buildBridgeAsset,
  buildFixtureAsset,
  buildLivestockAsset,
  buildPastureEnclosureAsset,
} from "./pastoralAssetKit";
import {
  GradeShader,
  KuwaharaShader,
  type PainterlyMaterialKit,
  col,
  createPainterlyMaterialKit,
  createPainterlySkyDome,
  createSeededRng,
  sstep,
} from "./painterlyMaterials";
import type {
  AABB3D,
  CameraPreset3D,
  PickableEntity3D,
  Vec3,
  WorldScene3D,
} from "./sceneBuilder";
import {
  type AnimatedVillagerHandle,
  appendTreeGeometries,
  buildCartAsset,
  buildCobbledPathMesh,
  buildCottageAsset,
  buildCropFieldAsset,
  buildGranaryAsset,
  buildMergedMesh,
  buildPainterlyTerrainAndMeadow,
  buildPersonAsset,
  buildRiverWaterAndBanks,
  buildSchoolhouseAsset,
  worldToThree,
} from "./villageAssetKit";
import {
  type VillagerMotionState,
  type VillagerNavigationContext,
  buildNavigationContext,
  buildTalkGroupSlots,
  createVillagerMotionState,
  stepVillagerMotion,
  syncVillagerToTimeOfDay,
} from "./villagerMotion";

export interface ThreeRendererOptions {
  onCameraChange?: () => void;
  initialPainterlyFilter?: boolean;
  initialSaturation?: number;
}

interface SmokeParticle {
  sprite: THREE.Sprite;
  origin: THREE.Vector3;
  phase: number;
  seed: number;
}

interface CirclingBird {
  group: THREE.Group;
  leftWing: THREE.Mesh;
  rightWing: THREE.Mesh;
  phase: number;
  radius: number;
  speed: number;
  heightOffset: number;
}

interface FlutterButterfly {
  group: THREE.Group;
  w1: THREE.Mesh;
  w2: THREE.Mesh;
  phase: number;
  cx: number;
  cz: number;
}

function disposeGroupGeometries(group: THREE.Group): void {
  const seen = new Set<THREE.BufferGeometry>();
  group.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (mesh.geometry && !seen.has(mesh.geometry)) {
      seen.add(mesh.geometry);
      mesh.geometry.dispose();
    }
  });
}

export class ThreeVillageRenderer {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly composer: EffectComposer;
  private readonly kuwaharaPass: ShaderPass;
  private readonly gradePass: ShaderPass;
  private readonly scene: THREE.Scene;
  private readonly camera: THREE.PerspectiveCamera;
  private readonly controls: OrbitControls;
  private readonly kit: PainterlyMaterialKit;

  private readonly skyDome: THREE.Mesh<THREE.SphereGeometry, THREE.ShaderMaterial>;
  private readonly hemiLight: THREE.HemisphereLight;
  private readonly sunLight: THREE.DirectionalLight;
  private readonly fog: THREE.Fog;

  private readonly staticWorldGroup = new THREE.Group();
  private readonly dynamicWorldGroup = new THREE.Group();
  private readonly atmosphereGroup = new THREE.Group();

  private clouds: Array<{ sprite: THREE.Sprite; baseX: number; baseY: number; baseZ: number }> = [];
  private smokeParticles: SmokeParticle[] = [];
  private birds: CirclingBird[] = [];
  private butterflies: FlutterButterfly[] = [];
  private motes: { points: THREE.Points; basePositions: Float32Array } | null = null;
  private villagers: AnimatedVillagerHandle[] = [];
  private villagerById = new Map<string, AnimatedVillagerHandle>();
  private villagerMotion = new Map<string, VillagerMotionState>();
  private villagerNav: VillagerNavigationContext = { paths: [], buildings: [], rivers: [] };
  private livestock: AnimatedLivestockHandle[] = [];
  private readonly ambientAudio = new VillageAmbientAudio();

  private sampleThreeGroundY: (tx: number, tz: number) => number | null = () => null;
  private sampleWorldFallbackZ: (wx: number, wy: number) => number | null = () => null;
  private villageFocusThree = new THREE.Vector3(75, 12, -80);
  private lastStaticKey = "";
  private sunTimeHours = 10.5;
  private seasonProgress = 0.0;
  private illustrativeRoutineEnabled = true;

  private tween: {
    t: number;
    duration: number;
    p0: THREE.Vector3;
    t0: THREE.Vector3;
    p1: THREE.Vector3;
    t1: THREE.Vector3;
  } | null = null;

  private readonly keysDown = new Set<string>();
  private readonly onKeyDownBound: (e: KeyboardEvent) => void;
  private readonly onKeyUpBound: (e: KeyboardEvent) => void;

  private rafId: number | null = null;
  private lastClockS = 0;
  private readonly clock = new THREE.Clock();
  private disposed = false;
  private readonly onCameraChange?: () => void;

  constructor(canvas: HTMLCanvasElement, opts?: ThreeRendererOptions) {
    this.onCameraChange = opts?.onCameraChange;

    this.renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: false,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.NeutralToneMapping;
    this.renderer.toneMappingExposure = 1.0;

    const haze = col("#cfe6f3");
    this.scene = new THREE.Scene();
    this.scene.background = haze;
    this.fog = new THREE.Fog(haze, 140, 680);
    this.scene.fog = this.fog;

    this.camera = new THREE.PerspectiveCamera(42, 16 / 10, 0.2, 2400);
    this.camera.up.set(0, 1, 0);
    this.camera.position.set(75, 14, -36);

    this.kit = createPainterlyMaterialKit();

    this.skyDome = createPainterlySkyDome();
    this.scene.add(this.skyDome);

    this.hemiLight = new THREE.HemisphereLight("#c4dcf0", "#9aa565", 1.15);
    this.scene.add(this.hemiLight);

    this.sunLight = new THREE.DirectionalLight("#ffe8c2", 3.0);
    this.sunLight.castShadow = true;
    this.sunLight.shadow.mapSize.set(2048, 2048);
    Object.assign(this.sunLight.shadow.camera, {
      left: -68,
      right: 68,
      top: 68,
      bottom: -68,
      near: 5,
      far: 260,
    });
    this.sunLight.shadow.bias = -0.0006;
    this.sunLight.shadow.normalBias = 0.04;
    this.sunLight.shadow.radius = 3;
    this.scene.add(this.sunLight, this.sunLight.target);

    this.scene.add(this.staticWorldGroup);
    this.scene.add(this.dynamicWorldGroup);
    this.scene.add(this.atmosphereGroup);

    this.initSkyClouds();

    // Post-processing pipeline: RenderPass -> Kuwahara -> Grade -> OutputPass
    const rt = new THREE.WebGLRenderTarget(1, 1, {
      type: THREE.HalfFloatType,
      samples: 4,
    });
    this.composer = new EffectComposer(this.renderer, rt);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.kuwaharaPass = new ShaderPass(KuwaharaShader);
    this.kuwaharaPass.enabled = opts?.initialPainterlyFilter ?? true;
    this.composer.addPass(this.kuwaharaPass);

    this.gradePass = new ShaderPass(GradeShader);
    this.gradePass.uniforms.sat.value = opts?.initialSaturation ?? 1.15;
    this.composer.addPass(this.gradePass);
    this.composer.addPass(new OutputPass());

    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.minDistance = 2.0;
    this.controls.maxDistance = 850;
    this.controls.maxPolarAngle = Math.PI * 0.495;
    this.controls.minPolarAngle = 0.08;
    this.controls.screenSpacePanning = false;
    this.controls.addEventListener("start", () => {
      this.tween = null;
    });
    this.controls.addEventListener("change", () => {
      this.onCameraChange?.();
    });

    // Gentle WASD / Arrow-key eye-level walking (ignored only when typing in text inputs)
    this.onKeyDownBound = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "TEXTAREA" || tag === "SELECT") return;
      if (tag === "INPUT") {
        const inputType = (target as HTMLInputElement).type?.toLowerCase();
        if (inputType !== "checkbox" && inputType !== "range" && inputType !== "radio") {
          return;
        }
      }
      const k = e.key.toLowerCase();
      if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
        e.preventDefault();
        this.keysDown.add(k);
        this.tween = null;
      }
    };
    this.onKeyUpBound = (e: KeyboardEvent) => {
      this.keysDown.delete(e.key.toLowerCase());
    };
    window.addEventListener("keydown", this.onKeyDownBound);
    window.addEventListener("keyup", this.onKeyUpBound);

    this.applySunPosition();
    this.startLoop();
  }

  private initSkyClouds(): void {
    const rng = createSeededRng(42);
    const R = (a: number, b: number) => a + (b - a) * rng();
    for (let i = 0; i < 12; i++) {
      const mat = new THREE.SpriteMaterial({
        map: this.kit.cloudTextures[i % this.kit.cloudTextures.length],
        fog: false,
        depthWrite: false,
        transparent: true,
        opacity: 0.9,
      });
      const sp = new THREE.Sprite(mat);
      const ang = (i / 12) * Math.PI * 2 + R(-0.22, 0.22);
      const dist = R(480, 680);
      const sc = R(72, 130);
      const bx = Math.cos(ang) * dist;
      const by = R(185, 310);
      const bz = Math.sin(ang) * dist;
      sp.position.set(bx, by, bz);
      sp.scale.set(sc, sc * 0.46, 1);
      this.clouds.push({ sprite: sp, baseX: bx, baseY: by, baseZ: bz });
      this.scene.add(sp);
    }
  }

  private startLoop(): void {
    this.clock.start();
    const tick = () => {
      if (this.disposed) return;
      const elapsed = this.clock.getElapsedTime();
      const dt = Math.min(0.1, Math.max(0.001, elapsed - this.lastClockS));
      this.lastClockS = elapsed;
      this.frame(elapsed, dt);
      this.rafId = window.requestAnimationFrame(tick);
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  private frame(t: number, dt: number): void {
    this.kit.uTime.value = t;

    // Smooth camera preset tween
    if (this.tween) {
      this.tween.t = Math.min(1, this.tween.t + dt / this.tween.duration);
      const k = this.tween.t * this.tween.t * (3 - 2 * this.tween.t);
      this.camera.position.lerpVectors(this.tween.p0, this.tween.p1, k);
      this.controls.target.lerpVectors(this.tween.t0, this.tween.t1, k);
      if (this.tween.t >= 1) this.tween = null;
    }

    // Keyboard WASD / Arrow walking along ground plane
    if (this.keysDown.size > 0) {
      const fwd = new THREE.Vector3();
      this.camera.getWorldDirection(fwd);
      fwd.y = 0;
      if (fwd.lengthSq() > 1e-5) fwd.normalize();
      const right = new THREE.Vector3(-fwd.z, 0, fwd.x);

      let moveFwd = 0;
      let moveRight = 0;
      if (this.keysDown.has("w") || this.keysDown.has("arrowup")) moveFwd += 1;
      if (this.keysDown.has("s") || this.keysDown.has("arrowdown")) moveFwd -= 1;
      if (this.keysDown.has("d") || this.keysDown.has("arrowright")) moveRight += 1;
      if (this.keysDown.has("a") || this.keysDown.has("arrowleft")) moveRight -= 1;

      if (moveFwd !== 0 || moveRight !== 0) {
        const speed = 14.0 * dt;
        const step = new THREE.Vector3()
          .addScaledVector(fwd, moveFwd)
          .addScaledVector(right, moveRight)
          .normalize()
          .multiplyScalar(speed);
        const prevGround = this.sampleThreeGroundY(this.camera.position.x, this.camera.position.z);
        this.camera.position.add(step);
        this.controls.target.add(step);
        const nextGround = this.sampleThreeGroundY(this.camera.position.x, this.camera.position.z);
        if (prevGround !== null && nextGround !== null) {
          const dy = nextGround - prevGround;
          this.camera.position.y += dy;
          this.controls.target.y += dy;
        }
      }
    }

    this.controls.update();

    // Keep camera above ground grass
    const camGround = this.sampleThreeGroundY(this.camera.position.x, this.camera.position.z);
    if (camGround !== null && this.camera.position.y < camGround + 0.85) {
      this.camera.position.y = camGround + 0.85;
    }

    // Drift high sky clouds gently around the village focus (always well above horizon hills)
    for (const c of this.clouds) {
      c.baseX += dt * 1.4;
      if (c.baseX > 720) c.baseX = -720;
      c.sprite.position.x = this.villageFocusThree.x + c.baseX;
      c.sprite.position.y = this.villageFocusThree.y + c.baseY;
      c.sprite.position.z = this.villageFocusThree.z + c.baseZ;
    }

    // Update sunlit motes, chimney smoke, birds, butterflies & villager idle breathing
    if (this.motes) {
      const mp = this.motes.points.geometry.attributes.position as THREE.BufferAttribute;
      const b = this.motes.basePositions;
      for (let i = 0; i < mp.count; i++) {
        mp.setXYZ(
          i,
          b[i * 3] + Math.sin(t * 0.3 + i) * 0.4,
          b[i * 3 + 1] + Math.sin(t * 0.5 + i * 1.7) * 0.3,
          b[i * 3 + 2] + Math.cos(t * 0.27 + i * 0.7) * 0.4,
        );
      }
      mp.needsUpdate = true;
    }

    for (const sp of this.smokeParticles) {
      const age = (t / 9.0 + sp.phase) % 1.0;
      sp.sprite.position.set(
        sp.origin.x + age * 4.8 + Math.sin(age * 6 + sp.seed) * 0.35,
        sp.origin.y + age * 7.2,
        sp.origin.z + age * 1.8 + Math.cos(age * 5 + sp.seed) * 0.35,
      );
      const sc = 0.55 + age * 2.7;
      sp.sprite.scale.set(sc, sc, 1);
      sp.sprite.material.opacity = sstep(0, 0.12, age) * (1 - age) * 0.52;
    }

    for (const b of this.birds) {
      const a = b.phase + t * b.speed;
      b.group.position.set(
        this.villageFocusThree.x + Math.cos(a) * b.radius,
        this.villageFocusThree.y + 24 + b.heightOffset + Math.sin(t * 0.5 + b.phase) * 1.2,
        this.villageFocusThree.z + Math.sin(a) * b.radius,
      );
      b.group.rotation.set(0, -a, -0.22);
      const fl = Math.sin(t * 0.6 + b.phase) > 0.2 ? 0.72 : 0.12;
      const wingAng = Math.sin(t * 9.0 + b.phase * 3.0) * fl + 0.1;
      b.leftWing.rotation.z = wingAng;
      b.rightWing.rotation.z = -wingAng;
    }

    for (const f of this.butterflies) {
      const x = f.cx + Math.sin(t * 0.55 + f.phase) * 2.2 + Math.sin(t * 1.4 + f.phase * 2) * 0.6;
      const z = f.cz + Math.cos(t * 0.45 + f.phase) * 2.2 + Math.cos(t * 1.1 + f.phase) * 0.5;
      const gy = this.sampleThreeGroundY(x, z) ?? this.villageFocusThree.y;
      f.group.position.set(
        x,
        gy + 0.75 + Math.sin(t * 2.3 + f.phase) * 0.32 + Math.sin(t * 5 + f.phase) * 0.08,
        z,
      );
      f.group.rotation.y = t * 0.6 + f.phase;
      const w = 0.25 + Math.sin(t * 24 + f.phase) * 0.92;
      f.w1.rotation.z = w;
      f.w2.rotation.z = -w;
    }

    for (const v of this.villagers) {
      const motion = this.villagerMotion.get(v.instanceId);
      if (!motion) continue;
      const pose = stepVillagerMotion(motion, dt, t, this.villagerNav, {
        timeOfDayHours: this.sunTimeHours,
        routineEnabled: this.illustrativeRoutineEnabled,
      });
      const gy =
        this.sampleThreeGroundY(pose.x, -pose.y) ??
        this.sampleWorldFallbackZ(pose.x, pose.y) ??
        v.group.position.y;
      v.group.position.set(pose.x, gy + pose.bounceM, -pose.y);
      v.group.rotation.y = pose.yawRad;
      v.group.rotation.z = pose.bodyRollRad;
      v.torso.scale.set(pose.breathScaleXZ, pose.breathScaleY, pose.breathScaleXZ);
      v.leftLeg.rotation.x = pose.leftLegRotX;
      v.rightLeg.rotation.x = pose.rightLegRotX;
      v.leftArm.rotation.x = pose.leftArmRotX;
      v.leftArm.rotation.z = pose.leftArmRotZ;
      v.rightArm.rotation.x = pose.rightArmRotX;
      v.rightArm.rotation.z = pose.rightArmRotZ;
      v.headGroup.rotation.y = pose.headYawRad;
      v.headGroup.rotation.x = pose.headPitchRad;
    }

    // Calm, species-specific in-place visual animation for livestock (breathing, grazing dips, tail swish)
    for (const animal of this.livestock) {
      const ph = animal.phase;
      const breath = 1.0 + Math.sin(t * 1.4 + ph) * 0.018;
      animal.bodyMesh.scale.set(breath, 1.0 + (breath - 1.0) * 0.6, 1.0);

      if (animal.species === "cow") {
        // Slow grazing head dip and lazy tail swish
        const grazeCycle = 0.5 + 0.5 * Math.sin(t * 0.28 + ph);
        const dip = Math.pow(grazeCycle, 2.2) * 0.42;
        animal.headPivot.rotation.x = animal.baseHeadPitch + dip + Math.sin(t * 2.2 + ph) * 0.03 * grazeCycle;
        animal.headPivot.rotation.y = Math.sin(t * 0.35 + ph * 1.7) * 0.16 * (1 - grazeCycle * 0.6);
        animal.tailPivot.rotation.z = Math.sin(t * 1.8 + ph) * 0.26;
      } else if (animal.species === "goat") {
        // Alert head turns, nibbling dips, perky tail wag
        const nibble = Math.max(0, Math.sin(t * 0.48 + ph)) * 0.38;
        animal.headPivot.rotation.x = animal.baseHeadPitch + nibble + Math.sin(t * 3.1 + ph) * 0.04;
        animal.headPivot.rotation.y = Math.sin(t * 0.72 + ph * 1.3) * 0.28;
        animal.tailPivot.rotation.z = Math.sin(t * 4.5 + ph) * 0.22;
      } else {
        // Horse: calm breathing, occasional head nod/look-around, slow flowing tail swish
        const graze = Math.max(0, Math.sin(t * 0.22 + ph) - 0.35) * 0.55;
        animal.headPivot.rotation.x = animal.baseHeadPitch + graze + Math.sin(t * 0.8 + ph) * 0.05;
        animal.headPivot.rotation.y = Math.sin(t * 0.4 + ph * 2.1) * 0.22;
        animal.tailPivot.rotation.z = Math.sin(t * 1.4 + ph) * 0.18;
      }
    }

    this.ambientAudio.update(this.camera.position.x, -this.camera.position.z, this.sunTimeHours, t);

    this.skyDome.position.copy(this.camera.position);
    this.updateAdaptiveFog();
    this.composer.render();
  }

  /** Scale distance fog gently with camera altitude/orbit distance so Wide Valley stays clear while keeping soft horizon fade. */
  private updateAdaptiveFog(): void {
    const camDist = this.camera.position.distanceTo(this.controls.target);
    const camAlt = Math.max(0, this.camera.position.y - this.villageFocusThree.y);
    const pullBack = Math.max(camDist, camAlt * 1.45);
    const near = Math.max(130, pullBack * 1.15 + 65);
    const far = Math.max(660, pullBack * 3.2 + 340);
    this.fog.near = near;
    this.fog.far = far;
    this.kit.materials.water.uniforms.uFogNear.value = near;
    this.kit.materials.water.uniforms.uFogFar.value = far;
    this.kit.materials.paddyWater.uniforms.uFogNear.value = near;
    this.kit.materials.paddyWater.uniforms.uFogFar.value = far;
  }

  setViewportSize(widthPx: number, heightPx: number): void {
    const w = Math.max(1, Math.floor(widthPx));
    const h = Math.max(1, Math.floor(heightPx));
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
    this.composer.setSize(w, h);
    const drawBuf = this.renderer.getDrawingBufferSize(new THREE.Vector2());
    this.kuwaharaPass.uniforms.resolution.value.copy(drawBuf);
    this.gradePass.uniforms.resolution.value.copy(drawBuf);
  }

  setPainterlyFilter(enabled: boolean): void {
    this.kuwaharaPass.enabled = enabled;
  }

  setSaturation(saturation: number): void {
    this.gradePass.uniforms.sat.value = THREE.MathUtils.clamp(saturation, 0.6, 2.2);
  }

  setAmbientAudioEnabled(enabled: boolean): void {
    this.ambientAudio.setEnabled(enabled);
  }

  /**
   * Populate or update the painterly 3D scene from read-only WorldScene3D descriptors.
   * Caches static terrain, grass, cottages, trees & paths across clock ticks while updating
   * growing crops, granary stock sacks, and villagers every tick.
   */
  setWorldScene(
    sceneData: WorldScene3D,
    opts: {
      worldId: string;
      chunkSizeM: number;
      activeChunks: Set<string>;
      showMoistureOverlay: boolean;
      showAmbientFlora: boolean;
      verticalExaggeration: number;
      prngSeed: number;
    },
  ): void {
    this.villageFocusThree = worldToThree(
      sceneData.villageFocus[0],
      sceneData.villageFocus[1],
      sceneData.villageFocus[2],
    );

    const focMoist = sceneData.sampleMoisture(sceneData.villageFocus[0], sceneData.villageFocus[1]);
    const bMin = sceneData.worldBounds.min;
    const bMax = sceneData.worldBounds.max;
    const midMoist = sceneData.sampleMoisture(0.5 * (bMin[0] + bMax[0]), 0.5 * (bMin[1] + bMax[1]));
    const uplandMoist = sceneData.sampleMoisture(
      bMin[0] + 0.78 * (bMax[0] - bMin[0]),
      bMin[1] + 0.78 * (bMax[1] - bMin[1]),
    );
    const bucket = (m: number | null) => (m !== null ? Math.round(m * 32) : -1);
    const moistSig = opts.showMoistureOverlay
      ? `m${bucket(focMoist)}_${bucket(midMoist)}_${bucket(uplandMoist)}`
      : "mOff";
    const structSig = [
      opts.worldId,
      [...opts.activeChunks].sort().join(","),
      moistSig,
      opts.showAmbientFlora ? "flora1" : "flora0",
      opts.verticalExaggeration.toFixed(2),
      opts.prngSeed,
      sceneData.stats.terrainTriangles,
      sceneData.placedAssets.buildings
        .filter((b) => b.kind !== "granary")
        .map((b) => `${b.instanceId}:${b.x.toFixed(1)},${b.y.toFixed(1)},${b.wallHeightM}`)
        .join("|"),
      sceneData.placedAssets.rivers.map((r) => `${r.instanceId}:${r.widthM}`).join("|"),
      sceneData.placedAssets.trees.map((t) => `${t.instanceId}:${t.x},${t.y}`).join("|"),
      sceneData.placedAssets.carts.map((c) => `${c.instanceId}:${c.x},${c.y}`).join("|"),
      sceneData.placedAssets.pastures.map((p) => `${p.instanceId}:${p.enclosureStyle}`).join("|"),
      sceneData.placedAssets.fixtures.map((f) => `${f.instanceId}:${f.kind}:${f.x.toFixed(1)},${f.y.toFixed(1)}`).join("|"),
      sceneData.placedAssets.bridges.map((b) => `${b.instanceId}:${b.widthM}:${b.materialKind}`).join("|"),
      sceneData.placedAssets.barriers.map((b) => `${b.instanceId}:${b.kind}`).join("|"),
      sceneData.placedAssets.paths.map((p) => `${p.id}:${p.surface ?? "cobble"}:${p.points.length}`).join("|"),
    ].join("::");

    if (structSig !== this.lastStaticKey) {
      this.lastStaticKey = structSig;
      this.villagerNav = buildNavigationContext(
        sceneData.placedAssets.paths,
        sceneData.placedAssets.buildings,
        sceneData.placedAssets.rivers,
      );
      this.villagerMotion.clear();
      this.rebuildStaticScene(sceneData, opts);
      this.applySunPosition();
    }

    this.rebuildDynamicScene(sceneData);
  }

  private rebuildStaticScene(
    sceneData: WorldScene3D,
    opts: {
      chunkSizeM: number;
      activeChunks: Set<string>;
      showMoistureOverlay: boolean;
      showAmbientFlora: boolean;
      prngSeed: number;
    },
  ): void {
    disposeGroupGeometries(this.staticWorldGroup);
    this.staticWorldGroup.clear();
    this.clearAtmosphere();

    const terrainBundle = buildPainterlyTerrainAndMeadow(sceneData, this.kit, opts);
    this.sampleThreeGroundY = terrainBundle.sampleThreeGroundY;
    this.staticWorldGroup.add(terrainBundle.group);

    // Cobbled village paths
    const cobbleMesh = buildCobbledPathMesh(
      sceneData.placedAssets.paths,
      this.kit,
      this.sampleThreeGroundY,
      opts.prngSeed,
    );
    if (cobbleMesh) this.staticWorldGroup.add(cobbleMesh);

    // Natural lowland river water, horizon continuation, tapered interior ends, banks & reeds
    const riverGroup = buildRiverWaterAndBanks(
      sceneData.placedAssets.rivers,
      this.kit,
      terrainBundle.sampleWorldGroundZ,
      opts.prngSeed,
      terrainBundle.authoredBounds,
      opts.showAmbientFlora,
    );
    this.staticWorldGroup.add(riverGroup);

    // Houses, Schoolhouse & Agricultural Shelters (Granary is placed in dynamicWorldGroup so storage sacks update live)
    const chimneyTops: THREE.Vector3[] = [];
    for (const b of sceneData.placedAssets.buildings) {
      if (b.kind === "granary") continue;
      if (b.kind === "barn" || b.kind === "stable" || b.kind === "animal_shed") {
        this.staticWorldGroup.add(buildAnimalShelterAsset(b, this.kit, this.sampleThreeGroundY));
        continue;
      }
      const built =
        b.kind === "school"
          ? buildSchoolhouseAsset(b, this.kit, this.sampleThreeGroundY)
          : buildCottageAsset(b, this.kit, this.sampleThreeGroundY);
      this.staticWorldGroup.add(built.group);
      if (built.chimneyWorldTop) chimneyTops.push(built.chimneyWorldTop);
    }

    // Authored pasture enclosures (split-rail fences / dry-stone walls + wooden gates)
    for (const pasture of sceneData.placedAssets.pastures) {
      this.staticWorldGroup.add(
        buildPastureEnclosureAsset(pasture, this.kit, this.sampleThreeGroundY),
      );
    }

    // Authored standalone barriers (yard walls, roadside fences)
    for (const barrier of sceneData.placedAssets.barriers) {
      this.staticWorldGroup.add(buildBarrierAsset(barrier, this.kit, this.sampleThreeGroundY));
    }

    // Authored communal & pasture fixtures (stone well, water troughs, haystacks)
    for (const fixture of sceneData.placedAssets.fixtures) {
      this.staticWorldGroup.add(buildFixtureAsset(fixture, this.kit, this.sampleThreeGroundY));
    }

    // Authored wooden / stone river footbridges
    for (const bridge of sceneData.placedAssets.bridges) {
      this.staticWorldGroup.add(buildBridgeAsset(bridge, this.kit, this.sampleThreeGroundY));
    }

    // Authoritative placed trees + optional ambient illustrative trees
    const leafGeoms: THREE.BufferGeometry[] = [];
    const barkGeoms: THREE.BufferGeometry[] = [];
    for (const tr of sceneData.placedAssets.trees) {
      const gy = terrainBundle.sampleWorldGroundZ(tr.x, tr.y) ?? tr.z;
      appendTreeGeometries(tr, leafGeoms, barkGeoms, gy, true);
    }
    if (opts.showAmbientFlora) {
      for (const tr of sceneData.placedAssets.ambientTrees) {
        const gy = terrainBundle.sampleWorldGroundZ(tr.x, tr.y) ?? tr.z;
        const nearFocus =
          Math.hypot(tr.x - sceneData.villageFocus[0], tr.y - sceneData.villageFocus[1]) < 65;
        appendTreeGeometries(tr, leafGeoms, barkGeoms, gy, nearFocus);
      }
    }
    const leafMesh = buildMergedMesh(leafGeoms, this.kit, "leaf");
    if (leafMesh) this.staticWorldGroup.add(leafMesh);
    const barkMesh = buildMergedMesh(barkGeoms, this.kit, "bark");
    if (barkMesh) this.staticWorldGroup.add(barkMesh);

    // Wooden hand carts / equipment
    for (const cart of sceneData.placedAssets.carts) {
      const gz = terrainBundle.sampleWorldGroundZ(cart.x, cart.y) ?? cart.z;
      this.staticWorldGroup.add(buildCartAsset({ ...cart, z: gz }, this.kit));
    }

    this.buildVillageAtmosphere(chimneyTops, opts.prngSeed);
  }

  private rebuildDynamicScene(sceneData: WorldScene3D): void {
    disposeGroupGeometries(this.dynamicWorldGroup);
    this.dynamicWorldGroup.clear();
    this.villagers = [];
    this.villagerById.clear();
    this.livestock = [];
    this.sampleWorldFallbackZ = sceneData.sampleTerrainZ;
    this.ambientAudio.setSceneData(sceneData);

    const sampleWorldZ = (wx: number, wy: number): number =>
      this.sampleThreeGroundY(wx, -wy) ?? sceneData.sampleTerrainZ(wx, wy) ?? 0;

    // Granary with live grain sacks & barrels scaled by food_stock_mass / storage_capacity_mass
    for (const b of sceneData.placedAssets.buildings) {
      if (b.kind !== "granary") continue;
      const built = buildGranaryAsset(b, this.kit, this.sampleThreeGroundY);
      this.dynamicWorldGroup.add(built.group);
    }

    // Cultivated paddy rice & upland cassava fields scaled live by crop_growth_progress & health
    for (const field of sceneData.placedAssets.fields) {
      this.dynamicWorldGroup.add(buildCropFieldAsset(field, this.kit, sampleWorldZ));
    }

    // Villagers scaled by inhabitant_age with persistent locomotion, talking groups & daily rhythm
    const seenIds = new Set<string>();
    const people = sceneData.placedAssets.people;
    const { homeSlots, schoolSlots } = buildTalkGroupSlots(people, this.villagerNav);
    for (let i = 0; i < people.length; i++) {
      const person = people[i];
      seenIds.add(person.instanceId);
      const gz = sampleWorldZ(person.x, person.y);
      const handle = buildPersonAsset({ ...person, z: gz }, this.kit);

      let motion = this.villagerMotion.get(person.instanceId);
      const authoredMoved =
        motion &&
        person.placementKind === "authored" &&
        Math.hypot(motion.anchorX - person.x, motion.anchorY - person.y) > 0.25;
      if (!motion || authoredMoved) {
        motion = createVillagerMotionState(person, handle.hasBasket, this.villagerNav, i, {
          homeTalkSlot: homeSlots.get(person.instanceId) ?? null,
          destTalkSlot: schoolSlots.get(person.instanceId) ?? null,
          timeOfDayHours: this.sunTimeHours,
          routineEnabled: this.illustrativeRoutineEnabled,
        });
        this.villagerMotion.set(person.instanceId, motion);
      } else {
        motion.ageYears = person.ageYears;
        motion.heightScale = person.heightScale;
        motion.hasBasket = handle.hasBasket;
      }

      const liveZ = sampleWorldZ(motion.x, motion.y);
      handle.group.position.set(motion.x, liveZ, -motion.y);
      handle.group.rotation.y = motion.yawRad;

      this.villagers.push(handle);
      this.villagerById.set(person.instanceId, handle);
      this.dynamicWorldGroup.add(handle.group);
    }
    for (const id of this.villagerMotion.keys()) {
      if (!seenIds.has(id)) this.villagerMotion.delete(id);
    }

    // Authoritative livestock (cows, goats, horses) with calm in-place idle animation
    for (const animal of sceneData.placedAssets.livestock) {
      const gz = sampleWorldZ(animal.x, animal.y);
      const handle = buildLivestockAsset({ ...animal, z: gz }, this.kit);
      this.livestock.push(handle);
      this.dynamicWorldGroup.add(handle.group);
    }
  }

  private clearAtmosphere(): void {
    for (const sp of this.smokeParticles) sp.sprite.material.dispose();
    this.smokeParticles = [];
    this.birds = [];
    this.butterflies = [];
    if (this.motes) {
      this.motes.points.geometry.dispose();
      (this.motes.points.material as THREE.Material).dispose();
      this.motes = null;
    }
    disposeGroupGeometries(this.atmosphereGroup);
    this.atmosphereGroup.clear();
  }

  private buildVillageAtmosphere(chimneys: THREE.Vector3[], seed: number): void {
    const rng = createSeededRng(seed ^ 0x13579bdf);
    const R = (a: number, b: number) => a + (b - a) * rng();
    const pick = <T,>(arr: T[]): T => arr[(rng() * arr.length) | 0];

    // Soft rising chimney smoke puffs
    for (const cp of chimneys) {
      for (let i = 0; i < 18; i++) {
        const sp = new THREE.Sprite(
          new THREE.SpriteMaterial({
            map: this.kit.smokeTex,
            color: "#f3f0ea",
            transparent: true,
            depthWrite: false,
            opacity: 0,
          }),
        );
        this.smokeParticles.push({
          sprite: sp,
          origin: cp.clone(),
          phase: i / 18,
          seed: R(0, 9),
        });
        this.atmosphereGroup.add(sp);
      }
    }

    // Sunlit floating motes around village lane
    {
      const N = 200;
      const base = new Float32Array(N * 3);
      for (let i = 0; i < N; i++) {
        const tx = this.villageFocusThree.x + R(-32, 32);
        const tz = this.villageFocusThree.z + R(-48, 48);
        const gy = this.sampleThreeGroundY(tx, tz) ?? this.villageFocusThree.y;
        base.set([tx, gy + R(0.6, 5.8), tz], i * 3);
      }
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(base.slice(), 3));
      const pts = new THREE.Points(
        g,
        new THREE.PointsMaterial({
          size: 0.065,
          map: this.kit.moteTex,
          transparent: true,
          depthWrite: false,
          blending: THREE.AdditiveBlending,
          color: "#fff2a8",
        }),
      );
      this.motes = { points: pts, basePositions: base };
      this.atmosphereGroup.add(pts);
    }

    // Circling bird silhouettes overhead
    {
      const birdMat = new THREE.MeshBasicMaterial({ color: "#3a414d", side: THREE.DoubleSide });
      const makeWing = (side: number) => {
        const g = new THREE.BufferGeometry();
        g.setAttribute(
          "position",
          new THREE.Float32BufferAttribute([0, 0, -0.12, 0, 0, 0.15, side * 0.8, 0, 0.02], 3),
        );
        return new THREE.Mesh(g, birdMat);
      };
      for (let i = 0; i < 6; i++) {
        const grp = new THREE.Group();
        const L = makeWing(-1);
        const Rw = makeWing(1);
        const body = new THREE.Mesh(new THREE.SphereGeometry(0.07, 6, 4).scale(1, 0.8, 2.4), birdMat);
        grp.add(L, Rw, body);
        grp.scale.setScalar(1.75);
        this.birds.push({
          group: grp,
          leftWing: L,
          rightWing: Rw,
          phase: R(0, 6.28),
          radius: R(14, 28),
          speed: R(0.15, 0.25),
          heightOffset: R(-2, 5),
        });
        this.atmosphereGroup.add(grp);
      }
    }

    // Fluttering butterflies above village flowers
    for (let i = 0; i < 8; i++) {
      const bMat = new THREE.MeshBasicMaterial({
        color: pick(["#fff8e6", "#f7e27a", "#ffffff", "#cfe6ff", "#f9c46b"]),
        side: THREE.DoubleSide,
      });
      const grp = new THREE.Group();
      const w1 = new THREE.Mesh(
        new THREE.CircleGeometry(0.075, 8).translate(0.075, 0, 0).rotateX(-Math.PI / 2),
        bMat,
      );
      const w2 = new THREE.Mesh(
        new THREE.CircleGeometry(0.075, 8).translate(-0.075, 0, 0).rotateX(-Math.PI / 2),
        bMat,
      );
      grp.add(w1, w2);
      this.butterflies.push({
        group: grp,
        w1,
        w2,
        phase: R(0, 6.28),
        cx: this.villageFocusThree.x + R(-18, 18),
        cz: this.villageFocusThree.z + R(-28, 28),
      });
      this.atmosphereGroup.add(grp);
    }
  }

  setSunTime(timeOfDayHours: number, seasonProgress: number): void {
    this.sunTimeHours = timeOfDayHours;
    this.seasonProgress = seasonProgress;
    this.applySunPosition();
    for (const motion of this.villagerMotion.values()) {
      syncVillagerToTimeOfDay(
        motion,
        this.sunTimeHours,
        this.illustrativeRoutineEnabled,
        this.villagerNav,
      );
    }
  }

  setIllustrativeRoutine(enabled: boolean): void {
    if (this.illustrativeRoutineEnabled === enabled) return;
    this.illustrativeRoutineEnabled = enabled;
    for (const motion of this.villagerMotion.values()) {
      syncVillagerToTimeOfDay(
        motion,
        this.sunTimeHours,
        this.illustrativeRoutineEnabled,
        this.villagerNav,
      );
    }
  }

  private applySunPosition(): void {
    const dayFrac = THREE.MathUtils.clamp((this.sunTimeHours - 5.0) / 14.0, 0.04, 0.96);
    const sunAz = Math.PI * (0.15 + 0.72 * dayFrac);
    const peakAlt = 1.05 + 0.14 * Math.sin(this.seasonProgress * Math.PI * 2.0);
    const alt = Math.max(0.22, Math.sin(dayFrac * Math.PI) * peakAlt);

    const dir = new THREE.Vector3(
      -Math.cos(sunAz) * Math.cos(alt),
      Math.sin(alt),
      Math.sin(sunAz) * Math.cos(alt) * 0.75 + 0.35,
    ).normalize();
    this.kit.uSunDir.value.copy(dir);

    this.sunLight.target.position.copy(this.villageFocusThree);
    this.sunLight.position.copy(this.villageFocusThree).addScaledVector(dir, 95);
    this.sunLight.target.updateMatrixWorld();

    const noonProximity = 1.0 - THREE.MathUtils.clamp(Math.abs(this.sunTimeHours - 11.5) / 6.8, 0, 1);
    const skyTop = new THREE.Color().setRGB(
      0.12 + 0.14 * (1 - noonProximity),
      0.42 + 0.05 * noonProximity,
      0.74 + 0.08 * noonProximity,
      THREE.SRGBColorSpace,
    );
    const skyMid = new THREE.Color().setRGB(
      0.37 + 0.22 * (1 - noonProximity),
      0.64 + 0.04 * noonProximity,
      0.86 + 0.05 * noonProximity,
      THREE.SRGBColorSpace,
    );
    const skyHor = new THREE.Color().setRGB(
      0.81 + 0.12 * (1 - noonProximity),
      0.88 + 0.03 * noonProximity,
      0.93 - 0.1 * (1 - noonProximity),
      THREE.SRGBColorSpace,
    );
    const sunColor = new THREE.Color().setRGB(
      1.0,
      0.84 + 0.08 * noonProximity,
      0.66 + 0.12 * noonProximity,
      THREE.SRGBColorSpace,
    );

    this.skyDome.material.uniforms.top.value.copy(skyTop);
    this.skyDome.material.uniforms.mid.value.copy(skyMid);
    this.skyDome.material.uniforms.hor.value.copy(skyHor);
    this.kit.materials.water.uniforms.uSkyTop.value.copy(skyTop);
    this.kit.materials.water.uniforms.uSkyMid.value.copy(skyMid);
    this.kit.materials.water.uniforms.uSkyHor.value.copy(skyHor);
    this.kit.materials.water.uniforms.uFogColor.value.copy(skyHor);
    this.kit.materials.paddyWater.uniforms.uSkyMid.value.copy(skyMid);
    this.kit.materials.paddyWater.uniforms.uSkyHor.value.copy(skyHor);
    this.kit.materials.paddyWater.uniforms.uFogColor.value.copy(skyHor);

    this.scene.background = skyHor;
    this.fog.color.copy(skyHor);
    this.hemiLight.color.copy(skyHor);
    this.sunLight.color.copy(sunColor);
    this.sunLight.intensity = 2.1 + 1.0 * noonProximity;
  }

  /** Jump or smoothly tween to a planar world-space CameraPreset3D (Walking eye-level, From Above, etc.). */
  applyCameraPreset(preset: CameraPreset3D, animate = true): void {
    const p1 = worldToThree(preset.position[0], preset.position[1], preset.position[2]);
    const t1 = worldToThree(preset.target[0], preset.target[1], preset.target[2]);
    const groundY = this.sampleThreeGroundY(p1.x, p1.z);
    if (groundY !== null) {
      // Ensure walking eye height hugs the fine painterly terrain height accurately
      const minEye = preset.id.startsWith("walking") || preset.id === "village_square" ? 1.75 : 1.0;
      if (p1.y < groundY + minEye) p1.y = groundY + minEye;
    }

    if (!animate) {
      this.tween = null;
      this.camera.position.copy(p1);
      this.controls.target.copy(t1);
      this.controls.update();
      this.onCameraChange?.();
      return;
    }

    this.tween = {
      t: 0,
      duration: 1.25,
      p0: this.camera.position.clone(),
      t0: this.controls.target.clone(),
      p1,
      t1,
    };
  }

  fitToBounds(bounds: AABB3D, animate = true): void {
    const cx = 0.5 * (bounds.min[0] + bounds.max[0]);
    const cy = 0.5 * (bounds.min[1] + bounds.max[1]);
    const cz = 0.5 * (bounds.min[2] + bounds.max[2]);
    const span = Math.max(48, Math.hypot(bounds.max[0] - bounds.min[0], bounds.max[1] - bounds.min[1]));
    this.applyCameraPreset(
      {
        id: "fit_bounds",
        label: "Fit World",
        position: [cx - span * 0.42, cy - span * 0.55, cz + span * 0.44],
        target: [cx, cy, cz],
      },
      animate,
    );
  }

  focusOnPoint(worldTarget: Vec3, distance = 22): void {
    const t1 = worldToThree(worldTarget[0], worldTarget[1], worldTarget[2]);
    const offset = this.camera.position.clone().sub(this.controls.target);
    if (offset.lengthSq() < 1e-3) offset.set(-0.4, 0.35, 1.0);
    offset.normalize().multiplyScalar(distance);
    const p1 = t1.clone().add(offset);
    const gy = this.sampleThreeGroundY(p1.x, p1.z);
    if (gy !== null && p1.y < gy + 1.4) p1.y = gy + 1.4;

    this.tween = {
      t: 0,
      duration: 0.95,
      p0: this.camera.position.clone(),
      t0: this.controls.target.clone(),
      p1,
      t1,
    };
  }

  /** Return the live world-space label anchor for a moving entity (or null if static/absent). */
  getLiveEntityAnchor(instanceId: string): Vec3 | null {
    const live = this.villagerById.get(instanceId);
    if (!live) return null;
    const h = live.heightScale * 1.78;
    return [live.group.position.x, -live.group.position.z, live.group.position.y + h + 0.55];
  }

  pickAtScreenPoint(
    screenX: number,
    screenY: number,
    viewportW: number,
    viewportH: number,
    pickables: PickableEntity3D[],
  ): PickableEntity3D | null {
    const ndc = new THREE.Vector2(
      (screenX / Math.max(1, viewportW)) * 2 - 1,
      -(screenY / Math.max(1, viewportH)) * 2 + 1,
    );
    const raycaster = new THREE.Raycaster();
    raycaster.setFromCamera(ndc, this.camera);

    const hitPt = new THREE.Vector3();
    const box = new THREE.Box3();
    let bestInhabitant: PickableEntity3D | null = null;
    let bestInhabitantDistSq = Number.POSITIVE_INFINITY;
    let bestSolid: PickableEntity3D | null = null;
    let bestSolidDistSq = Number.POSITIVE_INFINITY;
    let bestGround: PickableEntity3D | null = null;
    let bestGroundDistSq = Number.POSITIVE_INFINITY;

    for (const p of pickables) {
      const live = p.visualKind === "inhabitant" ? this.villagerById.get(p.instanceId) : undefined;
      if (live) {
        const pos = live.group.position;
        const h = live.heightScale * 1.78 + 0.35;
        box.min.set(pos.x - 0.65, pos.y - 0.05, pos.z - 0.65);
        box.max.set(pos.x + 0.65, pos.y + h, pos.z + 0.65);
      } else {
        // Map planar (wx, wy, wz) AABB into Three.js Y-up (wx, wz, -wy)
        box.min.set(p.bounds.min[0], p.bounds.min[2], -p.bounds.max[1]);
        box.max.set(p.bounds.max[0], p.bounds.max[2], -p.bounds.min[1]);
      }
      const res = raycaster.ray.intersectBox(box, hitPt);
      if (res) {
        const dSq = raycaster.ray.origin.distanceToSquared(hitPt);
        if (p.visualKind === "inhabitant") {
          if (dSq < bestInhabitantDistSq) {
            bestInhabitantDistSq = dSq;
            bestInhabitant = p;
          }
        } else if (p.visualKind === "field" || p.visualKind === "river") {
          if (dSq < bestGroundDistSq) {
            bestGroundDistSq = dSq;
            bestGround = p;
          }
        } else if (dSq < bestSolidDistSq) {
          bestSolidDistSq = dSq;
          bestSolid = p;
        }
      }
    }

    // Ground-area containers (fields, rivers) never occlude a person standing inside them;
    // solid structures (houses, school, granary) still occlude people behind them.
    if (bestInhabitant && (!bestSolid || bestInhabitantDistSq <= bestSolidDistSq + 1.0)) {
      return bestInhabitant;
    }
    if (bestSolid) return bestSolid;
    return bestGround;
  }

  projectAnchors(
    pickables: PickableEntity3D[],
    viewportW: number,
    viewportH: number,
  ): Array<{ entity: PickableEntity3D; x: number; y: number; depth: number }> {
    this.camera.updateMatrixWorld();
    const v = new THREE.Vector3();
    const out: Array<{ entity: PickableEntity3D; x: number; y: number; depth: number }> = [];
    for (const p of pickables) {
      const live = p.visualKind === "inhabitant" ? this.villagerById.get(p.instanceId) : undefined;
      if (live) {
        const pos = live.group.position;
        v.set(pos.x, pos.y + live.heightScale * 1.78 + 0.55, pos.z);
      } else {
        v.set(p.labelAnchor[0], p.labelAnchor[2], -p.labelAnchor[1]);
      }
      v.project(this.camera);
      if (v.z >= -1 && v.z <= 1 && Math.abs(v.x) <= 1.15 && Math.abs(v.y) <= 1.15) {
        out.push({
          entity: p,
          x: (v.x * 0.5 + 0.5) * viewportW,
          y: (0.5 - v.y * 0.5) * viewportH,
          depth: v.z,
        });
      }
    }
    out.sort((a, b) => b.depth - a.depth);
    return out;
  }

  dispose(): void {
    this.disposed = true;
    this.ambientAudio.dispose();
    window.removeEventListener("keydown", this.onKeyDownBound);
    window.removeEventListener("keyup", this.onKeyUpBound);
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.controls.dispose();
    this.clearAtmosphere();
    disposeGroupGeometries(this.staticWorldGroup);
    disposeGroupGeometries(this.dynamicWorldGroup);
    for (const c of this.clouds) c.sprite.material.dispose();
    this.skyDome.geometry.dispose();
    this.skyDome.material.dispose();
    this.kit.dispose();
    this.composer.dispose();
    this.renderer.dispose();
  }
}
