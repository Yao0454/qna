import { useEffect, useMemo, useRef, useState } from 'react';
import type { Citation, Turn } from './types';
import remarkGfm from 'remark-gfm';
import ReportCode from './components/ReportCode';
import CodeBlock from './components/CodeBlock';
import './report.css';
import { Check, ChevronRight, CircleAlert, Copy, Layers, MessageCircleQuestion, Pencil, RotateCcw, ThumbsDown, ThumbsUp } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import { reportText } from './display';
import RunActivity from './components/RunActivity';
import { SentImage } from './components/ImageAttachment';
import { copyToClipboard } from './clipboard';

function CiteRef({ cite, label, onOpen }: { cite: Citation; label: React.ReactNode; onOpen: () => void }) {
  const triggerRef = useRef<HTMLButtonElement>(null);
  const cardRef = useRef<HTMLSpanElement>(null);
  function place() {
    const btn = triggerRef.current;
    const card = cardRef.current;
    if (!btn || !card) return;
    const rect = btn.getBoundingClientRect();
    const w = card.offsetWidth;
    const h = card.offsetHeight;
    // 以所在的滚动区域为界：打开证据面板后，对话区比窗口窄
    const area = btn.closest('.markdown-table, .chat-scroll')?.getBoundingClientRect();
    const center = rect.left + rect.width / 2;
    delete card.dataset.shift;
    delete card.dataset.below;
    if (center - w / 2 < (area?.left ?? 0) + 12) card.dataset.shift = 'start';
    else if (center + w / 2 > (area?.right ?? window.innerWidth) - 24) card.dataset.shift = 'end';
    if (rect.top < h + 14) card.dataset.below = 'true';
  }
  return <span className="cite-wrap">
    <button ref={triggerRef} className="citation" aria-label={'查看证据：' + cite.title} onClick={onOpen} onMouseEnter={place} onFocus={place}>{label}</button>
    <span ref={cardRef} className="cite-card" role="tooltip">
      <strong>{cite.title}</strong>
      {(cite.fields ?? []).slice(0, 3).map(f => <span key={f.path}>{f.label}：{f.value} {f.unit}</span>)}
    </span>
  </span>;
}

export function Mark({ large = false }) {
  return <span aria-hidden="true" className={large ? 'brand-mark large' : 'brand-mark'}><MessageCircleQuestion size={large ? 38 : 21} strokeWidth={large ? 2.5 : 2.2} /></span>;
}

interface MarkdownNode {
  type: string;
  value?: string;
  url?: string;
  children?: MarkdownNode[];
}

function inlineCitations(citations: Citation[]) {
  const numbers = new Map(citations.map(({ ref }, index) => [ref, index + 1]));
  return () => {
    function linkRefs(node: MarkdownNode): void {
      if (node.type === 'link' || node.type === 'linkReference' || !node.children) return;
      node.children = node.children.flatMap<MarkdownNode>(child => {
        if (child.type !== 'text' || !child.value) {
          linkRefs(child);
          return [child];
        }
        return child.value.split(/(\b[0-9a-f]{8}\b)/g).filter(Boolean).map(value => {
          const number = numbers.get(value);
          return number === undefined
            ? { type: 'text', value }
            : { type: 'link', url: '#' + value, children: [{ type: 'text', value: `[${number}]` }] };
        });
      });
    }
    return linkRefs;
  };
}

interface ConversationTurnProps {
  turn: Turn;
  running: boolean;
  onInspect: (turn: Turn, ref?: string) => void;
  onRetry?: () => void;
  onEdit?: (question: string) => void;
  onVote?: (vote: 'up' | 'down' | null) => void;
}

