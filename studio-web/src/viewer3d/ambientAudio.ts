/**
 * Peaceful, opt-in Web Audio API ambient soundscape for the painterly 3D village viewer.
 *
 * Strictly world-truthful (ADR-006):
 *  - River sound scales by camera distance to authored surface_water polylines (silent if none).
 *  - Breeze & rustling vegetation gently swell with slow LFO modulation.
 *  - Daytime birdsong plays sparsely during daylight hours and quiets at dusk/night.
 *  - Distant livestock cues (cow/goat/horse) only trigger when those livestock entities exist
 *    in the world, attenuated by distance to the nearest animal.
 */

import type { LivestockSpeciesKind, WorldScene3D } from "./sceneBuilder";

export interface AmbientAudioSnapshot {
  riverPoints: Array<[number, number]>;
  livestock: Array<{ species: LivestockSpeciesKind; x: number; y: number }>;
}

export class VillageAmbientAudio {
  private ctx: AudioContext | null = null;
  private masterGain: GainNode | null = null;
  private riverGain: GainNode | null = null;
  private windGain: GainNode | null = null;
  private windFilter: BiquadFilterNode | null = null;
  private enabled = false;
  private disposed = false;

  private snapshot: AmbientAudioSnapshot = { riverPoints: [], livestock: [] };
  private nextBirdMs = 0;
  private nextAnimalMs = 0;

  isEnabled(): boolean {
    return this.enabled;
  }

  setSceneData(scene: WorldScene3D): void {
    const riverPoints: Array<[number, number]> = [];
    for (const r of scene.placedAssets.rivers) {
      for (const pt of r.points) riverPoints.push([pt[0], pt[1]]);
    }
    const livestock = scene.placedAssets.livestock.map((a) => ({
      species: a.species,
      x: a.x,
      y: a.y,
    }));
    this.snapshot = { riverPoints, livestock };
  }

  setEnabled(on: boolean): void {
    if (this.disposed) return;
    this.enabled = on;
    if (on) {
      this.ensureContext();
      if (this.ctx && this.ctx.state === "suspended") {
        void this.ctx.resume();
      }
      if (this.masterGain && this.ctx) {
        this.masterGain.gain.setTargetAtTime(0.32, this.ctx.currentTime, 0.35);
      }
      const now = performance.now();
      this.nextBirdMs = now + 2200 + Math.random() * 4500;
      this.nextAnimalMs = now + 5000 + Math.random() * 8000;
    } else if (this.masterGain && this.ctx) {
      this.masterGain.gain.setTargetAtTime(0.0, this.ctx.currentTime, 0.25);
    }
  }

  private ensureContext(): void {
    if (this.ctx || typeof window === "undefined") return;
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;

    const ctx = new AudioCtx();
    this.ctx = ctx;

    const master = ctx.createGain();
    master.gain.value = 0.0;
    master.connect(ctx.destination);
    this.masterGain = master;

    // Shared 4-second soft pink/brown noise buffer for river & wind
    const sampleRate = ctx.sampleRate;
    const length = sampleRate * 4;
    const buffer = ctx.createBuffer(1, length, sampleRate);
    const data = buffer.getChannelData(0);
    let b0 = 0;
    let b1 = 0;
    let b2 = 0;
    for (let i = 0; i < length; i++) {
      const white = Math.random() * 2 - 1;
      b0 = 0.997 * b0 + white * 0.029;
      b1 = 0.985 * b1 + white * 0.032;
      b2 = 0.95 * b2 + white * 0.048;
      data[i] = (b0 + b1 + b2 + white * 0.015) * 0.55;
    }

    // 1. River water layer (soft filtered babble)
    const riverSrc = ctx.createBufferSource();
    riverSrc.buffer = buffer;
    riverSrc.loop = true;
    const riverFilter = ctx.createBiquadFilter();
    riverFilter.type = "bandpass";
    riverFilter.frequency.value = 540;
    riverFilter.Q.value = 0.7;
    const riverGain = ctx.createGain();
    riverGain.gain.value = 0.0;
    riverSrc.connect(riverFilter);
    riverFilter.connect(riverGain);
    riverGain.connect(master);
    riverSrc.start();
    this.riverGain = riverGain;

    // 2. Gentle breeze & rustling leaves layer
    const windSrc = ctx.createBufferSource();
    windSrc.buffer = buffer;
    windSrc.loop = true;
    const windFilter = ctx.createBiquadFilter();
    windFilter.type = "bandpass";
    windFilter.frequency.value = 340;
    windFilter.Q.value = 1.4;
    const windGain = ctx.createGain();
    windGain.gain.value = 0.14;
    windSrc.connect(windFilter);
    windFilter.connect(windGain);
    windGain.connect(master);
    windSrc.start();
    this.windFilter = windFilter;
    this.windGain = windGain;
  }

