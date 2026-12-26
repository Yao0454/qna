import type { Citation, EvidenceField } from './types';

export interface EvidenceCardData {
  key: string;
  ref: string;
  index: number;      // 与正文 [n] 相同的引用编号
  fullTitle: string;  // 含扩展名的完整标题（用于悬停提示）
  title: string;      // 去掉 .pdf/.html 等后缀的展示标题
  ext: string | null; // PDF / DOCX / HTML ...
  section: string;    // 清洗后的章节路径（无裸露 Markdown 符号）
  page: string | null;// 页码数字（渲染为「第 N 页」，无页码则为 null）
  body: string;       // 清洗后的原文正文
}

export interface EvidenceModel {
  queries: string[];
  cards: EvidenceCardData[];
}

/** 清洗短元数据中的 Markdown 标记（**加粗**、# 标题、`代码`、[链接](url)）。 */
export function cleanMetaText(input: string): string {
  return String(input ?? '')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/\*\*([\s\S]*?)\*\*/g, '$1')
    .replace(/__([\s\S]*?)__/g, '$1')
    .replace(/\*([^*\n]+)\*/g, '$1')
    .replace(/_([^_\n]+)_/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\*\*/g, '')
    .replace(/[ \t]+/g, ' ')
    .trim();
}

export function cleanBodyText(input: string): string {
  return cleanMetaText(String(input ?? '').replace(/\s+/g, ' '));
}

const STOPWORDS = new Set([
  '的', '了', '是', '在', '和', '与', '或', '及', '等', '什么', '怎么', '如何', '请问', '一下',
  '哪些', '怎样', '怎么办', '进行', '相关', '有关', '需要', '可以', '是否', '有没有', '介绍', '流程',
]);
const RUN_BREAK_CHARS = new Set(['的', '了', '是', '在', '和', '与', '或', '及', '等', '请', '问', '怎', '么', '如', '何', '哪', '些', '有', '没']);

/**
 * 从检索词提取用于正文 <mark> 高亮的关键词。
 * 先按空白和标点切分；中文片段借助 Intl.Segmenter 粗分词后，合并相邻单字成词（如 补+办→补办、工+本+费→工本费），
 * 并将紧跟两字词后的单字并入（如 校园+卡→校园卡），避免把单字或跨词碎片拿去乱高亮。
 */
export function extractKeywords(query: string): string[] {
  const clean = cleanBodyText(query);
  if (!clean) return [];
  const collected: string[] = [];
  const add = (raw: string) => {
    const w = raw.trim();
    if (w.length < 2 || STOPWORDS.has(w)) return;
    if (!/[\p{L}\p{N}]/u.test(w)) return;
    if (!collected.includes(w)) collected.push(w);
  };

  const segments = clean.split(/[\s,，。、；;：:?？!！（）()[\]【】"“”'‘’/\\|]+/).filter(Boolean);
  for (const chunk of segments) {
    if (/^[\x20-\x7e]+$/.test(chunk)) {
      for (const word of chunk.split(/[^a-zA-Z0-9_-]+/).filter(Boolean)) add(word);
      continue;
    }
    if (typeof Intl !== 'undefined' && 'Segmenter' in Intl) {
      const seg = new Intl.Segmenter('zh-CN', { granularity: 'word' });
      const parts = [...seg.segment(chunk)].filter(s => s.isWordLike).map(s => s.segment);
      let i = 0;
      while (i < parts.length) {
        const part = parts[i];
        if ([...part].length === 1 && !RUN_BREAK_CHARS.has(part)) {
          let j = i;
          const run: string[] = [];
          while (j < parts.length && [...parts[j]].length === 1 && !RUN_BREAK_CHARS.has(parts[j])) {
            run.push(parts[j]);
            j++;
          }
          if (run.length >= 2) {
            add(run.join(''));
            i = j;
            continue;
          }
          const prev = collected.at(-1);
          if (prev && [...prev].length === 2) {
            collected[collected.length - 1] = prev + run[0];
          }
          i = j;
          continue;
        }
        add(part);
        i++;
      }
      if ([...chunk].length <= 3) add(chunk);
    } else {
      add(chunk);
    }
  }

  // 正则匹配阶段已按长度降序做最长优先，这里保留全部有效词，只去重并限流
  return collected.sort((a, b) => b.length - a.length).slice(0, 12);
}

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

export interface TextSegment {
  text: string;
  mark: boolean;
}

/** 将原文切分为普通片段与高亮片段（正则 alternation 按长度降序，确保最长词优先）。 */
export function splitKeywordHighlights(text: string, keywords: string[]): TextSegment[] {
  if (!keywords.length || !text) return [{ text, mark: false }];
  const pattern = new RegExp(keywords.map(escapeRegExp).sort((a, b) => b.length - a.length).join('|'), 'gi');
  const out: TextSegment[] = [];
  let last = 0;
  for (const m of text.matchAll(pattern)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push({ text: text.slice(last, idx), mark: false });
    out.push({ text: m[0], mark: true });
    last = idx + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), mark: false });
  return out;
}

