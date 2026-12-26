import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'vite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const server = await createServer({ root, server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
const { samplePillMotion, track, parseDurationMs } = await server.ssrLoadModule('/src/pill-motion.ts');

test.after(() => server.close());

test('pill track starts at rest and lands exactly on target with zero velocity', () => {
  assert.equal(track(0), 0);
  assert.equal(track(1), 1);
  assert.equal(samplePillMotion(0, 'y').progress, 0);
  assert.equal(samplePillMotion(1, 'y').progress, 1);
  const start = samplePillMotion(0, 'x');
  assert.equal(start.scaleX, 1);
  assert.equal(start.scaleY, 1);
  const rest = samplePillMotion(1, 'x');
  assert.equal(rest.scaleX, 1);
  assert.equal(rest.scaleY, 1);
});

test('front 70% of distance completes fast and last 30% takes the slow tail', () => {
  let t70 = 0;
  for (let i = 1; i <= 1000; i++) {
    const u = i / 1000;
    if (track(u) >= 0.7) { t70 = u; break; }
  }
  assert.ok(t70 < 0.42, `expected 70% distance before 42% time, got ${t70}`);
  assert.ok(t70 > 0.2, `front should not be an instant jump, got ${t70}`);
});

test('anticipation compresses before launch and velocity drives stretch along travel axis', () => {
  // Anticipation squash: height compressed, width widened for vertical pill
  const ant = samplePillMotion(0.07, 'y');
  assert.ok(ant.scaleY < 0.86, `expected anticipation squash, got scaleY=${ant.scaleY}`);
  assert.ok(ant.scaleX > 1.06, `expected counter-width expansion, got scaleX=${ant.scaleX}`);

  // Fast moment vs slow tail moment: faster velocity produces larger along-axis stretch
  const fast = samplePillMotion(0.24, 'y');
  const slow = samplePillMotion(0.55, 'y');
  assert.ok(fast.scaleY > slow.scaleY, `fast scaleY ${fast.scaleY} should exceed slow scaleY ${slow.scaleY}`);
  assert.ok(fast.scaleY > 1.16);

  // Horizontal axis mirrors: stretch width along horizontal travel
  const hFast = samplePillMotion(0.24, 'x');
  assert.ok(hFast.scaleX > 1.16 && hFast.scaleY < 1);
});

test('rebound overshoots slightly then settles cleanly to 1', () => {
  const peak = samplePillMotion(0.72, 'y');
  assert.ok(peak.progress > 1.015 && peak.progress < 1.04, `expected small overshoot, got ${peak.progress}`);
  const settle = samplePillMotion(0.86, 'y');
  assert.ok(settle.progress < 1 && settle.progress > 0.99);
  const end = samplePillMotion(1, 'y');
  assert.equal(end.progress, 1);
  assert.equal(end.scaleX, 1);
  assert.equal(end.scaleY, 1);
});

test('parseDurationMs handles minified seconds and millisecond units', () => {
  assert.equal(parseDurationMs('.6s'), 600);
  assert.equal(parseDurationMs('600ms'), 600);
  assert.equal(parseDurationMs('0.45s'), 450);
  assert.equal(parseDurationMs(''), 600);
});
