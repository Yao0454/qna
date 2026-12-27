import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'vite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const server = await createServer({ root, server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
const { defaultTitle, hasDefaultTitle, titleAttempt, titleMessages } = await server.ssrLoadModule('/src/titles.ts');
test.after(() => server.close());

const turn = (question, text, extra = {}) => ({ id: question, question, text, ...extra });
const session = (title, ...turns) => ({ id: 's', title, turns });

test('only untouched titles are summarized', () => {
  const asked = turn('校园卡补卡多少钱？', '20 元');
  assert.deepEqual(titleMessages(session('校园卡补卡多少钱？', asked)), [
    { role: 'user', content: '校园卡补卡多少钱？' }, { role: 'assistant', content: '20 元' },
  ]);
  assert.equal(titleMessages(session('我改的名字', asked)), null);
  assert.equal(hasDefaultTitle(session('长'.repeat(48), turn('长'.repeat(60), '答'))), true);
});

test('unfinished, failed and image-only turns wait', () => {
  assert.equal(titleMessages(session('问', turn('问', '答到一半', { pending: true }))), null);
  assert.equal(titleMessages(session('问', turn('问', '', { error: '失败' }))), null);
  const image = turn('', '图片已收到', { image: { id: '1', name: 'a.png' } });
  assert.equal(defaultTitle(image), 'a.png');
  assert.equal(titleMessages(session('a.png', image)), null);
  assert.equal(titleMessages(session('')), null);
  // 语音打断后原提问被移除，标题要能换成合并后的新提问
  assert.equal(hasDefaultTitle(session('半句话')), true);
});

test('a greeting is retried only while early turns are added', () => {
  const turns = ['你好', '补卡', '挂失', '副卡'].map(q => turn(q, '答'));
  const keys = [1, 2, 3, 4].map(n => titleAttempt(session('你好', ...turns.slice(0, n))));
  assert.equal(new Set(keys).size, 3);
  assert.equal(titleMessages(session('你好', ...turns)).length, 6);
  assert.notEqual(titleAttempt(session('你好', turns[0])), titleAttempt(session('补卡', turns[1])));
});
