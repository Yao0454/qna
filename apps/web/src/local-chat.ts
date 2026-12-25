import { agentFetch } from './agent-fetch';
import { isChatMode, type AgentActivity, type ChatMode, type RouteOffer, type Citation, type EvidenceField, type Turn } from './types';

const imageOnlyText = '请查看这张图片。';

export interface AssistantRequest {
  run_id?: string;
  mode?: ChatMode;
  auto_route?: boolean;
  retry_mode?: ChatMode;
  messages: { role: 'user' | 'assistant'; content: string }[];
  thread_id?: string;
  checkpoint_id?: string;
  image?: { name: string; data_url: string };
}

export function assistantTurn(id: string, runId: string, question: string, retry?: Turn | null): Turn {
  // 在服务确认执行模式之前，也保留上一轮的模式，供连续重试使用。
  return { id, runId, question, text: '', pending: true, executedMode: retry?.executedMode };
}

class AssistantConnectionError extends Error {}

async function fetchAssistant(path: string, options: RequestInit) {
  try {
    return await agentFetch(path, options);
  } catch (cause) {
    throw new AssistantConnectionError('助手连接中断。', { cause });
  }
}

export function assistantRequest(
  turns: Turn[], question: string, threadId?: string, image?: AssistantRequest['image'],
): AssistantRequest {
  const content = question || (image ? imageOnlyText : '');
  const messages: AssistantRequest['messages'] = [];
  let remaining = 8000;
  const completed = turns.filter(t => !t.pending && !t.stopped && !t.error && t.text.trim());
  const checkpointId = threadId && completed.findLast(t => t.checkpointId)?.checkpointId;
  if (checkpointId) {
    return {
      messages: [{ role: 'user', content }],
      ...(image && { image }),
      thread_id: threadId,
      checkpoint_id: checkpointId,
    };
  }
  for (const turn of completed.slice(-6).reverse()) {
    const user = turn.question.trim() || (turn.image ? '我上传了一张图片。' : '');
    const answer = Array.from(turn.text.trim()).slice(0, 4000).join('');
    const size = Array.from(user).length + Array.from(answer).length;
    if (size > remaining) break;
    messages.unshift({ role: 'user', content: user }, { role: 'assistant', content: answer });
    remaining -= size;
  }
  messages.push({ role: 'user', content });
  return { messages, ...(threadId && { thread_id: threadId }), ...(image && { image }) };
}

export interface AssistantEvents {
  reconnecting: Record<string, never>;
  route_offer: RouteOffer;
  mode_selected: { mode: ChatMode };
  message_start: { image_input?: 'text_only' | 'vision' };
  activity: AgentActivity;
  step: { step_id: string; name: string; status: 'start' | 'end'; duration_ms?: number };
  tool_call: { call_id: string; tool: string; args: Record<string, unknown> };
  tool_result: { call_id: string; summary: string; code?: string; source?: { model_version?: string; ref_id?: string } };
  citation: { ref_id: string; target: Omit<Citation, 'ref'> };
  progress_text: { id: string; text: string };
  token: { text: string };
  token_reset: Record<string, never>;
  artifact: { artifact_id: string; type: string; payload_ref: string };
}

export type AssistantEvent = {
  [K in keyof AssistantEvents]: [K, AssistantEvents[K]];
}[keyof AssistantEvents];

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isField(value: unknown): value is EvidenceField {
  return isRecord(value) && typeof value.path === 'string' && typeof value.label === 'string'
    && typeof value.unit === 'string' && (typeof value.value === 'number' || typeof value.value === 'string');
}

function parseEvent(name: string, data: unknown): AssistantEvent | null {
  if (!isRecord(data)) throw new Error('助手返回了无效的事件数据。');
  switch (name) {
    case 'route_offer':
      if (data.mode === 'qa' && typeof data.deadline === 'number') {
        return [name, { mode: data.mode, deadline: data.deadline }];
      }
      break;
    case 'mode_selected':
      if (isChatMode(data.mode)) return [name, { mode: data.mode }];
      break;
    case 'activity':
      if (typeof data.id === 'string' && typeof data.name === 'string'
        && (data.kind === 'mcp' || data.kind === 'skills' || data.kind === 'skill' || data.kind === 'thinking')
        && (data.status === 'start' || data.status === 'end' || data.status === 'error')) {
        return [name, {
          id: data.id, kind: data.kind, name: data.kind === 'thinking' ? '模型思考' : data.name, status: data.status,
          detail: data.kind !== 'thinking' && typeof data.detail === 'string' ? data.detail : undefined,
          duration_ms: typeof data.duration_ms === 'number' ? data.duration_ms : undefined,
        }];
      }
      break;
    case 'message_start':
      if (data.image_input === undefined || data.image_input === 'text_only' || data.image_input === 'vision') {
        return [name, { image_input: data.image_input }];
      }
      break;
    case 'step':
      if (typeof data.step_id === 'string' && typeof data.name === 'string' && (data.status === 'start' || data.status === 'end')) {
        return [name, { step_id: data.step_id, name: data.name, status: data.status,
          duration_ms: typeof data.duration_ms === 'number' ? data.duration_ms : undefined }];
      }
      break;
    case 'tool_call':
      if (typeof data.call_id === 'string' && typeof data.tool === 'string' && isRecord(data.args)) {
        return [name, { call_id: data.call_id, tool: data.tool, args: data.args }];
      }
      break;
    case 'tool_result':
      if (typeof data.call_id === 'string' && typeof data.summary === 'string') {
        const source = isRecord(data.source) ? data.source : undefined;
        return [name, { call_id: data.call_id, summary: data.summary,
          code: typeof data.code === 'string' ? data.code : undefined,
          source: source && {
            ref_id: typeof source.ref_id === 'string' ? source.ref_id : undefined,
            model_version: typeof source.model_version === 'string' ? source.model_version : undefined,
          } }];
      }
      break;
    case 'citation': {
      const target = data.target;
      if (typeof data.ref_id === 'string' && isRecord(target) && typeof target.title === 'string'
        && typeof target.tool === 'string' && typeof target.detail === 'string'
        && Array.isArray(target.fields) && target.fields.every(isField)) {
        return [name, { ref_id: data.ref_id, target: {
          title: target.title, tool: target.tool, detail: target.detail, fields: target.fields,
        } }];
      }
      break;
    }
    case 'progress_text':
      if (typeof data.id === 'string' && typeof data.text === 'string') return [name, { id: data.id, text: data.text }];
      break;
    case 'token':
      if (typeof data.text === 'string') return [name, { text: data.text }];
      break;
    case 'token_reset':
      return [name, {}];
    case 'artifact':
      if (typeof data.artifact_id === 'string' && typeof data.type === 'string' && typeof data.payload_ref === 'string') {
        return [name, { artifact_id: data.artifact_id, type: data.type, payload_ref: data.payload_ref }];
      }
      break;
    case 'error':
      throw new Error(typeof data.message === 'string' ? data.message : '助手服务暂时不可用。');
    default:
      return null;
  }
  throw new Error('助手返回了无效的事件数据。');
}

