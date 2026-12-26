// HTTP adapter for the knowledge base settings panel.
// /api/knowledge/* is served by the ingest service (services/knowledge/src/knowledge/http_api.py).

export type JobStatus = 'uploading' | 'queued' | 'parsing' | 'embedding' | 'storing' | 'done' | 'failed';

export interface KnowledgeDocument {
  fileName: string;
  chunks: number;
  ingestedAt?: string;
}

export interface KnowledgeJob {
  jobId: string;
  fileName: string;
  status: JobStatus;
  chunks: number;
  message: string;
  progress: number; // 0..100
  size?: number;
}

export interface SourceFile {
  fileName: string;
  indexed: boolean;
}

export interface KnowledgeStatus {
  service: 'ready' | 'degraded' | 'unavailable';
  documents: KnowledgeDocument[];
  sourceFiles: SourceFile[];
  jobs: KnowledgeJob[];
  totalDocuments: number;
  totalChunks: number;
  updatedAt: string;
}

export class KnowledgeUnavailableError extends Error {
  constructor(message = '暂时连不上知识库服务') {
    super(message);
    this.name = 'KnowledgeUnavailableError';
  }
}

export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024;

export function validateKnowledgeFile(file: { name: string; size: number }, maxBytes = MAX_UPLOAD_BYTES): string | null {
  const name = file.name.trim();
  if (!name) return '文件名不能为空';
  const lower = name.toLowerCase();
  if (!lower.endsWith('.pdf') && !lower.endsWith('.docx') && !lower.endsWith('.html') && !lower.endsWith('.htm')) {
    return '仅支持 PDF、Docx 或 HTML 文件';
  }
  if (file.size === 0) return '文件内容为空';
  if (file.size > maxBytes) return `文件超过 ${Math.round(maxBytes / 1024 / 1024)} MB 上限`;
  return null;
}

export function formatBytes(size?: number): string {
  if (!size || size <= 0) return '';
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

const STATUS_LABELS: Record<JobStatus, string> = {
  uploading: '正在上传',
  queued: '排队等待',
  parsing: '正在解析文档',
  embedding: '正在生成向量',
  storing: '正在写入知识库',
  done: '已入库',
  failed: '入库失败',
};

export function statusLabel(status: JobStatus): string {
  return STATUS_LABELS[status] ?? status;
}

export function isActiveJob(status: JobStatus): boolean {
  return status === 'uploading' || status === 'queued' || status === 'parsing' || status === 'embedding' || status === 'storing';
}

function clampProgress(value: unknown, fallback: number): number {
  const n = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(n) ? Math.min(100, Math.max(0, n)) : fallback;
}

function defaultProgressFor(status: JobStatus): number {
  switch (status) {
    case 'uploading': return 0;
    case 'queued': return 8;
    case 'parsing': return 32;
    case 'embedding': return 66;
    case 'storing': return 90;
    case 'done': return 100;
    case 'failed': return 100;
  }
}

function toJobStatus(value: unknown): JobStatus {
  const s = String(value ?? 'queued');
  if (s === 'done' || s === 'failed' || s === 'parsing' || s === 'embedding' || s === 'storing' || s === 'uploading') return s;
  return 'queued';
}

export function normalizeJob(raw: any): KnowledgeJob {
  const status = toJobStatus(raw?.status);
  const baseProgress = status === 'done' ? 100 : defaultProgressFor(status);
  return {
    jobId: String(raw?.jobId ?? raw?.job_id ?? ''),
    fileName: String(raw?.fileName ?? raw?.file_name ?? '未命名文件'),
    status,
    chunks: Number(raw?.chunks ?? 0) || 0,
    message: String(raw?.message ?? STATUS_LABELS[status]),
    progress: clampProgress(raw?.progress, baseProgress),
    size: typeof raw?.size === 'number' ? raw.size : undefined,
  };
}

function unwrapData(raw: any): any {
  return raw && typeof raw === 'object' && raw.data && typeof raw.data === 'object' && !raw.documents ? raw.data : raw;
}

export function normalizeKnowledgeStatus(rawInput: any): KnowledgeStatus {
  const raw = unwrapData(rawInput) ?? {};
  const documents: KnowledgeDocument[] = (Array.isArray(raw.documents) ? raw.documents : []).map((d: any) => ({
    fileName: String(d?.fileName ?? d?.file_name ?? ''),
    chunks: Number(d?.chunks ?? 0) || 0,
    ingestedAt: d?.ingestedAt ?? d?.ingested_at ? String(d.ingestedAt ?? d.ingested_at) : undefined,
  })).filter((d: KnowledgeDocument) => d.fileName);

  const sourceFiles: SourceFile[] = (Array.isArray(raw.sourceFiles) ? raw.sourceFiles : Array.isArray(raw.source_files) ? raw.source_files : []).map((f: any) => ({
    fileName: String(f?.fileName ?? f?.file_name ?? f ?? ''),
    indexed: Boolean(f?.indexed),
  })).filter((f: SourceFile) => f.fileName);

  const jobs: KnowledgeJob[] = (Array.isArray(raw.jobs) ? raw.jobs : []).map(normalizeJob).filter((j: KnowledgeJob) => j.jobId);
  const totalDocuments = Number(raw.totalDocuments ?? raw.total_documents ?? raw.total ?? documents.length) || documents.length;
  const totalChunks = Number(raw.totalChunks ?? raw.total_chunks ?? documents.reduce((sum: number, d: KnowledgeDocument) => sum + d.chunks, 0)) || 0;
  const service = raw.service === 'degraded' || raw.service === 'unavailable' ? raw.service : 'ready';

  return { service, documents, sourceFiles, jobs, totalDocuments, totalChunks, updatedAt: String(raw.updatedAt ?? raw.updated_at ?? new Date().toISOString()) };
}

async function parseJsonResponse(res: Response): Promise<any> {
  const text = await res.text();
  let body: any = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = null; }
  // 服务自己的错误都带 JSON 说明；没有说明的 5xx 来自代理，表示入库服务没有启动。
  if (res.status === 404 || res.status === 501 || (res.status >= 500 && !body)) throw new KnowledgeUnavailableError();
  if (!res.ok) {
    const detail = typeof body?.error === 'string' ? body.error : body?.error?.message ?? body?.message;
    throw new Error(detail || `请求失败（HTTP ${res.status}）`);
  }
  return body;
}

