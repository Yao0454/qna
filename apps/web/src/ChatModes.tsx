import { useEffect, useRef, useState } from 'react';
import { BookOpen, Check, ChevronDown, MessageSquare } from 'lucide-react';
import type { ChatMode, RouteOffer } from './types';

const labels = { qa: '知识库问答' } as const;
const detail = { qa: '检索知识库资料，结合原文解答问题。' };

const options: { value: ChatMode; label: string; hint: string }[] = [
  { value: 'default', label: '默认', hint: '直接对话，需要时可建议知识库' },
  { value: 'qa', label: '知识库问答', hint: '检索知识库资料，结合原文解答' },
];

export function ModePicker({ mode, onChange }: { mode: ChatMode; onChange: (mode: ChatMode) => void }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const close = (refocus = true) => {
    setOpen(false);
    if (refocus) requestAnimationFrame(() => trigger.current?.focus());
  };
  useEffect(() => {
    if (!open) return;
    const dismiss = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', dismiss);
    return () => document.removeEventListener('pointerdown', dismiss);
  }, [open]);
  return <div ref={root} className="mode-picker" data-open={open} onKeyDown={e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } }}>
    <button type="button" ref={trigger} className="mode-picker-trigger" aria-label={'对话模式，当前为' + (mode === 'qa' ? '知识库问答' : '默认')} title="选择对话模式"
      aria-haspopup="true" aria-expanded={open} onClick={() => setOpen(v => !v)}>
      {mode === 'qa' ? <BookOpen size={14} /> : <MessageSquare size={14} />}
      <span>{mode === 'qa' ? '知识库问答' : '默认'}</span>
      <ChevronDown size={13} className="mode-chevron" />
    </button>
    {open && <div className="mode-picker-menu" role="menu" aria-label="对话模式选项">
      {options.map(option => <button key={option.value} type="button" role="menuitemradio" aria-checked={mode === option.value} className="mode-option"
        autoFocus={option.value === mode} onClick={() => { onChange(option.value); close(); }}>
        <span className="mode-option-text"><strong>{option.label}</strong><small>{option.hint}</small></span>
        <Check size={14} className="mode-option-check" aria-hidden="true" />
      </button>)}
    </div>}
  </div>;
}

export function RouteCard({ offer, decide }: {
  offer: RouteOffer; decide: (choice: 'stay' | 'continue') => Promise<void>;
}) {
  const [now, setNow] = useState(Date.now);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 250);
    return () => window.clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.ceil(offer.deadline - now / 1000));
  const name = labels[offer.mode];
  async function choose(choice: 'stay' | 'continue') {
    setBusy(true); setError('');
    try { await decide(choice); }
    catch { setError('选择未送达，请重试。'); setBusy(false); }
  }
  return <section className="route-card" aria-label="模式建议">
    <strong>适合在{name}模式下回答。</strong>
    <p>{detail[offer.mode]}</p>
    <div><button disabled={busy || !seconds} onClick={() => void choose('stay')}>留在当前模式 <span>{seconds}</span></button>
      <button disabled={busy || !seconds} onClick={() => void choose('continue')}>在{name}模式中继续</button></div>
    {error && <p role="alert">{error}</p>}
  </section>;
}
