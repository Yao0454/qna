import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const vite = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)), configFile: false,
  optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true, watch: null, hmr: false },
});
after(() => vite.close());
const { greetingPool, pickGreeting, timeGreeting } = await vite.ssrLoadModule('/src/greetings.ts');

test('generic greetings omit name and cover varied patterns', () => {
  const pool = greetingPool('', new Date(2026, 11, 26, 14));
  assert.ok(pool.length >= 6);
  assert.ok(pool.includes('有什么可以帮你？'));
  assert.ok(pool.every(text => text.length > 2 && !text.includes('undefined')));
  assert.equal(timeGreeting(new Date(2026, 11, 26, 14)), '下午好');
  assert.equal(timeGreeting(new Date(2026, 11, 26, 7)), '早上好');
  assert.equal(timeGreeting(new Date(2026, 11, 26, 23)), '夜深了');
});

test('personalized greetings include trimmed name and respect the example format', () => {
  const pool = greetingPool('  阿辰  ', new Date(2026, 11, 26, 15));
  assert.ok(pool.length >= 5);
  assert.ok(pool.some(text => text.includes('今天想问什么，阿辰？')));
  assert.ok(pool.includes('今天想问什么？阿辰。'));
  assert.ok(pool.every(text => text.includes('阿辰') && !text.includes('  ')));
});

test('pickGreeting is deterministic per seed and varies across adjacent seeds', () => {
  const a = pickGreeting('Chan', 10, new Date(2026, 11, 26, 15));
  assert.equal(a, pickGreeting('Chan', 10, new Date(2026, 11, 26, 15)));
  assert.notEqual(a, pickGreeting('Chan', 11, new Date(2026, 11, 26, 15)));
  assert.equal(pickGreeting('  ', 3), pickGreeting('', 3));
});
