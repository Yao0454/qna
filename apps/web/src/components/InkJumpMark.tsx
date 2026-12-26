import { useEffect, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { MessageCircleQuestion } from 'lucide-react';
import spriteUrl from '../assets/cinetic-ink-splash.webp';
import './mark-motion.css';

// Math and keyframes adapted from Cinetic's Python example `examples/jump/spring.py`
// (MIT, Leonxlnx/cinetic). `arcValue` is the cubic Hermite keyframe interpolator
// with per-key velocities used by spring.py's `arc()`.
type Key = readonly [number, number, number?];

function arcValue(f: number, keys: readonly Key[]): number {
  if (f <= keys[0][0]) return keys[0][1];
  for (let i = 0; i < keys.length - 1; i++) {
    const [a, v, vi = 0] = keys[i];
    const [b, w, wi = 0] = keys[i + 1];
    if (f <= b) {
      const span = b - a;
      const begin = span * vi;
      const end = span * wi;
      const t = (f - a) / span;
      return v + t * (begin + t * (3 * (w - v) - end - 2 * begin + t * (2 * (v - w) + end + begin)));
    }
  }
  return keys[keys.length - 1][1];
}

const clamp01 = (x: number) => Math.max(0, Math.min(1, x));
const fast = (x: number, power = 4) => 1 - Math.pow(1 - clamp01(x), power);
const smooth = (x: number) => { const y = clamp01(x); return y * y * (3 - 2 * y); };

// Trimmed from spring.py `pose()` y and stretch curves (60 Hz frame units).
const Y_KEYS: readonly Key[] = [
  [72, 540], [82, 573], [88, 437, -22], [101, 312], [122, 687, 42], [126, 744],
  [134, 553, -31], [153, 382, -4.4], [175, 356], [192, 415, 5], [210, 501, 6],
  [224.9, 653, 24], [228, 675], [244, 514], [264, 540], [289, 535],
];
const STRETCH_KEYS: readonly Key[] = [
  [72, 1], [82, 0.66], [87, 1.13], [100, 1], [119, 1.09], [125, 0.55], [133, 1.24],
  [160, 1], [207, 1], [222, 1.19], [227, 0.64], [239, 1.075], [260, 1],
];
const ROT_KEYS: readonly Key[] = [
  [83, 0], [96, -9], [115, 7], [123, 0], [130, -8], [144, -22], [172, -9], [197, 8], [224, 0], [238, -3.2], [266, 0],
];

const F_START = 72;
const F_END = 289;
const F_IMPACT = 225;
const POSE_MS = 1750;
const IMPACT_MS = (F_IMPACT - F_START) / (F_END - F_START) * POSE_MS;
const SPRITE_MS = 1350;
const TOTAL_MS = IMPACT_MS + SPRITE_MS;

const COLS = 7;
const CW = 240;
const CH = 168;
const CANVAS_W = 240;
const CANVAS_H = 176;
const CX = CANVAS_W / 2;
const CY = CANVAS_H / 2;
const GROUND_Y = CY + 21;
const PUDDLE_Y = CY + 30;

// Each visit and each click plays a motion different from the one before it.
// Presets with CSS-only motion come from the Cinetic effects toolbox:
// slice = Moving bands, focus = Focus, stamp = Passing images, ripple = Light on contact.
const MOTIONS = ['ink', 'slice', 'focus', 'stamp', 'ripple', 'tiles', 'spin', 'drop', 'split'] as const;
type MarkMotion = typeof MOTIONS[number];
type CssMotion = Exclude<MarkMotion, 'ink'>;
const MOTION_KEY = 'qna-mark-motion';
const BANDS = 5;
const TILE_ROWS = 4;
const TILE_COLS = 4;

function lastMotion(): MarkMotion | null {
  try {
    const value = localStorage.getItem(MOTION_KEY);
    return (MOTIONS as readonly string[]).includes(value ?? '') ? value as MarkMotion : null;
  } catch {
    return null;
  }
}

function pickMotion(exclude: MarkMotion | null): MarkMotion {
  const pool = MOTIONS.filter(motion => motion !== exclude);
  return pool[Math.floor(Math.random() * pool.length)];
}

function cssPreset(motion: CssMotion) {
  const icon = <MessageCircleQuestion size={38} strokeWidth={2.4} />;
  if (motion === 'slice') {
    return Array.from({ length: BANDS }, (_, i) => <span key={i} className="mark-band"
      style={{ '--i': i, '--d': i % 2 ? -1 : 1 } as CSSProperties}>{icon}</span>);
  }
  if (motion === 'tiles') {
    return Array.from({ length: TILE_ROWS * TILE_COLS }, (_, n) => {
      const r = Math.floor(n / TILE_COLS);
      const c = n % TILE_COLS;
      return <span key={n} className="mark-tile" style={{ '--r': r, '--c': c } as CSSProperties}>{icon}</span>;
    });
  }
  if (motion === 'split') {
    return <>
      <span className="mark-half mark-left" style={{ '--d': -1 } as CSSProperties}>{icon}</span>
      <span className="mark-half mark-right" style={{ '--d': 1 } as CSSProperties}>{icon}</span>
    </>;
  }
  if (motion === 'stamp') {
    return <>
      {[0, 1, 2].map(i => <span key={i} className="mark-ghost" style={{ '--i': i } as CSSProperties}>{icon}</span>)}
      <span className="mark-main">{icon}</span>
    </>;
  }
  if (motion === 'ripple') {
    return <>
      <span className="mark-ring" />
      <span className="mark-ring mark-ring-2" />
      <span className="mark-main">{icon}</span>
    </>;
  }
  if (motion === 'drop') {
    return <>
      <span className="mark-shadow" />
      <span className="mark-main">{icon}</span>
    </>;
  }
  return <span className="mark-main">{icon}</span>;
}

export default function InkJumpMark({ replayKey }: { replayKey?: number }) {
  const [play, setPlay] = useState<{ motion: MarkMotion; nonce: number }>(() => {
    const last = lastMotion();
    // First visit always opens with the ink splash; later visits draw from the rest.
    return { motion: last === null ? 'ink' : pickMotion(last), nonce: 0 };
  });
  const buttonRef = useRef<HTMLButtonElement>(null);
  const iconRef = useRef<HTMLSpanElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const imageRef = useRef<HTMLImageElement | null>(null);
  const rafRef = useRef(0);

  function drawPose(elapsed: number) {
    const icon = iconRef.current;
    const canvas = canvasRef.current;
    if (!icon || !canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== CANVAS_W * ratio) {
      canvas.width = CANVAS_W * ratio;
      canvas.height = CANVAS_H * ratio;
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, CANVAS_W, CANVAS_H);

    const btn = buttonRef.current;
    if (elapsed >= TOTAL_MS) {
      // Clean rest state: bare icon, no residual ink on the canvas.
      icon.style.transform = '';
      if (btn) delete btn.dataset.animating;
      return;
    }
    if (btn) btn.dataset.animating = 'true';

    if (elapsed >= POSE_MS) {
      icon.style.transform = 'translate3d(0, 0px, 0) scale(1, 1) rotate(0deg)';
    } else {
      const f = F_START + (F_END - F_START) * clamp01(elapsed / POSE_MS);
      const dy = (arcValue(f, Y_KEYS) - 540) * 0.095;
      const sy = arcValue(f, STRETCH_KEYS);
      const sx = 1 / Math.pow(sy, 0.35);
      const deg = arcValue(f, ROT_KEYS) * 0.22;
      icon.style.transform = `translate3d(0, ${dy.toFixed(2)}px, 0) scale(${sx.toFixed(3)}, ${sy.toFixed(3)}) rotate(${deg.toFixed(2)}deg)`;
    }

    // Springboard underline (bends under the mark, releases on impact).
    const fadeLine = 1 - smooth((elapsed - 1320) / 380);
    if (fadeLine > 0.001 && elapsed < 1700) {
      const grow = fast(elapsed / 150, 3);
      const half = 27 * grow;
      let bend = 0;
      if (elapsed < IMPACT_MS) {
        const f = F_START + (F_END - F_START) * clamp01(elapsed / POSE_MS);
        bend = Math.max(-5, Math.min(9, (arcValue(f, Y_KEYS) - 540) * 0.055));
      } else {
        bend = -5 * Math.sin(((elapsed - IMPACT_MS) / 160) * Math.PI);
      }
      ctx.save();
      ctx.globalAlpha = 0.85 * fadeLine;
      ctx.strokeStyle = '#c85536';
      ctx.lineWidth = 2.4;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(CX - half, GROUND_Y);
      ctx.quadraticCurveTo(CX, GROUND_Y + 2 * bend, CX + half, GROUND_Y);
      ctx.stroke();
      ctx.restore();
    }

    // Impact: Python-rendered ink bloom sprite + dry out-flying ticks.
    const inkElapsed = elapsed - IMPACT_MS;
    if (inkElapsed >= 0) {
      const u = clamp01(inkElapsed / SPRITE_MS);
      const index = Math.min(27, Math.floor(u * 28));
      const col = index % COLS;
      const row = Math.floor(index / COLS);
      const alpha = (inkElapsed < 120 ? fast(inkElapsed / 120, 2) : 1) *
        (u < 0.45 ? 1 : 1 - smooth((u - 0.45) / 0.55));

      // Draw as a flatter ground-plane puddle below the icon's feet rather than
      // a vertical sheet centered behind it, so the mark never sinks into ink.
      const drawScale = 0.88;
      const flatten = 0.56;
      const drawW = CW * drawScale;
      const drawH = CH * drawScale * flatten;
      const dx = CX - 120 * drawScale;
      const dy = PUDDLE_Y - 96 * drawScale * flatten;
      const img = imageRef.current;
      if (img && img.complete && img.naturalWidth > 0) {
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.drawImage(img, col * CW, row * CH, CW, CH, dx, dy, drawW, drawH);
        ctx.restore();
      }

      // Dry outward ticks on contact, adapted from spring.py `ground()`.
      if (inkElapsed < 240) {
        const v = inkElapsed / 240;
        const q = fast(v, 1);
        ctx.save();
        for (const side of [-1, 1]) {
          for (let i = 0; i < 4; i++) {
            const width = 1.9 * (4 - i) * (1 - v);
            if (width < 0.2) continue;
            const h = (5 + 9 * i) * q - 11 * v * v;
            const a = 22 + 14 * q;
            const b = a + 7 * Math.sqrt(Math.max(0, Math.sin(v * Math.PI)));
            ctx.strokeStyle = i === 1 ? '#c97a24' : '#d9653b';
            ctx.lineWidth = width;
            ctx.lineCap = 'round';
            ctx.beginPath();
            ctx.moveTo(CX + a * side, GROUND_Y - h);
            ctx.lineTo(CX + b * side, GROUND_Y - h - 2.4 * i);
            ctx.stroke();
          }
        }
        ctx.restore();
      }
    }
  }

  function start() {
    cancelAnimationFrame(rafRef.current);
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
      drawPose(TOTAL_MS + 1);
      return;
    }
    const t0 = performance.now();
    const tick = (now: number) => {
      const elapsed = now - t0;
      drawPose(elapsed);
      if (elapsed < TOTAL_MS) rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  }

  useEffect(() => {
    const img = new Image();
    img.src = spriteUrl;
    imageRef.current = img;
  }, []);

  useEffect(() => {
    try { localStorage.setItem(MOTION_KEY, play.motion); } catch { /* 存储失败时不影响动画 */ }
    if (play.motion === 'ink') {
      start();
    } else if (buttonRef.current) {
      delete buttonRef.current.dataset.animating;
    }
    return () => cancelAnimationFrame(rafRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [play]);

  function replay() {
    setPlay(prev => ({ motion: pickMotion(prev.motion), nonce: prev.nonce + 1 }));
  }

  const seenReplayKey = useRef(replayKey);
  useEffect(() => {
    if (seenReplayKey.current === replayKey) return;
    seenReplayKey.current = replayKey;
    replay();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [replayKey]);

  return <button ref={buttonRef} type="button" className="ink-mark" title="换一种动画" aria-label="品牌图标：点击播放动画" onClick={replay}>
    {play.motion === 'ink' ? <>
      <canvas ref={canvasRef} className="ink-mark-canvas" style={{ width: CANVAS_W, height: CANVAS_H }} aria-hidden="true" />
      <span ref={iconRef} className="ink-mark-bounce" aria-hidden="true">
        <MessageCircleQuestion size={38} strokeWidth={2.4} />
      </span>
    </> : <span key={play.nonce} className={`mark-fx mark-${play.motion}`} aria-hidden="true">
      {cssPreset(play.motion)}
    </span>}
  </button>;
}
