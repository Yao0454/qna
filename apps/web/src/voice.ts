import type { ProgressStep } from './types';

/** 语音模式专属系统指令（按需求原文绑定到 mode === 'voice'）。 */
export const VOICE_SYSTEM_PROMPT =
  '当前为语音对话模式。请像和同学面对面说话一样，直接给出核心答案，严禁使用 Markdown 列表、编号、括号注释或长篇大论。' +
  '每次回复严格控制在 2~3 句、60 字以内，只保留最关键的结论（如地点、时间、人数、费用）；' +
  '其余次要细节（如电话、长流程）用一句简短的追问收尾，例如‘需要预约电话的话可以告诉我’。';

export type VoicePhase = 'idle' | 'muted' | 'listening' | 'thinking' | 'speaking';

/** 附加在最后一条用户消息内的语音短回复指令（兼容不开放 system 角色/额外 mode 字段的后端）。 */
export function withVoiceInstruction(question: string): string {
  const q = question.trim();
  return `${q}\n\n【语音对话要求】${VOICE_SYSTEM_PROMPT}`;
}

/** 去除 Markdown、引用角标与链接语法，得到适合朗读与字幕展示的纯文本。 */
export function cleanForSpeech(input: string): string {
  return String(input ?? '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[(\d+)\]\(#?[0-9a-z-]+\)/gi, '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    // 正文里的引用标记是 [f7d40a48]，不能念出来
    .replace(/\s*\[[0-9a-f]{8}(?:[、,，\s]+[0-9a-f]{8})*\]/gi, '')
    .replace(/（\s*[0-9a-f]{8}\s*(?:[、,，\s]+\s*[0-9a-f]{8}\s*)*）/gi, '')
    .replace(/\(\s*[0-9a-f]{8}\s*\)/gi, '')
    .replace(/^\s{0,3}#{1,6}\s+/gm, '')
    .replace(/^\s*(?:[-*•]|\d+[.、)])\s+/gm, '')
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

/** 判断打断候选是否为 TTS 自身回声（避免扬声器外放误触发 barge-in）。 */
export function isEchoOfSpeech(candidate: string, speakingText: string): boolean {
  const norm = (s: string) => s.replace(/[^\p{L}\p{N}]/gu, '');
  const c = norm(candidate);
  const sp = norm(speakingText);
  if (!c || c.length < 2) return true;
  return Boolean(sp && sp.includes(c));
}

// ---- Web Speech API 最小类型声明（避免依赖 lib.dom 是否内置 SpeechRecognition） ----

export interface SpeechAlternativeLike { transcript: string; confidence?: number }
export interface SpeechResultLike { isFinal: boolean; length: number; 0: SpeechAlternativeLike }
export interface SpeechEventLike { resultIndex: number; results: { length: number; [i: number]: SpeechResultLike } }

export interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start(): void;
  stop(): void;
  abort(): void;
  onstart: (() => void) | null;
  onend: (() => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onresult: ((event: SpeechEventLike) => void) | null;
  onaudiostart?: (() => void) | null;
  onspeechstart?: (() => void) | null;
  onspeechend?: (() => void) | null;
}

export function createSpeechRecognition(): SpeechRecognitionLike | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  const Ctor = w.SpeechRecognition ?? w.webkitSpeechRecognition;
  return Ctor ? new Ctor() : null;
}

export function supportsSpeechSynthesis(): boolean {
  return typeof window !== 'undefined' && typeof window.speechSynthesis !== 'undefined' && typeof window.SpeechSynthesisUtterance !== 'undefined';
}

export function pickChineseVoice(): SpeechSynthesisVoice | null {
  if (!supportsSpeechSynthesis()) return null;
  const voices = window.speechSynthesis.getVoices();
  return voices.find(v => /zh[-_]CN/i.test(v.lang) && /Xiaoxiao|Yunxi|Tingting|Mei|Google/i.test(v.name))
    ?? voices.find(v => /^zh/i.test(v.lang))
    ?? null;
}
