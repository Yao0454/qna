import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const vite = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)),
  configFile: false,
  optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, watch: null, hmr: false },
});
after(() => vite.close());
const { assistantRequest, stopRun, streamAssistant } = await vite.ssrLoadModule('/src/local-chat.ts');
const { ConversationTurn } = await vite.ssrLoadModule('/src/WorkbenchPanels.tsx');

test('only known bare references become citation buttons in ordinary report text', () => {
  const html = renderToStaticMarkup(createElement(ConversationTurn, {
    turn: { id: 'turn', question: '查文档',
      text: '原文如此（a47383f5）。其他编号 deadbeef。旧引用 [原标记](#a47383f5)，代码 `a47383f5`。',
      citations: [{ ref: 'a47383f5', title: '文档记录', tool: 'get_document', detail: 'test' }] },
    running: false, onInspect() {},
  }));
  assert.equal((html.match(/aria-label="查看溯源：文档记录"/g) ?? []).length, 2);
  assert.match(html, /查看溯源：文档记录">\[1\]<\/button>/);
  assert.match(html, /查看溯源：文档记录">原标记<\/button>/);
  assert.match(html, /其他编号 deadbeef/);
  assert.match(html, /<code>a47383f5<\/code>/);
});

test('seeds legacy history and continues only from acknowledged replies', () => {
  const threadId = 'a'.repeat(32);
  const checkpointId = '00000000-0000-4000-8000-000000000001';
  const legacy = { question: '查文档', text: '记录' };
  const resumed = { ...legacy, checkpointId };
  const stopped = { ...resumed, question: '这轮没有完成', stopped: true, checkpointId: 'discarded' };
  assert.deepEqual(assistantRequest([legacy], '继续', threadId), {
    messages: [{ role: 'user', content: '查文档' }, { role: 'assistant', content: '记录' },
      { role: 'user', content: '继续' }],
    thread_id: threadId,
  });
  assert.deepEqual(assistantRequest([resumed], '继续查', threadId), {
    messages: [{ role: 'user', content: '继续查' }],
    thread_id: threadId, checkpoint_id: checkpointId,
  });
  assert.deepEqual(assistantRequest([resumed, stopped], '继续', threadId), {
    messages: [{ role: 'user', content: '继续' }],
    thread_id: threadId, checkpoint_id: checkpointId,
  });
});

function eventStream(t, text, threadId, body = assistantRequest([], '查询', threadId)) {
  const bytes = new TextEncoder().encode(text);
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/assistant');
    assert.deepEqual(JSON.parse(options.body), body);
    const stream = new ReadableStream({
      start(controller) {
        for (let i = 0; i < bytes.length; i += 3) controller.enqueue(bytes.slice(i, i + 3));
        controller.close();
      },
    });
    return new Response(stream, { headers: { 'Content-Type': 'text/event-stream; charset=utf-8' } });
  });
  const events = [];
  return { events, run: () => streamAssistant(body, new AbortController().signal,
    (type, data) => events.push([type, data])) };
}

test('decodes split UTF-8, comments, interleaved tool calls, draft resets and citations', async t => {
  const frames = [
    ['message_start', {}], ['token', { text: '查询中' }], ['token_reset', {}],
    ['tool_call', { call_id: 'a', tool: 'get_document', args: { doc_id: 'd2' } }],
    ['tool_call', { call_id: 'b', tool: 'get_document', args: { doc_id: 'd3' } }],
    ['tool_result', { call_id: 'b', summary: '完成 d3' }],
    ['tool_result', { call_id: 'a', summary: '完成 d2' }],
    ['citation', { ref_id: 'abc', target: { title: '详情', tool: 'get_document', detail: '样本', fields: [], doc_id: 'd2' } }],
    ['token', { text: '结论' }], ['done', {}],
  ];
  const raw = frames.map(([type, data], index) => {
    const eol = index % 2 ? '\r\n' : '\n';
    return [': keepalive', `data: ${JSON.stringify(data)}`, `event: ${type}`, '', ''].join(eol);
  }).join('');
  const { events, run } = eventStream(t, raw);
  await run();
  assert.deepEqual(events.map(([type]) => type), frames.slice(0, -1).map(([type]) => type));
  assert.deepEqual(events.filter(([type]) => type === 'tool_result').map(([, d]) => d.call_id), ['b', 'a']);
  assert.equal(events.find(([type]) => type === 'citation')[1].target.title, '详情');
  assert.deepEqual(events.at(-1), ['token', { text: '结论' }]);
});

