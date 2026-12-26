// Pill motion curve derived from the installed cinetic-studio skill (scripts/stage.py: track()).
// Phases: anticipation squash -> velocity-driven stretch/squeeze -> fast 70% / slow 30% travel -> landing rebound.

type Key = readonly [t: number, value: number, velocityPerUnit: number];

// Matches the curve computed and verified with cinetic-studio's stage.track() in Python.
const TRACK_KEYS: readonly Key[] = [
  [0.00, 0.000, 0.0],
  [0.13, -0.014, 0.0], // bottom of anticipation (slight pull back while pressed)
  [0.25, 0.340, 4.6], // fast launch after release
  [0.40, 0.740, 1.9], // front 70% travels fast (~38% of duration for 70% of distance)
  [0.58, 0.970, 0.45], // slow tail for remaining 30%
  [0.72, 1.022, 0.0], // rebound overshoot (~2.2%)
  [0.86, 0.998, 0.0], // settle back from overshoot
  [1.00, 1.000, 0.0], // exact rest, zero velocity
];

function phase(t: number, a: number, b: number): number {
  if (b <= a) return t >= b ? 1 : 0;
  return Math.min(1, Math.max(0, (t - a) / (b - a)));
}

// Ported 1:1 from cinetic-studio/scripts/stage.py track() (cubic Hermite in time).
export function track(t: number, keys: readonly Key[] = TRACK_KEYS): number {
  if (!keys.length) return 0;
  if (t < keys[0][0]) return keys[0][1];
  for (let i = 0; i < keys.length - 1; i++) {
    const [a, x, dx] = keys[i];
    const [b, y, dy] = keys[i + 1];
    if (t <= b) {
      const s = phase(t, a, b);
      return x + (y - x) * s * s * (3 - 2 * s) + (b - a) * s * (1 - s) * ((1 - s) * dx - s * dy);
    }
  }
  return keys[keys.length - 1][1];
}

function velocityAt(u: number): number {
  const eps = 1e-4;
  if (u <= 0) return 0;
  if (u >= 1) return 0;
  return (track(Math.min(1, u + eps)) - track(Math.max(0, u - eps))) / (Math.min(1, u + eps) - Math.max(0, u - eps));
}

// Peak forward travel speed along normalized u (used to normalize deformation intensity).
const PEAK_SPEED = (() => {
  let peak = 1;
  for (let i = 1; i <= 400; i++) {
    const u = (i / 400) * 0.58;
    if (u <= 0.13) continue;
    peak = Math.max(peak, velocityAt(u));
  }
  return peak;
})();

function clamp01(x: number): number {
  return Math.min(1, Math.max(0, x));
}

export function smoothstep(x: number): number {
  const c = clamp01(x);
  return c * c * (3 - 2 * c);
}

export interface PillSample {
  progress: number;
  scaleX: number;
  scaleY: number;
}

/**
 * Sample pill position progress and squash/stretch scales at normalized time u in [0,1].
 * axis = dominant travel axis: 'y' for vertical nav (stretches height, squeezes width),
 * 'x' for horizontal nav/segments (stretches width, squeezes height).
 */
export function samplePillMotion(u: number, axis: 'x' | 'y'): PillSample {
  if (u <= 0) return { progress: 0, scaleX: 1, scaleY: 1 };
  if (u >= 1) return { progress: 1, scaleX: 1, scaleY: 1 };

  const progress = track(u);
  const speedNorm = Math.max(0, velocityAt(u)) / PEAK_SPEED;

  // Anticipation compression pulse before takeoff (0 at rest, peak ~u=0.07, 0 at launch).
  const ant = u < 0.14 ? Math.pow(Math.sin(Math.PI * clamp01(u / 0.14)), 1.2) * 0.18 : 0;
  // Soft landing compression near the rebound turnaround (~u=0.75).
  const landDelta = Math.abs(u - 0.75) / 0.07;
  const land = landDelta < 1 ? 0.065 * (1 - landDelta) : 0;

  // Higher speed -> stronger deformation along the travel direction.
  const along = 1 + 0.21 * speedNorm - ant - land;
  const perp = 1 / Math.pow(along, 0.6);

  return axis === 'y'
    ? { progress, scaleX: perp, scaleY: along }
    : { progress, scaleX: along, scaleY: perp };
}

export function parseDurationMs(raw: string, fallback = 600): number {
  const value = raw.trim();
  const num = Number.parseFloat(value);
  if (!Number.isFinite(num) || num <= 0) return fallback;
  if (value.endsWith('ms')) return num;
  if (value.endsWith('s')) return num * 1000;
  return num;
}