export async function fetchKnowledgeStatus(signal?: AbortSignal): Promise<KnowledgeStatus> {
  const res = await fetch('/api/knowledge/status', {
    method: 'GET',
    headers: { Accept: 'application/json' },
    cache: 'no-store',
    signal,
  }).catch(err => {
    if (err?.name === 'AbortError') throw err;
    throw new KnowledgeUnavailableError('暂时连不上知识库服务');
  });
  return normalizeKnowledgeStatus(await parseJsonResponse(res));
}

export function uploadKnowledgeFile(
  file: File,
  options: { onProgress?: (percent: number) => void; signal?: AbortSignal } = {},
): Promise<KnowledgeJob> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const form = new FormData();
    form.append('file', file, file.name);
    let aborted = false;

    xhr.open('POST', '/api/knowledge/upload');
    xhr.responseType = 'json';

    const cleanup = () => options.signal?.removeEventListener('abort', onAbort);
    const onAbort = () => {
      aborted = true;
      xhr.abort();
    };
    options.signal?.addEventListener('abort', onAbort, { once: true });

    xhr.upload.onprogress = event => {
      if (event.lengthComputable) options.onProgress?.(Math.round((event.loaded / event.total) * 100));
    };

    xhr.onload = () => {
      cleanup();
      if (aborted) return;
      options.onProgress?.(100);
      const body = xhr.response ?? (() => { try { return JSON.parse(xhr.responseText); } catch { return null; } })();
      if (xhr.status === 404 || xhr.status === 501 || (xhr.status >= 500 && !body)) {
        reject(new KnowledgeUnavailableError());
        return;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        const detail = typeof body?.error === 'string' ? body.error : body?.error?.message ?? body?.message;
        reject(new Error(detail || `上传失败（HTTP ${xhr.status}）`));
        return;
      }
      const rawJob = body?.job ?? body?.data?.job ?? (body?.job_id || body?.jobId ? body : body?.data) ?? body;
      resolve(normalizeJob(rawJob));
    };

    xhr.onerror = () => {
      cleanup();
      reject(new KnowledgeUnavailableError('网络连接中断，上传未完成'));
    };
    xhr.onabort = () => {
      cleanup();
      if (aborted) reject(new DOMException('Aborted', 'AbortError'));
    };

    xhr.send(form);
  });
}

export async function fetchKnowledgeJob(jobId: string, signal?: AbortSignal): Promise<KnowledgeJob> {
  const res = await fetch(`/api/knowledge/jobs/${encodeURIComponent(jobId)}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    cache: 'no-store',
    signal,
  });
  return normalizeJob(await parseJsonResponse(res));
}