export function ConversationTurn({ turn, running, onInspect, onRetry, onEdit, onVote }: ConversationTurnProps) {
  const [copyStatus, setCopyStatus] = useState('');
  const [notice, setNotice] = useState('');
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(turn.question);
  const editField = useRef<HTMLTextAreaElement>(null);
  const vote = turn.vote ?? null;
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => { clearTimeout(timer.current); clearTimeout(noticeTimer.current); }, []);
  useEffect(() => {
    if (editing) {
      editField.current?.focus();
      editField.current?.setSelectionRange(editField.current.value.length, editField.current.value.length);
    }
  }, [editing]);
  function flashNotice(text: string) {
    setNotice(text);
    clearTimeout(noticeTimer.current);
    noticeTimer.current = setTimeout(() => setNotice(''), 2000);
  }
  async function copyQuestion() {
    try {
      await copyToClipboard(turn.question);
      flashNotice('已复制问题');
    } catch {
      flashNotice('复制失败');
    }
  }
  function startEdit() {
    setDraft(turn.question);
    setEditing(true);
  }
  function submitEdit() {
    const value = draft.trim();
    if (!value || !onEdit) return;
    setEditing(false);
    onEdit(value);
  }
  const citations = turn.citations ?? [];
  const visibleText = reportText(turn.text, citations);
  const latest = useRef({ turn, onInspect });
  latest.current = { turn, onInspect };
  const markdownComponents = useMemo(() => ({
    pre: ({ children }: { children?: React.ReactNode }) => <CodeBlock>{children}</CodeBlock>,
    table: ({ children }: { children?: React.ReactNode }) => <div className="markdown-table"><table>{children}</table></div>,
    code: ({ className, children }: { className?: string; children?: React.ReactNode }) => {
      const lang = className?.match(/(?:^|\s)language-([\w-]+)/)?.[1];
      return lang && typeof children === 'string'
        ? <ReportCode code={children} lang={lang} streaming={running} />
        : <code>{children}</code>;
    },
    a: ({ href, children }: { href?: string; children?: React.ReactNode }) => {
      const cite = citations.find(item => '#' + item.ref === href);
      const label = typeof children === 'string' && /^\d+$/.test(children) ? `[${children}]` : children;
      return cite
        ? <CiteRef cite={cite} label={label} onOpen={() => latest.current.onInspect(latest.current.turn, cite.ref)} />
        : <span>{children}</span>;
    },
  }), [citations, running]);
  async function copy() {
    try {
      await copyToClipboard(visibleText);
      setCopyStatus('已复制');
    } catch {
      setCopyStatus('复制失败，可选中正文复制');
    }
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopyStatus(''), 2200);
  }
  return <article className={'conversation-turn' + (turn.pending ? ' is-fresh' : '')}>
    <div className="user-message-block">
      {editing ? <div className="user-edit-box">
        <textarea ref={editField} rows={2} aria-label="编辑问题" value={draft} onChange={e => setDraft(e.target.value)} onKeyDown={e => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) { e.preventDefault(); submitEdit(); }
          if (e.key === 'Escape') { e.stopPropagation(); setEditing(false); }
        }} />
        <div className="user-edit-actions">
          <button type="button" onClick={() => setEditing(false)}>取消</button>
          <button type="button" className="user-edit-send" disabled={!draft.trim()} onClick={submitEdit}>发送</button>
        </div>
      </div> : <>
        <div className="user-message">{turn.image && <SentImage key={turn.image.id} image={turn.image} />}
          {turn.image && turn.imageInput === 'text_only' && <small className="image-model-note">当前模型仅支持文字</small>}
          {turn.question && <span>{turn.question}</span>}</div>
        {turn.question && !turn.pending && <div className="user-message-actions">
          <button type="button" onClick={() => void copyQuestion()} aria-label="复制问题" title="复制问题"><Copy size={13} /></button>
          {onEdit && <button type="button" onClick={startEdit} aria-label="编辑并重发" title="编辑并重发"><Pencil size={13} /></button>}
        </div>}
      </>}
    </div>
    <div className="assistant-head" aria-hidden="true"><Mark /></div>
    <RunActivity turn={turn} running={running} onEvidence={ref => onInspect(turn, ref)} />
    <div className="answer"><ReactMarkdown remarkPlugins={[remarkGfm, inlineCitations(citations)]} disallowedElements={['img']} components={markdownComponents}>{visibleText}</ReactMarkdown></div>
    {turn.error && <p className="status-line failure" role="alert"><CircleAlert size={15} />{turn.error}</p>}
    {turn.stopped && <p className="status-line">已停止生成</p>}
    {!turn.pending && !running && !!citations.length && <button className="artifact-card" onClick={() => onInspect(turn)}>
      <span className="artifact-icon"><Layers size={20} /></span><span><strong>查询证据</strong><small>{citations.length} 条来源</small></span><ChevronRight size={17} />
    </button>}
    {!running && <div className="response-actions">
      {turn.text && <button aria-label="复制回复" title="复制回复" onClick={copy}>{copyStatus === '已复制' ? <Check size={15} /> : <Copy size={15} />}</button>}
      {!!turn.text && <><button aria-label="有帮助" title="有帮助" aria-pressed={vote === 'up'} onClick={() => { const next = vote === 'up' ? null : 'up'; onVote?.(next); flashNotice(next ? '已记录反馈' : '已取消反馈'); }}><ThumbsUp size={15} /></button><button aria-label="需改进" title="需改进" aria-pressed={vote === 'down'} onClick={() => { const next = vote === 'down' ? null : 'down'; onVote?.(next); flashNotice(next ? '已记录反馈' : '已取消反馈'); }}><ThumbsDown size={15} /></button></>}
      {onRetry && <button aria-label="重新生成" title="重新生成" onClick={onRetry}><RotateCcw size={15} /></button>}
      <small role="status">{copyStatus || notice}</small>
    </div>}
  </article>;
}

export { EvidencePanel } from './components/EvidencePanel';
