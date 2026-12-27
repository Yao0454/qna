import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const vite = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)),
  configFile: false,
  optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, watch: null, hmr: false },
});
after(() => vite.close());

const v = await vite.ssrLoadModule('/src/voice.ts');
const { assistantRequest } = await vite.ssrLoadModule('/src/local-chat.ts');

test('voice requests carry mode and leave the question untouched', () => {
  const req = assistantRequest([], '创课工坊怎么预约？', undefined, undefined, true);
  assert.equal(req.mode, 'voice');
  assert.equal(req.messages.at(-1).content, '创课工坊怎么预约？');

  const threadId = 'a'.repeat(32);
  const resumed = assistantRequest([{ question: 'q', text: 'a', checkpointId: '00000000-0000-4000-8000-000000000001' }], '创课工坊', threadId, undefined, true);
  assert.equal(resumed.mode, 'voice');
  assert.equal(resumed.checkpoint_id, '00000000-0000-4000-8000-000000000001');
  assert.equal(resumed.messages.at(-1).content, '创课工坊');

  const plain = assistantRequest([], '普通问题');
  assert.equal(plain.mode, undefined);
});

test('cleanForSpeech removes markdown and citation markers for TTS', () => {
  const raw = '- **创课工坊**在 **图书馆三楼** [1](#a1b2c3d4)，开放到 21:30。\n\n1. 需要预约（a1b2c3d4）';
  const clean = v.cleanForSpeech(raw);
  assert.equal(clean.includes('*'), false);
  assert.equal(clean.includes('#'), false);
  assert.equal(clean.includes('a1b2c3d4'), false);
  assert.equal(clean.includes('-'), false);
  assert.match(clean, /创课工坊在图书馆三楼，开放到 21:30。/);
  assert.equal(v.cleanForSpeech('工本费 **20 元** [f7d40a48][60065c25]。'), '工本费 20 元。');
});

test('subtitle shows only current 1-2 sentences and highlights numeric facts', () => {
  const sents = v.splitSentences('创课工坊在图书馆三楼。每次最多容纳 20 人。开放到 21:30。预约电话是 88000000。');
  assert.equal(sents.length, 4);
  const pair0 = v.currentSubtitlePair(sents, 0);
  const pair1 = v.currentSubtitlePair(sents, 1);
  assert.equal(pair0, '创课工坊在图书馆三楼。每次最多容纳 20 人。');
  assert.ok((pair1.match(/[。！？!?]/g) ?? []).length <= 2, pair1);
  assert.ok(Array.from(pair0).length <= 44);
  const segs = v.splitFactHighlights('费用是 20 元，限 3 人。');
  assert.deepEqual(segs.filter(s => s.fact).map(s => s.text), ['20 元', '3 人']);
});

test('describeVoiceAction shows only real query args and echo guard works', () => {
  assert.equal(v.describeVoiceAction([{ step_id: '1', name: 'search_knowledge', status: 'start', args: { query: '创课工坊' } }]), '检索：创课工坊');
  assert.equal(v.describeVoiceAction([]), '');
  assert.equal(v.isEchoOfSpeech('创课工坊在三楼', '创课工坊在三楼开放到九点半'), true);
  assert.equal(v.isEchoOfSpeech('那电话是多少', '创课工坊在三楼开放到九点半'), false);
});
