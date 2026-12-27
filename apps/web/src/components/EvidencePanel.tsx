import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import { ChevronDown, Maximize2, Minimize2, Search, X } from 'lucide-react';
import type { Turn } from '../types';
import {
  buildEvidenceModel,
  extractHtmlTable,
  extractKeywords,
  splitKeywordHighlights,
  type EvidenceCardData,
} from '../evidence';
import '../evidence.css';

function HighlightedText({ text, keywords }: { text: string; keywords: string[] }) {
  const segments = useMemo(() => splitKeywordHighlights(text, keywords), [text, keywords]);
  return <>{segments.map((seg, i) => seg.mark ? <mark key={i}>{seg.text}</mark> : <span key={i}>{seg.text}</span>)}</>;
}

function Excerpt({ text, rawText, keywords }: { text: string; rawText?: string; keywords: string[] }) {
  const textRef = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [clampedOverflow, setClampedOverflow] = useState(false);
  const tableRows = useMemo(() => (rawText ? extractHtmlTable(rawText) : null), [rawText]);

  useEffect(() => { setExpanded(false); }, [text]);

  useLayoutEffect(() => {
    const node = textRef.current;
    if (!node) return;
    const measure = () => {
      const lineHeight = parseFloat(getComputedStyle(node).lineHeight) || 21.45;
      const maxH = parseFloat(getComputedStyle(node).maxHeight) || lineHeight * 4 + 4;
      const height = node.getBoundingClientRect().height;
      setClampedOverflow(node.getAttribute('data-clamped') === 'true'
        ? node.scrollHeight > node.clientHeight + 2
        : height > maxH + 2);
    };
    measure();
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
    observer?.observe(node);
    return () => observer?.disconnect();
  }, [text, expanded, tableRows]);

  return <div className="ev-excerpt">
    <div ref={textRef} className="ev-excerpt-text" data-clamped={!expanded} data-html={tableRows ? 'true' : undefined}>
      {tableRows ? <div className="ev-html-table-wrap">
        <table className="ev-html-table">
          <tbody>
            {tableRows.map((row, ri) => <tr key={ri}>
              {row.cells.map((cell, ci) => {
                const Tag = row.header || cell.th ? 'th' : 'td';
                return <Tag key={ci} colSpan={cell.colSpan} rowSpan={cell.rowSpan}>
                  <HighlightedText text={cell.text} keywords={keywords} />
                </Tag>;
              })}
            </tr>)}
          </tbody>
        </table>
      </div> : <HighlightedText text={text} keywords={keywords} />}
    </div>
    {(clampedOverflow || expanded) && <div className="ev-excerpt-foot">
      <button type="button" className="ev-expand-btn" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>
        <span>{expanded ? '收起' : '展开全文'}</span>
        <ChevronDown size={12} aria-hidden="true" />
      </button>
    </div>}
  </div>;
}

function SourceCard({ card, keywords, selected }: { card: EvidenceCardData; keywords: string[]; selected: boolean }) {
  return <article tabIndex={-1} className="ev-card" data-selected={selected}>
    <div className="ev-title-row">
      <span className="ev-badge" aria-hidden="true">{card.index}</span>
      <h3 className="ev-doc-name" title={card.fullTitle}>{card.title}</h3>
      {card.ext && <span className="ev-ext-tag">{card.ext}</span>}
    </div>
    {(card.section || card.page !== null) && <div className="ev-meta-row">
      {card.section && <span className="ev-meta-sec" title={card.section}>{card.section}</span>}
      {card.section && card.page !== null && <span className="ev-meta-dot" aria-hidden="true">·</span>}
      {card.page !== null && <span className="ev-meta-page">第 {card.page} 页</span>}
    </div>}
    {(card.body || card.rawBody) && <Excerpt text={card.body} rawText={card.rawBody} keywords={keywords} />}
  </article>;
}

export function EvidencePanel({ turn, selected, onClose }: {
  turn: Turn;
  selected?: string | null;
  onClose: () => void;
}) {
  const panel = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const [full, setFull] = useState(false);
  const model = useMemo(() => buildEvidenceModel(turn.citations), [turn.citations]);
  const keywords = useMemo(() => extractKeywords(model.queries.join(' ')), [model.queries]);

  function startResize(event: ReactPointerEvent<HTMLDivElement>) {
    const pane = panel.current;
    if (!pane) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const move = (e: PointerEvent) => pane.style.setProperty('--pane-w', Math.min(760, Math.max(320, window.innerWidth - e.clientX)) + 'px');
    const end = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', end); };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', end);
  }

  useEffect(() => { closeRef.current?.focus({ preventScroll: true }); }, [turn.id]);
  useEffect(() => {
    if (!selected || !panel.current) return;
    const target = panel.current.querySelector<HTMLElement>('.ev-card[data-selected="true"]');
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: 'nearest' });
  }, [selected, turn.id]);

  return <aside ref={panel} className="evidence-pane" data-full={full} aria-label="证据工作区">
    <div className="pane-resize" role="separator" aria-orientation="vertical" aria-label="调整面板宽度" onPointerDown={startResize} />
    <header className="ev-topbar">
      <h2>参考来源 ({model.cards.length})</h2>
      <div className="ev-top-actions">
        <button type="button" className="ev-icon-btn" aria-pressed={full} aria-label={full ? '退出全屏' : '全屏查看'} title={full ? '退出全屏' : '全屏查看'} onClick={() => setFull(v => !v)}>
          {full ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
        </button>
        <button ref={closeRef} type="button" className="ev-icon-btn" onClick={onClose} aria-label="关闭证据面板" title="关闭"><X size={17} /></button>
      </div>
    </header>
    {!!model.queries.length && <div className="ev-query-bar" aria-label="检索词">
      {model.queries.map(q => <div key={q} className="ev-query-pill" title={q}>
        <Search size={12} aria-hidden="true" />
        <span>检索：{q}</span>
      </div>)}
    </div>}
    <div key={turn.id} className="evidence-content route-content">
      <div className="ev-list">
        {model.cards.map(card => <SourceCard key={card.key} card={card} keywords={keywords} selected={selected === card.ref} />)}
      </div>
    </div>
  </aside>;
}