test('an unterminated stream and an explicit Agent error reach the caller', async t => {
  await assert.rejects(eventStream(t, 'event: token\ndata: {"text":"部分"}\n\n').run, /中断/);
  await assert.rejects(eventStream(t, 'event: error\ndata: {"message":"MCP 连接中断"}\n\n').run, /MCP 连接中断/);
});

test('a stateful stream acknowledges the durable checkpoint only at done', async t => {
  const threadId = 'a'.repeat(32);
  const checkpointId = '00000000-0000-4000-8000-000000000001';
  const finished = eventStream(t, `event: done\ndata: {"checkpoint_id":"${checkpointId}"}\n\n`, threadId);
  assert.equal(await finished.run(), checkpointId);
  const missing = eventStream(t, 'event: done\ndata: {}\n\n', threadId);
  await assert.rejects(missing.run, /会话状态/);
});

test('reconnects the same run after a dropped stream and replays from the start', async t => {
  const body = { run_id: 'a'.repeat(32), messages: [{ role: 'user', content: '查询' }] };
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/assistant');
    assert.deepEqual(JSON.parse(options.body), body);
    calls++;
    const frames = calls === 1
      ? 'event: message_start\ndata: {}\n\nevent: token\ndata: {"text":"部分"}\n\n'
      : 'event: message_start\ndata: {}\n\nevent: token\ndata: {"text":"完整"}\n\nevent: done\ndata: {}\n\n';
    return new Response(frames, { headers: { 'Content-Type': 'text/event-stream' } });
  });
  let text = '';
  await streamAssistant(body, new AbortController().signal, (type, data) => {
    if (type === 'message_start') text = '';
    if (type === 'token') text += data.text;
  });
  assert.equal(calls, 2);
  assert.equal(text, '完整');
});

test('stopping posts to the run and reports an unconfirmed stop', async t => {
  const calls = [];
  let status = 200;
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    calls.push([path, options.method]);
    return new Response('{}', { status });
  });
  await stopRun('a'.repeat(32));
  assert.deepEqual(calls, [['/api/assistant/runs/' + 'a'.repeat(32) + '/stop', 'POST']]);
  status = 500;
  await assert.rejects(stopRun('a'.repeat(32)), /未能确认/);
});

function sse(name, data) {
  return new Response(['event: ' + name, 'data: ' + JSON.stringify(data), '', ''].join(String.fromCharCode(10)),
    { headers: { 'Content-Type': 'text/event-stream' } });
}

test('recovery keeps using GET for the original run after transport failure', async t => {
  const body = { run_id: 'b'.repeat(32), messages: [] };
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/assistant/runs/' + body.run_id + '/events');
    assert.equal(options.body, undefined);
    if (++calls === 1) throw new TypeError('offline');
    return sse('done', {});
  });
  await streamAssistant(body, new AbortController().signal, () => {}, true);
  assert.equal(calls, 2);
});

test('terminal server errors and missing runs do not reconnect', async t => {
  const body = { run_id: 'c'.repeat(32), messages: [] };
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async () => { calls++; return sse('error', { message: '本轮已停止' }); });
  await assert.rejects(streamAssistant(body, new AbortController().signal, () => {}), /本轮已停止/);
  assert.equal(calls, 1);
  t.mock.method(globalThis, 'fetch', async () => new Response('{"detail":"未找到本轮请求"}', { status: 404 }));
  await assert.rejects(streamAssistant(body, new AbortController().signal, () => {}, true), /未找到/);
});

test('navigation or stop can abort a reconnect before another request', async t => {
  let calls = 0;
  const controller = new AbortController();
  t.mock.method(globalThis, 'fetch', async () => { calls++; throw new TypeError('offline'); });
  await assert.rejects(streamAssistant({ run_id: 'd'.repeat(32), messages: [] }, controller.signal,
    type => { if (type === 'reconnecting') setTimeout(() => controller.abort(), 0); }), { name: 'AbortError' });
  assert.equal(calls, 1);
});

