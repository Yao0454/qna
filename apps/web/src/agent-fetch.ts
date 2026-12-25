import { isTauri } from '@tauri-apps/api/core';

const agentOrigin = 'http://127.0.0.1:28766';

export async function agentFetch(path: string, options: RequestInit) {
  if (!isTauri()) return fetch(path, options);

  const { fetch: nativeFetch } = await import('@tauri-apps/plugin-http');
  try {
    const response = await nativeFetch(agentOrigin + path, {
      ...options,
      maxRedirections: 0,
      connectTimeout: 5000,
    });
    if (options.signal?.aborted) {
      await response.body?.cancel().catch(() => {});
      options.signal.throwIfAborted();
    }
    return response;
  } catch (cause) {
    if (options.signal?.aborted) throw new DOMException('请求已停止。', 'AbortError');
    throw new Error('无法连接本地助手，请检查 127.0.0.1:28766 的 Agent 服务或 SSH 转发。', { cause });
  }
}
