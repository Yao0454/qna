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
const { assistantRequest, streamAssistant, resetVoiceModeParamSupport } = await vite.ssrLoadModule('/src/local-chat.ts');

test('voice instruction binds exact short-reply prompt and mode param', () => {
  assert.match(v.VOICE_SYSTEM_PROMPT, /2~3 句、60 字以内/);
  assert.match(v.VOICE_SYSTEM_PROMPT, /严禁使用 Markdown 列表/);
  const req = assistantRequest([], '创课工坊怎么预约？', undefined, undefined, true);
  assert.equal(req.mode, 'voice');
  assert.ok(req.messages.at(-1).content.startsWith('创课工坊怎么预约？'));
  assert.ok(req.messages.at(-1).content.includes(v.VOICE_SYSTEM_PROMPT));

  const threadId = 'a'.repeat(32);
  const resumed = assistantRequest([{ question: 'q', text: 'a', checkpointId: '00000000-0000-4000-8000-000000000001' }], '创课工坊', threadId, undefined, true);
  assert.equal(resumed.mode, 'voice');
  assert.equal(resumed.checkpoint_id, '00000000-0000-4000-8000-000000000001');
  assert.ok(resumed.messages.at(-1).content.includes(v.VOICE_SYSTEM_PROMPT));

  const plain = assistantRequest([], '普通问题');
  assert.equal(plain.mode, undefined);
  assert.equal(plain.messages.at(-1).content, '普通问题');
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

test('streamAssistant retries without mode when strict backend rejects extra field, then caches support', async t => {
  resetVoiceModeParamSupport();
  const bodies = [];
  t.mock.method(globalThis, 'fetch', async (_path, options) => {
    const parsed = JSON.parse(options.body);
    bodies.push(parsed);
    if (parsed.mode) {
      return new Response(JSON.stringify({ detail: [{ type: 'extra_forbidden', loc: ['body', 'mode'], msg: 'Extra inputs are not permitted' }] }), { status: 422 });
    }
    return new Response('event: token\ndata: {"text":"三楼"}\n\nevent: done\ndata: {}\n\n', { headers: { 'Content-Type': 'text/event-stream' } });
  });

  const first = assistantRequest([], '在哪', undefined, undefined, true);
  const chunks = [];
  await streamAssistant(first, new AbortController().signal, (type, data) => { if (type === 'token') chunks.push(data.text); });
  assert.equal(chunks.join(''), '三楼');
  assert.equal(bodies.length, 2);
  assert.equal(bodies[0].mode, 'voice');
  assert.equal(bodies[1].mode, undefined);
  assert.ok(bodies[1].messages.at(-1).content.includes(v.VOICE_SYSTEM_PROMPT));

  // Second voice request in same session skips top-level mode (no repeated 422)
  await streamAssistant(assistantRequest([], '再问', undefined, undefined, true), new AbortController().signal, () => {});
  assert.equal(bodies.length, 3);
  assert.equal(bodies[2].mode, undefined);
});

test('spoken sentences are taken as soon as they are complete', () => {
  assert.deepEqual(v.readySentences('补卡要 20 元 [f7d4', false), []);
  assert.deepEqual(v.readySentences('补卡要 20 元 [f7d40a48]。可以去', false), ['补卡要 20 元。']);
  assert.deepEqual(v.readySentences('补卡要 20 元。[f7d40a48]可以去服务点', true), ['补卡要 20 元。', '可以去服务点']);
  assert.deepEqual(v.readySentences('好的。[f7d40a48]。', true), ['好的。']);
});

test('echo with a few misheard characters is still recognised as echo', () => {
  const spoken = '补卡要交 20 元工本费，可以去卡务部服务点办理。';
  assert.equal(v.isEchoOfSpeech('可以去卡务部服务店', spoken), true);
  assert.equal(v.isEchoOfSpeech('周末开门吗', spoken), false);
  assert.equal(v.isEchoOfSpeech('嗯', spoken), true);
});

test('phone numbers, network names and links are written the way they are spoken', () => {
  assert.equal(v.cleanForSpeech('电话 027-67842695，连 SCUEC-WLAN 或 SCUEC_Guest。'), '电话 027，67842695，连 SCUEC WLAN 或 SCUEC Guest。');
  assert.equal(v.cleanForSpeech('时间 8:30-17:00，见 https://a.edu.cn/x?y=1。'), '时间 8:30-17:00，见文字里的网址。');
});
