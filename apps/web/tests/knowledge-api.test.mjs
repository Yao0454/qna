import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'vite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const server = await createServer({ root, server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
const api = await server.ssrLoadModule('/src/knowledge-api.ts');

test.after(() => server.close());

test('validateKnowledgeFile accepts pdf/docx/html case-insensitively and rejects invalid input', () => {
  assert.equal(api.validateKnowledgeFile({ name: '产品手册.pdf', size: 1024 }), null);
  assert.equal(api.validateKnowledgeFile({ name: 'Design.DOCX', size: 2048 }), null);
  assert.equal(api.validateKnowledgeFile({ name: '指南.html', size: 4096 }), null);
  assert.equal(api.validateKnowledgeFile({ name: 'page.HTML', size: 4096 }), null);
  assert.equal(api.validateKnowledgeFile({ name: 'legacy.htm', size: 4096 }), null);
  assert.match(api.validateKnowledgeFile({ name: 'old.doc', size: 1024 }), /PDF、Docx 或 HTML/);
  assert.match(api.validateKnowledgeFile({ name: 'archive.zip', size: 1024 }), /PDF、Docx 或 HTML/);
  assert.match(api.validateKnowledgeFile({ name: 'empty.html', size: 0 }), /为空/);
  assert.match(api.validateKnowledgeFile({ name: 'huge.pdf', size: 60 * 1024 * 1024 }), /50 MB/);
});

test('normalizeKnowledgeStatus maps snake_case and camelCase backend payloads', () => {
  const s = api.normalizeKnowledgeStatus({
    data: {
      total: 2,
      documents: [{ file_name: 'a.pdf', chunks: 12, ingested_at: '2026-12-26T08:00:00Z' }],
      source_files: [{ file_name: 'a.pdf', indexed: true }, { file_name: 'b.docx', indexed: false }],
      jobs: [{ job_id: 'j1', file_name: 'b.docx', status: 'embedding', chunks: 40, message: '正在生成向量' }],
    },
  });
  assert.equal(s.totalDocuments, 2);
  assert.equal(s.totalChunks, 12);
  assert.equal(s.documents[0].fileName, 'a.pdf');
  assert.equal(s.documents[0].ingestedAt, '2026-12-26T08:00:00Z');
  assert.equal(s.sourceFiles[1].indexed, false);
  assert.equal(s.jobs[0].jobId, 'j1');
  assert.equal(s.jobs[0].status, 'embedding');
  assert.equal(api.statusLabel(s.jobs[0].status), '正在生成向量');
});

test('formatBytes produces readable sizes', () => {
  assert.equal(api.formatBytes(0), '');
  assert.equal(api.formatBytes(512), '512 B');
  assert.equal(api.formatBytes(2048), '2.0 KB');
  assert.equal(api.formatBytes(3 * 1024 * 1024), '3.0 MB');
});

test('a stopped service is told apart from an error the service explains', async t => {
  const reply = (body, status) => t.mock.method(globalThis, 'fetch', async () => new Response(body, { status }));
  reply('', 500);
  await assert.rejects(api.fetchKnowledgeStatus(), { name: 'KnowledgeUnavailableError' });
  reply('{"error":{"message":"知识库暂时不可用"}}', 503);
  await assert.rejects(api.fetchKnowledgeStatus(), { name: 'Error', message: '知识库暂时不可用' });
});