function stripExt(name: string): { stem: string; ext: string | null } {
  const m = /^(.*)\.([a-z0-9]{2,5})$/i.exec(name.trim());
  if (!m) return { stem: name.trim(), ext: null };
  return { stem: m[1], ext: m[2].toUpperCase() };
}

const QUERY_LABELS = new Set(['检索内容', '查询', '检索词']);
const DOC_LABELS = new Set(['文档', '文档名', '文件名', '文件', '来源文件']);
const SECTION_LABELS = new Set(['章节', '章节路径', '小节']);
const PAGE_LABELS = new Set(['页码']);
const BODY_LABELS = new Set(['原文', '内容', '正文', '片段', '片段内容']);

interface PassageGroup {
  order: number;
  fields: EvidenceField[];
}

export function buildEvidenceModel(citations: Citation[] | undefined): EvidenceModel {
  const queries: string[] = [];
  const pushQuery = (value: unknown) => {
    const q = cleanBodyText(String(value ?? ''));
    if (q && !queries.includes(q)) queries.push(q);
  };

  const rawCards: { index: number; ref: string; rawDoc: string; fallbackTitle: string; section: string; page: string | null; body: string }[] = [];

  (citations ?? []).forEach((item, position) => {
    const index = position + 1;
    const fields = item.fields ?? [];
    for (const f of fields) if (QUERY_LABELS.has(f.label) || f.path === 'query') pushQuery(f.value);

    const groups = new Map<number, PassageGroup>();
    const singles: EvidenceField[] = [];
    for (const f of fields) {
      if (QUERY_LABELS.has(f.label) || f.path === 'query') continue;
      const m = /^[a-zA-Z_][\w]*\.(\d+)\.([\w]+)$/.exec(f.path);
      if (m) {
        const idx = Number(m[1]);
        if (!groups.has(idx)) groups.set(idx, { order: idx, fields: [] });
        groups.get(idx)!.fields.push(f);
      } else {
        singles.push(f);
      }
    }

    const consume = (list: EvidenceField[]) => {
      let rawDoc = '';
      let section = '';
      let page: string | null = null;
      let body = '';
      for (const f of list) {
        const val = String(f.value ?? '');
        if (!val.trim()) continue;
        if (DOC_LABELS.has(f.label) || /(?:^|\.)file_?name$/i.test(f.path)) rawDoc = cleanMetaText(val);
        else if (SECTION_LABELS.has(f.label) || /(?:^|\.)section$/i.test(f.path)) section = cleanMetaText(val);
        else if (PAGE_LABELS.has(f.label) || /(?:^|\.)page$/i.test(f.path)) page = val.replace(/[页\s]/g, '').trim() || null;
        else if (BODY_LABELS.has(f.label) || /(?:^|\.)(?:text|content)$/i.test(f.path)) body = cleanBodyText(val);
      }
      if (!rawDoc && !section && !body) return;
      rawCards.push({
        index,
        ref: item.ref,
        rawDoc,
        fallbackTitle: cleanMetaText(item.title || '参考来源'),
        section,
        page,
        body: body || cleanBodyText(item.detail || ''),
      });
    };

    const ordered = [...groups.values()].sort((a, b) => a.order - b.order);
    if (ordered.length) {
      for (const g of ordered) consume(g.fields);
    } else if (singles.length) {
      consume(singles);
    } else {
      rawCards.push({
        index,
        ref: item.ref,
        rawDoc: '',
        fallbackTitle: cleanMetaText(item.title || '参考来源'),
        section: '',
        page: null,
        body: cleanBodyText(item.detail || ''),
      });
    }
  });

  const cards: EvidenceCardData[] = rawCards.map((r, i) => {
    const fullTitle = r.rawDoc || r.fallbackTitle;
    const { stem, ext } = r.rawDoc ? stripExt(r.rawDoc) : { stem: r.fallbackTitle, ext: null };
    return {
      key: `${r.ref}-${i}`,
      ref: r.ref,
      index: r.index,
      fullTitle,
      title: stem || fullTitle,
      ext,
      section: r.section,
      page: r.page,
      body: r.body,
    };
  });

  return { queries, cards };
}