test('MCP and skill activity events keep their IDs, state and timings', async t => {
  const connection = { id: 'mcp', kind: 'mcp', name: '连接 MCP 服务' };
  const read = { id: 'read-1', kind: 'skill', name: '读取 default-help' };
  const activities = [
    { ...connection, status: 'start' },
    { ...connection, status: 'end', detail: '8 个可用工具', duration_ms: 260 },
    { id: 'index', kind: 'skills', name: '技能目录', status: 'end', detail: 'default-help' },
    { ...read, status: 'start' },
    { ...read, status: 'error', detail: '读取失败', duration_ms: 20 },
  ];
  const chunks = activities.map(activity => 'event: activity\ndata: ' + JSON.stringify(activity) + '\n\n');
  const { events, run } = eventStream(t, chunks.join('') + 'event: done\ndata: {}\n\n');
  await run();
  assert.deepEqual(events.map(([name]) => name), activities.map(() => 'activity'));
  assert.deepEqual(JSON.parse(JSON.stringify(events.map(([, data]) => data))), activities);
});

test('thinking events carry only a fixed label, phase and timing', async t => {
  const payload = { id: 'thinking-1', kind: 'thinking', name: 'private text',
    detail: 'private text', reasoning: 'private text', status: 'end', duration_ms: 2100 };
  const { events, run } = eventStream(t, 'event: activity\ndata: ' + JSON.stringify(payload) + '\n\nevent: done\ndata: {}\n\n');
  await run();
  assert.deepEqual(JSON.parse(JSON.stringify(events)), [['activity', {
    id: 'thinking-1', kind: 'thinking', name: '模型思考', status: 'end', duration_ms: 2100,
  }]]);
});

test('only a text-only image receipt can complete a new thread without a checkpoint', async t => {
  const threadId = 'b'.repeat(32);
  const image = { name: 'sample.png', data_url: 'data:image/png;base64,eA==' };
  const receipt = mode => `event: message_start\ndata: {"image_input":"${mode}"}\n\nevent: done\ndata: {}\n\n`;
  const initial = assistantRequest([], '', threadId, image);
  assert.equal(await eventStream(t, receipt('text_only'), threadId, initial).run(), undefined);
  await assert.rejects(eventStream(t, receipt('vision'), threadId, initial).run, /会话状态/);
  await assert.rejects(eventStream(t, receipt('text_only'), threadId,
    assistantRequest([], '查文档', threadId, image)).run, /会话状态/);
  const id = '00000000-0000-4000-8000-000000000001';
  const resumed = assistantRequest([{ question: '查文档', text: '记录', checkpointId: id }], '', threadId, image);
  assert.deepEqual(resumed, { ...initial, checkpoint_id: id });
  await assert.rejects(eventStream(t, receipt('text_only'), threadId, resumed).run, /会话状态/);
});

test('public model updates stay separate from answer tokens and survive tool resets', async t => {
  const frames = [
    ['progress_text', { id: 'note-1', text: '先核对文档的范围。' }],
    ['token_reset', {}],
    ['progress_text', { id: 'note-2', text: '两处定义不同。' }],
    ['token', { text: '应分别说明。' }],
  ];
  const wire = [...frames, ['done', {}]].map(([name, data]) =>
    'event: ' + name + '\ndata: ' + JSON.stringify(data) + '\n\n').join('');
  const { events, run } = eventStream(t, wire);
  await run();
  assert.deepEqual(events, frames);
});

test('links parenthesized source IDs to their own evidence and preserves Markdown links', async () => {
  const { reportText } = await vite.ssrLoadModule('/src/display.ts');
  const citations = [{ ref: 'aabb1234' }, { ref: '001122ee' }];
  assert.equal(reportText('说法（001122ee、aabb1234）。[1](#aabb1234) [001122ee](#ref_id)', citations),
    '说法[2](#001122ee)[1](#aabb1234)。[1](#aabb1234) [2](#001122ee)');
  assert.equal(reportText('全校覆盖 [1](cite:[1](#001122ee))。', citations), '全校覆盖 [2](#001122ee)。');
  assert.equal(reportText('作废[1](#001122ee)，[1](#deadbeef)', citations), '作废[2](#001122ee)，[1](#deadbeef)');
  assert.equal(reportText('工本费 20 元[1](001122ee)，见[链接](deadbeef)', citations), '工本费 20 元[2](#001122ee)，见[链接](deadbeef)');
});