  /** Update spatial attenuation and trigger sparse daytime birdsong / distant livestock cues. */
  update(cameraWorldX: number, cameraWorldY: number, timeOfDayHours: number, elapsedS: number): void {
    if (!this.enabled || !this.ctx || !this.masterGain || this.disposed) return;

    const nowAudio = this.ctx.currentTime;

    // River proximity gain (smooth falloff over ~85 m)
    if (this.riverGain) {
      let minRiverDist = Number.POSITIVE_INFINITY;
      for (const [rx, ry] of this.snapshot.riverPoints) {
        const d = Math.hypot(cameraWorldX - rx, cameraWorldY - ry);
        if (d < minRiverDist) minRiverDist = d;
      }
      const riverLevel =
        minRiverDist < 85 ? Math.pow(Math.max(0, 1 - minRiverDist / 85), 1.8) * 0.42 : 0.0;
      this.riverGain.gain.setTargetAtTime(riverLevel, nowAudio, 0.25);
    }

    // Gentle breeze swell
    if (this.windFilter && this.windGain) {
      const swell = 0.5 + 0.5 * Math.sin(elapsedS * 0.22);
      this.windFilter.frequency.setTargetAtTime(280 + swell * 240, nowAudio, 0.3);
      this.windGain.gain.setTargetAtTime(0.09 + swell * 0.1, nowAudio, 0.3);
    }

    const nowMs = performance.now();

    // Sparse, peaceful daytime birdsong
    const isDaytime = timeOfDayHours >= 6.0 && timeOfDayHours <= 18.5;
    if (isDaytime && nowMs >= this.nextBirdMs) {
      this.nextBirdMs = nowMs + 5200 + Math.random() * 8500;
      this.playSoftBirdChirp();
    }

    // Occasional distant livestock cue (only if livestock exist in world state)
    if (this.snapshot.livestock.length > 0 && nowMs >= this.nextAnimalMs) {
      this.nextAnimalMs = nowMs + 11000 + Math.random() * 14000;
      const pick =
        this.snapshot.livestock[Math.floor(Math.random() * this.snapshot.livestock.length)];
      const dist = Math.hypot(cameraWorldX - pick.x, cameraWorldY - pick.y);
      if (dist < 110) {
        const atten = Math.pow(Math.max(0, 1 - dist / 110), 1.5);
        this.playDistantLivestockCue(pick.species, atten);
      }
    }
  }

  private playSoftBirdChirp(): void {
    if (!this.ctx || !this.masterGain) return;
    const ctx = this.ctx;
    const t0 = ctx.currentTime + 0.02;
    const baseFreq = 2200 + Math.random() * 1200;
    const notes = Math.random() < 0.5 ? 2 : 3;

    for (let i = 0; i < notes; i++) {
      const start = t0 + i * 0.15;
      const dur = 0.09 + Math.random() * 0.05;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      const fStart = baseFreq * (i % 2 === 0 ? 1.0 : 1.18);
      osc.frequency.setValueAtTime(fStart, start);
      osc.frequency.exponentialRampToValueAtTime(fStart * (0.9 + Math.random() * 0.25), start + dur);

      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(0.045, start + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + dur);

      osc.connect(gain);
      gain.connect(this.masterGain);
      osc.start(start);
      osc.stop(start + dur + 0.02);
    }
  }

  private playDistantLivestockCue(species: LivestockSpeciesKind, atten: number): void {
    if (!this.ctx || !this.masterGain || atten < 0.02) return;
    const ctx = this.ctx;
    const t0 = ctx.currentTime + 0.02;
    const osc = ctx.createOscillator();
    const filter = ctx.createBiquadFilter();
    const gain = ctx.createGain();

    filter.type = "lowpass";
    let dur = 0.7;

    if (species === "cow") {
      // Soft, warm distant lowing
      osc.type = "sawtooth";
      osc.frequency.setValueAtTime(118 + Math.random() * 14, t0);
      osc.frequency.linearRampToValueAtTime(102, t0 + 0.9);
      filter.frequency.value = 340;
      dur = 0.95;
    } else if (species === "goat") {
      // Brief soft bleat
      osc.type = "triangle";
      osc.frequency.setValueAtTime(340 + Math.random() * 45, t0);
      osc.frequency.linearRampToValueAtTime(295, t0 + 0.38);
      filter.frequency.value = 680;
      dur = 0.4;
    } else {
      // Soft calm horse whinny/snort
      osc.type = "triangle";
      osc.frequency.setValueAtTime(420 + Math.random() * 50, t0);
      osc.frequency.exponentialRampToValueAtTime(240, t0 + 0.45);
      filter.frequency.value = 820;
      dur = 0.48;
    }

    const peak = Math.min(0.07, 0.065 * atten);
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.exponentialRampToValueAtTime(peak, t0 + 0.08);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);

    osc.connect(filter);
    filter.connect(gain);
    gain.connect(this.masterGain);
    osc.start(t0);
    osc.stop(t0 + dur + 0.03);
  }

  dispose(): void {
    this.disposed = true;
    this.enabled = false;
    if (this.ctx) {
      void this.ctx.close();
      this.ctx = null;
    }
    this.masterGain = null;
    this.riverGain = null;
    this.windGain = null;
    this.windFilter = null;
  }
}
