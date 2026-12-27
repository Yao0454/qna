// 前端本地开发用的模拟后端：按 docs/assistant-sse.md 回放一轮固定的问答。
// 运行：node scripts/mock-backend.mjs（端口与 Vite 代理一致，默认 28766）
import { createServer } from 'node:http';

const port = Number(process.env.QNA_AGENT_PORT || 28766);
const runs = new Map(); // run_id -> { events, listeners, timers, done }

/** 一轮问答的时间线：[距开始的毫秒数, 事件名, 数据] */
function timeline(question) {
  const events = [];
  let at = 0;
  const add = (wait, name, data) => events.push([at += wait, name, data]);

  add(0, 'message_start', {});
  add(100, 'activity', { id: 'mcp-connect', kind: 'mcp', name: '连接工具服务', status: 'start' });
  add(500, 'activity', { id: 'mcp-connect', kind: 'mcp', name: '连接工具服务', status: 'end', duration_ms: 500 });

  add(100, 'activity', { id: 'thinking-1', kind: 'thinking', name: '模型思考', status: 'start' });
  add(600, 'progress_text', { id: 'thinking-1-1', text: '正在理解问题要找哪一类规定' });
  add(800, 'progress_text', { id: 'thinking-1-2', text: '需要到知识库里检索办理流程' });
  add(600, 'activity', { id: 'thinking-1', kind: 'thinking', name: '模型思考', status: 'end', duration_ms: 2000 });

  const call = { call_id: 'call-1', tool: 'search_knowledge' };
  add(100, 'step', { step_id: call.call_id, name: call.tool, status: 'start' });
  add(0, 'tool_call', { ...call, args: { query: question } });
  add(1500, 'tool_result', { call_id: call.call_id, summary: '找到 2 个相关片段' });
  add(0, 'step', { step_id: call.call_id, name: call.tool, status: 'end', duration_ms: 1500 });
  add(100, 'citation', citation('aaaa1111', question, '校园卡管理办法.pdf', '第三章 办理与补办',
    '校园卡遗失后，持卡人应当先挂失，再携带本人有效证件到校园卡服务中心办理补卡。（模拟数据）', 3));
  add(0, 'citation', citation('bbbb2222', question, '新进教工办理校园卡.html', '办理材料',
    '<table><tr><th>对象</th><th>所需材料</th></tr><tr><td>教职工</td><td>工号、身份证</td></tr><tr><td>学生</td><td>学号、学生证</td></tr></table>（模拟数据）'));

  add(100, 'activity', { id: 'thinking-2', kind: 'thinking', name: '模型思考', status: 'start' });
  add(1000, 'progress_text', { id: 'thinking-2-1', text: '正在核对两份资料里的办理步骤' });
  add(1500, 'progress_text', { id: 'thinking-2-2', text: '正在整理需要携带的材料' });
  add(1500, 'activity', { id: 'thinking-2', kind: 'thinking', name: '模型思考', status: 'end', duration_ms: 4000 });

  const answer = '这是模拟回答。校园卡遗失后请先挂失，再带上证件到校园卡服务中心补办[aaaa1111]。教职工需要工号和身份证，学生需要学号和学生证[bbbb2222]。';
  for (const piece of answer.match(/\[[0-9a-z]{8}\]|[\s\S]{1,3}/g)) add(70, 'token', { text: piece });
  add(100, 'done', { checkpoint_id: '00000000-0000-4000-8000-000000000000' });
  return events;
}

function citation(ref_id, query, fileName, section, text, page) {
  const field = (path, label, value) => ({ path, label, value, unit: '' });
  return { ref_id, target: {
    title: fileName, tool: 'search_knowledge', detail: text,
    fields: [
      field('query', '检索词', query),
      field('passages.0.file_name', '文件名', fileName),
      field('passages.0.section', '章节', section),
      ...(page ? [field('passages.0.page', '页码', page)] : []),
      field('passages.0.text', '原文', text),
    ],
  } };
}

function push(run, name, data) {
  const chunk = `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
  run.events.push(chunk);
  for (const res of run.listeners) res.write(chunk);
  if (name !== 'done' && name !== 'error') return;
  run.done = true;
  for (const res of run.listeners) res.end();
  run.listeners.clear();
}

function start(question) {
  const run = { events: [], listeners: new Set(), timers: [], done: false };
  run.timers = timeline(question).map(([at, name, data]) => setTimeout(() => push(run, name, data), at));
  return run;
}

/** 先补发已有事件，再继续推送后续事件（刷新页面时靠它接上）。 */
function subscribe(run, res) {
  res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
  for (const chunk of run.events) res.write(chunk);
  if (run.done) return res.end();
  run.listeners.add(res);
  res.on('close', () => run.listeners.delete(res));
}

const json = (res, status, body) => {
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(body));
};

createServer(async (req, res) => {
  const path = req.url.split('?')[0];
  let raw = '';
  for await (const chunk of req.setEncoding('utf8')) raw += chunk;

  if (req.method === 'POST' && path === '/api/assistant') {
    let body;
    try { body = JSON.parse(raw); } catch { return json(res, 400, { error: '请求不是有效的 JSON。' }); }
    // 语音模式会把指令拼在提问末尾，检索词里去掉
    const question = String(body.messages?.at(-1)?.content ?? '').split('\n\n【语音对话要求】')[0];
    const id = body.run_id ?? crypto.randomUUID();
    if (!runs.has(id)) runs.set(id, start(question));
    return subscribe(runs.get(id), res);
  }
  if (req.method === 'POST' && path === '/api/assistant/title') return json(res, 200, { title: null });

  const match = /^\/api\/assistant\/runs\/([^/]+)\/(events|stop)$/.exec(path);
  const run = match && runs.get(match[1]);
  if (match?.[2] === 'stop' && req.method === 'POST') {
    run?.timers.forEach(clearTimeout);
    if (run && !run.done) push(run, 'error', { message: '本轮已停止。' });
    return json(res, 200, {});
  }
  if (run && req.method === 'GET') return subscribe(run, res);
  json(res, 404, { error: '模拟后端没有这条记录或接口。' });
}).listen(port, '127.0.0.1', () => console.log(`模拟后端：http://127.0.0.1:${port}`));
