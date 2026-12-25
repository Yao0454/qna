import { useEffect, useRef, useState } from 'react';
import { BookOpen, SlidersHorizontal } from 'lucide-react';
import type { ChatMode, RouteOffer } from './types';

const labels = { qa: '知识库问答' } as const;
const detail = { qa: '检索知识库资料，结合原文解答问题。' };

export function ModePicker({ mode, onChange }: { mode: ChatMode; onChange: (mode: ChatMode) => void }) {
  const [expanded, setExpanded] = useState(false);
  const open = expanded || mode !== 'default';
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const close = () => { setExpanded(false); requestAnimationFrame(() => trigger.current?.focus()); };
  useEffect(() => {
    if (!expanded || mode !== 'default') return;
    const dismiss = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setExpanded(false);
    };
    document.addEventListener('pointerdown', dismiss);
    return () => document.removeEventListener('pointerdown', dismiss);
  }, [expanded, mode]);
  return <div ref={root} className={'mode-picker' + (open ? ' open' : '')} role="group" aria-label="对话模式"
    onKeyDown={e => { if (e.key === 'Escape' && mode === 'default') close(); }}>
    {open ? (['qa'] as const).map((target, i) => <button key={target} type="button" autoFocus={expanded && i === 0}
        aria-pressed={mode === target} onClick={() => {
          if (mode === target) { onChange('default'); close(); }
          else { onChange(target); setExpanded(false); }
        }}><BookOpen size={15}/>{labels[target]}</button>) : <button type="button" ref={trigger} aria-label="选择对话模式，当前为默认模式" title="选择对话模式"
      aria-expanded={false} onClick={() => setExpanded(true)}><SlidersHorizontal size={16}/></button>}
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
