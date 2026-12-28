import type { ProgressStep } from './types';

export type VoicePhase = 'idle' | 'muted' | 'listening' | 'thinking' | 'speaking';

/** 去除 Markdown、引用角标与链接语法，得到适合朗读与字幕展示的纯文本。 */
export function cleanForSpeech(input: string): string {
  return String(input ?? '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[(\d+)\]\(#?[0-9a-z-]+\)/gi, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    // 正文里的引用标记是 [f7d40a48]，偶尔是 [1]，不能念出来
    .replace(/\s*\[\d{1,2}(?:[、,，\s]+\d{1,2})*\]/g, '')
    .replace(/\s*\[[0-9a-f]{8}(?:[、,，\s]+[0-9a-f]{8})*\]/gi, '')
    .replace(/（\s*[0-9a-f]{8}\s*(?:[、,，\s]+\s*[0-9a-f]{8}\s*)*）/gi, '')
    .replace(/\(\s*[0-9a-f]{8}\s*\)/gi, '')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/^\s*(?:[-*•]|\d+[.、)])\s+/gm, '')
    // 网址逐字念没有意义；电话和网络名里的横线会被念成“到”
    .replace(/https?:\/\/[^\s，。；、）)]+/g, '文字里的网址')
    .replace(/(\d{3,4})-(\d{7,8})(?!\d)/g, '$1，$2')
    .replace(/([A-Za-z0-9])[-_](?=[A-Za-z])/g, '$1 ')
    .replace(/(\*\*|__)([\s\S]*?)\1/g, '$2')
    .replace(/(\*|_)([^*\n]+)\1/g, '$2')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\*\*|__/g, '')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n+/g, ' ')
    .replace(/\s+([，。！？；：、])/g, '$1')
    .replace(/([\u4e00-\u9fa5])\s+([\u4e00-\u9fa5])/g, '$1$2')
    .trim();
}

/** 按句末标点切分为短句数组（保留标点），过滤空片段。 */
export function splitSentences(text: string): string[] {
  const clean = text.replace(/\s+/g, ' ').trim();
  if (!clean) return [];
  const parts = clean.match(/[^。！？!?]+[。！？!?]?/g) ?? [clean];
  return parts.map(s => s.trim()).filter(Boolean);
}

/** 当前字幕只展示 1~2 句精简结论：若相邻下一句较短则合并为两句。 */
export function currentSubtitlePair(sentences: string[], index: number, maxChars = 44): string {
  if (!sentences.length) return '';
  const first = sentences[Math.min(index, sentences.length - 1)] ?? '';
  const next = sentences[index + 1] ?? '';
  if (next && first.length + next.length <= maxChars) return first + next;
  return first;
}

export interface FactSegment {
  text: string;
  fact: boolean;
}

/**
 * 将关键事实（金额、时间、人数、页码、日期等数值信息）标出，字幕中以 var(--btn-primary) 高亮。
 */
export function splitFactHighlights(text: string): FactSegment[] {
  if (!text) return [];
  const pattern = /(\d+(?:\.\d+)?(?:[:：/－-]\d+(?:\.\d+)?)?\s*(?:元|块|角|人|名|个|条|次|页|号|号楼|层|室|点|时|分|秒|岁|年|月|日|周|%|％|折|米|公里|间)?)/g;
  const out: FactSegment[] = [];
  let last = 0;
  for (const m of text.matchAll(pattern)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push({ text: text.slice(last, idx), fact: false });
    out.push({ text: m[0], fact: true });
    last = idx + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), fact: false });
  return out;
}

/** 字幕最多展示单行可读短句，避免用户连续口述时长段落堆叠。 */
export function clipSubtitle(text: string, maxChars = 48): string {
  const clean = text.replace(/\s+/g, ' ').trim();
  if (Array.from(clean).length <= maxChars) return clean;
  return '…' + Array.from(clean).slice(-maxChars).join('');
}

/** 从真实工具调用步骤中提取一条动作提示（如 检索：创课工坊），无真实参数时不编造。 */
export function describeVoiceAction(steps: ProgressStep[]): string {
  for (let i = steps.length - 1; i >= 0; i--) {
    const s = steps[i];
    if (s.status !== 'start' && !s.tool) continue;
    const args = s.args ?? {};
    const raw = args.query ?? args.q ?? args.keyword ?? args.keywords ?? args.question ?? args.topic;
    if (typeof raw === 'string' && raw.trim()) {
      const clean = raw.replace(/\s+/g, ' ').trim().slice(0, 28);
      return `检索：${clean}`;
    }
  }
  return '';
}

/**
 * 判断识别到的话是不是小塔自己的声音（外放时麦克风会收到）。
 * 识别回声时常有个别字不同，所以看相邻两字的重合比例，而不要求完全一致。
 * 比例不能太低：用户追问时常会重复回答里的词。
 */
export function isEchoOfSpeech(candidate: string, speakingText: string): boolean {
  const norm = (s: string) => s.replace(/[^\p{L}\p{N}]/gu, '').toLowerCase();
  const c = norm(candidate);
  const spoken = norm(speakingText);
  if (c.length < 2) return true;
  let hits = 0;
  for (let i = 0; i < c.length - 1; i++) if (spoken.includes(c.slice(i, i + 2))) hits++;
  return hits / (c.length - 1) >= 0.8;
}

/** 从还在生成的回答里取出已经说完整的句子，done 为真时连最后没有标点的半句也算。 */
export function readySentences(streamText: string, done: boolean): string[] {
  const end = done ? streamText.length : Math.max(...['。', '！', '？', '!', '?'].map(p => streamText.lastIndexOf(p))) + 1;
  // 去掉引用后可能只剩标点，不能拿去朗读
  return splitSentences(cleanForSpeech(streamText.slice(0, end))).filter(s => /[\p{L}\p{N}]/u.test(s));
}

/** 取出排队的句子接成一段一起合成，语气才连贯。第一句总会取出，之后不超过 maxChars。 */
export function takePassage(queue: string[], maxChars = 120): string {
  let passage = queue.shift() ?? '';
  while (queue.length && passage.length + queue[0].length <= maxChars) passage += queue.shift();
  return passage;
}
