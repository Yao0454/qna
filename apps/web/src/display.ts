import type { Citation } from './types';

// 为 MCP 工具登记面向用户的名称，处理过程和正文会用它替换工具名。
export const TOOL_LABELS: Record<string, string> = {
  search_knowledge: '检索知识库',
  list_documents: '查看已入库文档',
  list_source_files: '查看资料目录',
  ingest_documents: '提交资料入库',
  get_ingest_status: '查询入库进度',
};

export function reportText(text: string, citations: Citation[]) {
  function reference(ref: string) {
    const index = citations.findIndex(citation => citation.ref === ref);
    return index < 0 ? undefined : `[${index + 1}](#${ref})`;
  }
  function references(original: string, refs: string) {
    const links = refs.split(/[、，,\s]+/).map(reference);
    return links.every(Boolean) ? links.join('') : original;
  }
  const names = Object.keys(TOOL_LABELS);
  const labelled = names.length ? text.replace(
    new RegExp('(?:调用\\s*)?`?\\b(' + names.join('|') + ')\\b(?:\\([^()\\n]*\\))?`?', 'g'),
    (_, name: string) => TOOL_LABELS[name],
  ) : text;
  return labelled
    .replace(/\[([a-f0-9]{8})\]\(#ref_id\)/g, references)
    // 模型偶尔给标记多套一层：[1](cite:[1](#aabb1234))
    .replace(/\[\d+\]\([^()\[\]\n]*(\[\d+\]\(#[a-f0-9]{8}\))\)/g, '$1')
    // 序号以引用列表为准，模型自己写的数字可能与证据面板对不上
    .replace(/\[\d+\]\(#([a-f0-9]{8})\)/g, references)
    // 模型偶尔漏写井号：[1](aabb1234)
    .replace(/\[[^\]\n]*\]\(([a-f0-9]{8})\)/g, references)
    .replace(/\[([a-f0-9]{8}(?:[、，,\s]+[a-f0-9]{8})+)\](?!\()/g, references)
    .replace(/[（(](?:(?:引用|图)[：:]?\s*)?([a-f0-9]{8}(?:[、，,\s]+[a-f0-9]{8})*)[）)]/g, references)
    .replace(/\[([a-f0-9]{8})\](?!\()/g, references);
}
