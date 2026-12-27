import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'vite';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const server = await createServer({ root, server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
const api = await server.ssrLoadModule('/src/evidence.ts');

test.after(() => server.close());

test('cleanMetaText strips bold, headings, links and backticks', () => {
  assert.equal(api.cleanMetaText('**新进教工办理校园卡**'), '新进教工办理校园卡');
  assert.equal(api.cleanMetaText('## 第一章 **总则** > `申请条件`'), '第一章 总则 > 申请条件');
  assert.equal(api.cleanMetaText('详见[学生手册](https://example.com)说明'), '详见学生手册说明');
});

test('extractKeywords segments Chinese query into meaningful multi-char terms', () => {
  const words = api.extractKeywords('校园卡丢失补办流程');
  assert.ok(words.includes('补办'), `expected 补办 in ${words}`);
  assert.ok(words.includes('校园卡') || words.includes('校园'), `expected 校园卡 in ${words}`);
  assert.ok(!words.includes('补') && !words.includes('卡'), `single chars must not be highlighted: ${words}`);
  const words2 = api.extractKeywords('工本费与挂失手续怎么办？');
  assert.ok(words2.includes('工本费'), `expected 工本费 in ${words2}`);
  assert.ok(words2.includes('挂失'), `expected 挂失 in ${words2}`);
});

test('splitKeywordHighlights marks longest keywords without overlap', () => {
  const segs = api.splitKeywordHighlights('校园卡丢失后请及时挂失并补办新卡。', ['校园卡', '丢失', '补办', '挂失']);
  assert.deepEqual(segs.filter(s => s.mark).map(s => s.text), ['校园卡', '丢失', '挂失', '补办']);
  assert.equal(segs.map(s => s.text).join(''), '校园卡丢失后请及时挂失并补办新卡。');
});

test('buildEvidenceModel returns independent cards with stripped extension and no label text', () => {
  const model = api.buildEvidenceModel([
    {
      ref: 'a1b2c3d4', title: '知识库原文', tool: 'search_knowledge', detail: '本地知识库',
      fields: [
        { path: 'query', label: '检索内容', value: '校园卡丢失补办流程', unit: '' },
        { path: 'passages.0.file_name', label: '文档', value: '校园卡使用手册.pdf', unit: '' },
        { path: 'passages.0.page', label: '页码', value: 3, unit: '' },
        { path: 'passages.0.section', label: '章节', value: '**第三章 卡务管理**', unit: '' },
        { path: 'passages.0.text', label: '原文', value: '校园卡补办正文。', unit: '' },
        { path: 'passages.1.file_name', label: '文档', value: '常见问题解答.html', unit: '' },
        { path: 'passages.1.section', label: '章节', value: '挂失与补办', unit: '' },
        { path: 'passages.1.text', label: '原文', value: '自助挂失即可。', unit: '' },
      ],
    },
  ]);
  assert.deepEqual(model.queries, ['校园卡丢失补办流程']);
  assert.equal(model.cards.length, 2);
  // 旧对话里几个片段共用一个引用，编号与正文的 [1] 一致
  assert.deepEqual(model.cards.map(c => c.index), [1, 1]);
  assert.equal(model.cards[0].title, '校园卡使用手册');
  assert.equal(model.cards[0].fullTitle, '校园卡使用手册.pdf');
  assert.equal(model.cards[0].ext, 'PDF');
  assert.equal(model.cards[0].section, '第三章 卡务管理');
  assert.equal(model.cards[0].page, '3');
  assert.equal(model.cards[1].ext, 'HTML');
  assert.equal(model.cards[1].page, null);
  assert.equal(model.cards[1].title, '常见问题解答');
});

test('each cited passage keeps its own number and reference', () => {
  const passage = (ref, name, text) => ({
    ref, title: '知识库原文', tool: 'search_knowledge', detail: '本地知识库',
    fields: [
      { path: 'file_name', label: '文档', value: name, unit: '' },
      { path: 'page', label: '页码', value: 14, unit: '' },
      { path: 'text', label: '原文', value: text, unit: '' },
      { path: 'query', label: '检索内容', value: '补卡费用', unit: '' },
    ],
  });
  const model = api.buildEvidenceModel([
    passage('aaaa1111', '办法.pdf', '工本费 20 元。'), passage('bbbb2222', '办法.pdf', '卡片作废。'),
  ]);
  assert.deepEqual(model.queries, ['补卡费用']);
  assert.deepEqual(model.cards.map(c => [c.index, c.ref, c.title, c.page, c.body]), [
    [1, 'aaaa1111', '办法', '14', '工本费 20 元。'], [2, 'bbbb2222', '办法', '14', '卡片作废。'],
  ]);
});

test('htmlFragmentToText converts messy HTML table chunks into clean row lines without tags', () => {
  const messy = `<table> <tbody> <tr> <td><p><strong><strong>无线网络信号</strong></strong></p></td> <td> <p><strong>服务类型</strong></p> </td><p><strong>认证方式</strong></p></td> <p><strong>服务说明</strong></p></td> </tr> <tr> <td rowspan="2">SCUEC</td> <td><p>教职工</p></td> <td rowspan="2">网页(Portal)认证</td> <td><p>具有学校统一分配的工/学号&amp;密码登录&nbsp;。</p></td> </tr> </tbody> </table>`;
  const out = api.cleanBodyText(messy);
  assert.ok(!/[<>]|table|tbody|<strong/i.test(out), `tags must be removed, got: ${out}`);
  assert.ok(out.includes('无线网络信号 ｜ 服务类型 ｜ 认证方式 ｜ 服务说明'), out);
  assert.ok(out.includes('SCUEC ｜ 教职工 ｜ 网页(Portal)认证 ｜ 具有学校统一分配的工/学号&密码登录 。'), out);
  const lines = out.split('\n');
  assert.equal(lines.length, 2);

  const normal = api.cleanBodyText('正常纯文本 **加粗** 内容，保持 a < b 不被误删。');
  assert.equal(normal, '正常纯文本 加粗 内容，保持 a < b 不被误删。');
});

test('extractHtmlTable returns structured rows with spans and strips scripts/handlers', () => {
  const raw = `<table onclick="alert(1)"><thead><tr><th>信号</th><th>类型</th></tr></thead><tbody>
    <tr><td rowspan="2">SCUEC</td><td><strong>教职工</strong></td></tr>
    <tr><td><p>学生</p><script>alert(2)</script></td></tr>
  </tbody></table>`;
  const rows = api.extractHtmlTable(raw);
  assert.ok(rows);
  assert.equal(rows.length, 3);
  assert.equal(rows[0].header, true);
  assert.equal(rows[1].cells[0].text, 'SCUEC');
  assert.equal(rows[1].cells[0].rowSpan, 2);
  assert.equal(rows[2].cells.length, 1);
  assert.equal(rows[2].cells[0].text, '学生');
  assert.equal(api.extractHtmlTable('普通纯文本没有表格'), null);
});

test('tables keep empty cells aligned and never hide surrounding text', () => {
  const table = '<table><tr><th>名称</th><th>对象</th><th>说明</th></tr><tr><td>A</td><td></td><td>第三列</td></tr></table>';
  assert.deepEqual(api.extractHtmlTable(table)[1].cells.map(c => c.text), ['A', '', '第三列']);
  assert.equal(api.extractHtmlTable('表前说明。' + table), null);
  assert.match(api.htmlFragmentToText('表前说明。' + table), /表前说明。[\s\S]*第三列/);
});
