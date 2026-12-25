import { useEffect, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import type { Citation, Turn } from './types';
import remarkGfm from 'remark-gfm';
import ReportCode from './components/ReportCode';
import './report.css';
import { Check, ChevronRight, CircleAlert, Copy, Layers, Maximize2, MessageCircleQuestion, Minimize2, RotateCcw, ThumbsDown, ThumbsUp, X } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import { reportText } from './display';
import RunActivity from './components/RunActivity';
import { SentImage } from './components/ImageAttachment';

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
}

export function ConversationTurn({ turn, running, onInspect, onRetry }: ConversationTurnProps) {
  const [copyStatus, setCopyStatus] = useState('');
  const [vote, setVote] = useState<'up' | 'down' | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const citations = turn.citations ?? [];
  const visibleText = reportText(turn.text, citations);
  async function copy() {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(visibleText);
      } else {
        const field = document.createElement('textarea');
        const trigger = document.activeElement;
        field.value = visibleText;
        field.style.cssText = 'position:fixed;left:-9999px;top:0';
        document.body.append(field);
        try {
          field.select();
          if (!document.execCommand('copy')) throw new Error('Copy unavailable');
        } finally {
          field.remove();
          if (trigger instanceof HTMLElement) trigger.focus();
        }
      }
      setCopyStatus('已复制');
    } catch {
      setCopyStatus('复制失败，可选中正文复制');
    }
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopyStatus(''), 2200);
  }
  return <article className={'conversation-turn' + (turn.pending ? ' is-fresh' : '')}>
    <div className="user-message">{turn.image && <SentImage key={turn.image.id} image={turn.image} />}
      {turn.image && turn.imageInput === 'text_only' && <small className="image-model-note">当前模型仅支持文字</small>}
      {turn.question && <span>{turn.question}</span>}</div>
    <div className="assistant-head"><Mark /><strong>QnA</strong></div>
    <RunActivity turn={turn} running={running} onEvidence={ref => onInspect(turn, ref)} />
    <div className="answer"><ReactMarkdown remarkPlugins={[remarkGfm, inlineCitations(citations)]} disallowedElements={['img']} components={{
      table: ({ children }) => <div className="markdown-table"><table>{children}</table></div>,
      code: ({ className, children }) => {
        const lang = className?.match(/(?:^|\s)language-([\w-]+)/)?.[1];
        return lang && typeof children === 'string'
          ? <ReportCode code={children} lang={lang} streaming={running} />
          : <code>{children}</code>;
      },
      a: ({ href, children }) => {
      const cite = citations.find(item => '#' + item.ref === href);
      const label = typeof children === 'string' && /^\d+$/.test(children) ? `[${children}]` : children;
      return cite ? <span className="cite-wrap"><button className="citation" aria-label={'查看证据：' + cite.title} onClick={() => onInspect(turn, cite.ref)}>{label}</button><span className="cite-card" role="tooltip"><strong>{cite.title}</strong>{(cite.fields ?? []).slice(0, 3).map(f => <span key={f.path}>{f.label}：{f.value} {f.unit}</span>)}</span></span> : <span>{children}</span>;
    } }}>{visibleText}</ReactMarkdown></div>
    {turn.error && <p className="status-line failure" role="alert"><CircleAlert size={15} />{turn.error}</p>}
    {turn.stopped && <p className="status-line">已停止生成</p>}
    {!!citations.length && <button className="artifact-card" onClick={() => onInspect(turn)}>
      <span className="artifact-icon"><Layers size={20} /></span><span><strong>查询证据</strong><small>{citations.length} 个引用</small></span><ChevronRight size={17} />
    </button>}
    {!running && <div className="response-actions">
      {turn.text && <button aria-label="复制回复" title="复制回复" onClick={copy}>{copyStatus === '已复制' ? <Check size={15} /> : <Copy size={15} />}</button>}
      {!!turn.text && <><button aria-label="有帮助" title="有帮助" aria-pressed={vote === 'up'} onClick={() => setVote(vote === 'up' ? null : 'up')}><ThumbsUp size={15} /></button><button aria-label="需改进" title="需改进" aria-pressed={vote === 'down'} onClick={() => setVote(vote === 'down' ? null : 'down')}><ThumbsDown size={15} /></button></>}
      {onRetry && <button aria-label="重新生成" title="重新生成" onClick={onRetry}><RotateCcw size={15} /></button>}
      <small role="status">{copyStatus}</small>
    </div>}
  </article>;
}

interface EvidencePanelProps {
  turn: Turn;
  selected?: string | null;
  onClose: () => void;
}

export function EvidencePanel({ turn, selected, onClose }: EvidencePanelProps) {
  const panel = useRef<HTMLElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const citations = turn.citations ?? [];
  const [full, setFull] = useState(false);
  function startResize(event: ReactPointerEvent<HTMLDivElement>) {
    const pane = panel.current;
    if (!pane) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const move = (e: PointerEvent) => pane.style.setProperty('--pane-w', Math.min(760, Math.max(320, window.innerWidth - e.clientX)) + 'px');
    const end = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', end); };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', end);
  }
  useEffect(() => {
    close.current?.focus({ preventScroll: true });
  }, [turn.id]);
  useEffect(() => {
    if (selected) panel.current?.querySelector<HTMLElement>('[data-selected="true"]')?.focus();
  }, [selected, turn.id]);
  return <aside ref={panel} className="evidence-pane" data-full={full} aria-label="证据工作区">
    <div className="pane-resize" role="separator" aria-orientation="vertical" aria-label="调整面板宽度" onPointerDown={startResize} />
    <header><div><Layers size={18} /><strong>证据工作区</strong></div><span className="pane-tools"><button className="icon-button" aria-pressed={full} aria-label={full ? '退出全屏' : '全屏查看'} title={full ? '退出全屏' : '全屏查看'} onClick={() => setFull(v => !v)}>{full ? <Minimize2 size={16} /> : <Maximize2 size={16} />}</button><button ref={close} className="icon-button" onClick={onClose} aria-label="关闭证据面板"><X size={18} /></button></span></header>
    <div className="evidence-title"><h2>查询证据</h2></div>
    <div key={turn.id} className="evidence-content route-content">
      <div className="source-list">{citations.map((item, i) => <article key={item.ref} tabIndex={-1} data-selected={selected === item.ref}>
        <div className="source-name"><span>{i + 1}</span><h3>{item.title}</h3></div>
        {!!item.fields?.length && <dl>{item.fields.map(f => <div key={f.path}><dt>{f.label}</dt><dd>{f.value} {f.unit}</dd></div>)}</dl>}
        <p className="source-detail">{item.detail}</p>
      </article>)}</div></div>
  </aside>;
}