export async function decideRoute(id: string, choice: 'stay' | 'continue' | 'stop') {
  const response = await agentFetch(`/api/assistant/runs/${id}/decision`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ choice }),
  });
  if (!response.ok) throw new Error('未能确认操作，请重试。');
}

export async function streamAssistant(
  body: AssistantRequest,
  signal: AbortSignal,
  onEvent: (...event: AssistantEvent) => void,
  replay = false,
) {
  // POST 按 run_id 幂等，响应头到达前断线时仍可安全重发原请求。
  while (true) {
    signal.throwIfAborted();
    try {
      return await streamAssistantOnce(body, signal, onEvent, replay);
    } catch (error) {
      signal.throwIfAborted();
      if (!body.run_id || !(error instanceof AssistantConnectionError)) throw error;
      onEvent('reconnecting', {});
      signal.throwIfAborted();
      await new Promise<void>((resolve, reject) => {
        const abort = () => { clearTimeout(timer); reject(signal.reason); };
        const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve(); }, 1000);
        signal.addEventListener('abort', abort, { once: true });
      });
    }
  }
}

async function streamAssistantOnce(
  body: AssistantRequest,
  signal: AbortSignal,
  onEvent: (...event: AssistantEvent) => void,
  replay = false,
) {
  const response = replay ? await fetchAssistant(`/api/assistant/runs/${body.run_id}/events`, { signal }) : await fetchAssistant('/api/assistant', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    if (response.status >= 500) throw new AssistantConnectionError('助手连接暂时不可用。');
    const payload: unknown = await response.json().catch(() => null);
    const message = isRecord(payload) ? payload.error ?? payload.detail : null;
    throw new Error(typeof message === 'string' ? message : `助手请求失败（HTTP ${response.status}）。`);
  }
  if (!response.headers.get('content-type')?.startsWith('text/event-stream') || !response.body) {
    throw new Error('服务没有返回事件流，请稍后重试。');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let imageReceipt = false;
  try {
    while (true) {
      const { value, done } = await reader.read().catch(cause => {
        throw new AssistantConnectionError('回复中断，请检查助手连接。', { cause });
      });
      if (done) throw new AssistantConnectionError('回复中断，请重试。');
      buffer += decoder.decode(value, { stream: true });
      let separator: RegExpExecArray | null;
      while ((separator = /\r?\n\r?\n/.exec(buffer))) {
        const lines = buffer.slice(0, separator.index).split(/\r?\n/);
        buffer = buffer.slice(separator.index + separator[0].length);
        const type = lines.findLast(line => line.startsWith('event:'))?.slice(6).trim();
        if (!type) continue;
        const data = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5)).join('\n');
        if (type === 'done') {
          const payload: unknown = JSON.parse(data);
          const checkpointId = isRecord(payload) ? payload.checkpoint_id : undefined;
          const receipt = imageReceipt || (replay && isRecord(payload) && payload.image_receipt === true);
          if (body.thread_id && typeof checkpointId !== 'string' && (!receipt || body.checkpoint_id)) {
            throw new Error('助手未返回本轮会话状态，请重试。');
          }
          return typeof checkpointId === 'string' ? checkpointId : undefined;
        }
        const event = parseEvent(type, JSON.parse(data));
        if (event?.[0] === 'message_start') {
          imageReceipt = Boolean(body.image) && body.messages.at(-1)?.content === imageOnlyText
            && event[1].image_input === 'text_only';
        }
        if (event) onEvent(...event);
      }
    }
  } catch (error) {
    // The native HTTP plugin can reject a body read with an IPC error string.
    if (!(error instanceof Error)) throw new Error('回复中断，请检查助手连接后重试。');
    throw error;
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
