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
  rawBody?: string;   // 原始未清洗正文（用于检测并安全渲染 HTML 表格）
}

export interface HtmlTableCell {
  text: string;
  colSpan?: number;
  rowSpan?: number;
  th?: boolean;
}

export interface HtmlTableRow {
  header: boolean;
  cells: HtmlTableCell[];
}

/**
 * 从原始知识库切片中提取第一张 HTML 表格的行列结构（用于安全渲染真正的 <table>）。
 * 按 <tr> 分行、按 </td>/</th> 切单元格，兼容解析器产生的嵌套 <strong><strong> 与错位 </td><p>…</td> 标签。
 * 仅返回纯文本与合并跨度数值，不返回任何标签或属性字符串，交由 React 元素渲染，零 XSS。
 */
export function extractHtmlTable(raw: string): HtmlTableRow[] | null {
  const input = String(raw ?? '');
  if (!/<table\b/i.test(input)) return null;
  const tableMatch = /<table\b[^>]*>([\s\S]*?)<\/table>/i.exec(input);
  if (!tableMatch) return null;
  // 表格之外还有文字时改用纯文本展示，否则那部分原文会看不到
  if (plainFragment(input.replace(tableMatch[0], ' '))) return null;
  const tableHtml = tableMatch[1];

  const clampSpan = (v: string | undefined) => {
    const n = Number(v);
    return Number.isInteger(n) && n >= 1 && n <= 20 ? n : undefined;
  };

  const rows: HtmlTableRow[] = [];
  const trMatches = [...tableHtml.matchAll(/<tr\b([^>]*)>([\s\S]*?)<\/tr>/gi)];
  trMatches.forEach((m, rowIdx) => {
    const rowInner = m[2];
    const cells: HtmlTableCell[] = [];
    const rowHasTh = /<th\b/i.test(rowInner);
    for (const seg of rowInner.split(/<\/t[dh]\s*>/i)) {
      const openMatches = [...seg.matchAll(/<(t[dh])\b([^>]*)>/gi)];
      const lastOpen = openMatches[openMatches.length - 1];
      const content = lastOpen ? seg.slice((lastOpen.index ?? 0) + lastOpen[0].length) : seg;
      // 若单元格内有多段 <p>/<li>，逐段清洗后用换行连接
      const blocks = content
        .split(/<br\s*\/?>|<\/p>\s*(?=<p\b)|<\/li>\s*(?=<li\b)/i)
        .map(b => plainFragment(b))
        .filter(Boolean);
      const text = blocks.join('\n').replace(/[\s｜|:：-]+$/g, '').trim();
      // 空单元格也要占位，否则后面的列会错位
      if (!text && !lastOpen) continue;
      const tagName = lastOpen?.[1]?.toLowerCase() ?? '';
      const attrs = lastOpen?.[2] ?? '';
      const colspan = clampSpan(/\bcolspan\s*=\s*["']?(\d+)/i.exec(attrs)?.[1]);
      const rowspan = clampSpan(/\browspan\s*=\s*["']?(\d+)/i.exec(attrs)?.[1]);
      cells.push({
        text,
        ...(tagName === 'th' ? { th: true } : {}),
        ...(colspan ? { colSpan: colspan } : {}),
        ...(rowspan ? { rowSpan: rowspan } : {}),
      });
    }
    if (!cells.length) return;
    const inThead = /<thead\b[\s\S]*<\/thead>/i.test(tableHtml.slice(0, (m.index ?? 0)));
    const header = rowHasTh || inThead || (rowIdx === 0 && /<strong>|<b>/i.test(rowInner));
    rows.push({ header, cells });
  });

  return rows.length ? rows : null;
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

const HTML_TAG_HINT = /<\/?(?:table|thead|tbody|tfoot|tr|td|th|p|div|strong|br|ul|ol|li|h[1-6])(?:\s[^>]*)?>/i;

function decodeEntities(s: string): string {
  return s
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#0*39;|&apos;/gi, "'")
    .replace(/&#(\d+);/g, (_, code) => {
      const n = Number(code);
      return Number.isFinite(n) && n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : '';
    });
}

function plainFragment(s: string): string {
  const withoutScripts = s.replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, ' ');
  return decodeEntities(withoutScripts.replace(/<[^>]+>/g, '')).replace(/[\s\u00a0]+/g, ' ').trim();
}

/**
 * 将知识库切片中残留的 HTML（如 HTML 文档入库切出的 <table> 原文）转成干净的纯文本多行结构。
 * 不开 innerHTML、不走 dangerouslySetInnerHTML，返回字符串交给 React 文本节点渲染，零 XSS 风险。
 * 表格按 </td>/</th> 切分单元格，兼容解析器产生的嵌套 <strong><strong> 或错位 </td><p>…</td> 标签。
 */
export function htmlFragmentToText(input: string): string {
  const raw = String(input ?? '');
  if (!HTML_TAG_HINT.test(raw)) return raw;
  let text = raw.replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, ' ');

  text = text.replace(/<table\b[^>]*>[\s\S]*?<\/table>/gi, tableHtml => {
    const rows: string[] = [];
    for (const rowMatch of tableHtml.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/gi)) {
      const cells: string[] = [];
      for (const cellSeg of rowMatch[1].split(/<\/t[dh]\s*>/i)) {
        const c = plainFragment(cellSeg).replace(/^[\s｜|:：-]+|[\s｜|:：-]+$/g, '').trim();
        if (c) cells.push(c);
      }
      if (cells.length) rows.push(cells.join(' ｜ '));
    }
    return rows.length ? `\n${rows.join('\n')}\n` : `\n${plainFragment(tableHtml)}\n`;
  });

  text = text
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/?(?:p|div|ul|ol|h[1-6])\b[^>]*>/gi, '\n')
    .replace(/<li\b[^>]*>/gi, '\n• ');

  return text
    .split('\n')
    .map(line => plainFragment(line).replace(/^[\s|｜]+|[\s|｜]+$/g, '').trim())
    .filter(Boolean)
    .join('\n');
}

export function cleanBodyText(input: string): string {
  return cleanMetaText(htmlFragmentToText(String(input ?? '')).replace(/\r\n?/g, '\n'))
    .replace(/\n{2,}/g, '\n');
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

  const rawCards: { index: number; ref: string; rawDoc: string; fallbackTitle: string; section: string; page: string | null; body: string; rawBody: string }[] = [];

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
      let rawBody = '';
      for (const f of list) {
        const val = String(f.value ?? '');
        if (!val.trim()) continue;
        if (DOC_LABELS.has(f.label) || /(?:^|\.)file_?name$/i.test(f.path)) rawDoc = cleanMetaText(val);
        else if (SECTION_LABELS.has(f.label) || /(?:^|\.)section$/i.test(f.path)) section = cleanMetaText(val);
        else if (PAGE_LABELS.has(f.label) || /(?:^|\.)page$/i.test(f.path)) page = val.replace(/[页\s]/g, '').trim() || null;
        else if (BODY_LABELS.has(f.label) || /(?:^|\.)(?:text|content)$/i.test(f.path)) { body = cleanBodyText(val); rawBody = val; }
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
        rawBody: rawBody || item.detail || '',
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
        rawBody: item.detail || '',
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
      rawBody: r.rawBody,
    };
  });

  return { queries, cards };
}
