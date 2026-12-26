import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { Database, Keyboard, Palette, ShieldCheck, SlidersHorizontal, UserRound, X } from 'lucide-react';
import { Dialog, DialogClose, DialogContent, DialogTitle } from './components/ui/dialog';
import KnowledgePanel from './components/KnowledgePanel';
import type { Theme } from './types';
import { parseDurationMs, samplePillMotion, smoothstep } from './pill-motion';
import './report.css';

const themes = [['system', '跟随系统'], ['light', '浅色'], ['dark', '深色']] as const;
const mac = /Mac|iPhone|iPad/.test(navigator.platform);
const shortcuts = [[mac ? '⌘ K' : 'Ctrl K', '搜索对话'], ['Enter', '发送消息'], ['Shift + Enter', '输入框换行'], ['Esc', '关闭面板或弹窗']];
export type SettingsTab = 'personalization' | 'appearance' | 'mode' | 'knowledge' | 'keys' | 'data';

const tabs: { id: SettingsTab; label: string; Icon: typeof UserRound }[] = [
  { id: 'personalization', label: '个性化', Icon: UserRound },
  { id: 'appearance', label: '外观', Icon: Palette },
  { id: 'mode', label: '对话模式', Icon: SlidersHorizontal },
  { id: 'knowledge', label: '知识库管理', Icon: Database },
  { id: 'keys', label: '快捷键', Icon: Keyboard },
  { id: 'data', label: '数据与隐私', Icon: ShieldCheck },
];

interface SettingsProps {
  open: boolean;
  autoRoute: boolean;
  onAutoRoute: (enabled: boolean) => void;
  theme: Theme;
  onTheme: (theme: Theme) => void;
  onClose: () => void;
  userName: string;
  onUserName: (name: string) => void;
  initialTab?: SettingsTab;
}

interface ActivePillAnim {
  rafId: number;
  lastCx: number;
  lastCy: number;
  lastW: number;
  lastH: number;
}
const pillAnims = new WeakMap<HTMLSpanElement, ActivePillAnim>();

function applyPill(pill: HTMLSpanElement, cx: number, cy: number, w: number, h: number, sx: number, sy: number) {
  pill.style.width = `${w}px`;
  pill.style.height = `${h}px`;
  pill.style.transform = `translate(${(cx - w / 2).toFixed(2)}px, ${(cy - h / 2).toFixed(2)}px) scale(${sx.toFixed(4)}, ${sy.toFixed(4)})`;
}

function stopPill(pill: HTMLSpanElement) {
  const prev = pillAnims.get(pill);
  if (prev) cancelAnimationFrame(prev.rafId);
  pillAnims.delete(pill);
}

function findPillTarget(pill: HTMLSpanElement | null, kind: 'nav' | 'segment'): HTMLElement | null {
  const container = pill?.parentElement;
  if (!container) return null;
  if (kind === 'nav') return container.querySelector<HTMLElement>('.settings-nav-item[data-active=true]');
  return container.querySelector<HTMLInputElement>('input:checked')?.closest('label') ?? null;
}

function movePill(pill: HTMLSpanElement | null, kind: 'nav' | 'segment', animate: boolean): boolean {
  const target = findPillTarget(pill, kind);
  if (!pill || !target) return false;
  const left = target.offsetLeft;
  const top = target.offsetTop;
  const width = target.offsetWidth;
  const height = target.offsetHeight;
  const targetCx = left + width / 2;
  const targetCy = top + height / 2;

  const prev = pillAnims.get(pill);
  // Starting state: continue smoothly from the in-flight frame on rapid re-clicks, or from current box on fresh start.
  const fromW = prev ? prev.lastW : (Number.parseFloat(pill.style.width) || width);
  const fromH = prev ? prev.lastH : (Number.parseFloat(pill.style.height) || height);
  // Read current center from the inline translate string written on last frame/rest state.
  const m = /translate\(\s*([-\d.]+)px,\s*([-\d.]+)px\)/.exec(pill.style.transform || '');
  const fromCx = prev ? prev.lastCx : (m ? Number.parseFloat(m[1]) + fromW / 2 : left + width / 2);
  const fromCy = prev ? prev.lastCy : (m ? Number.parseFloat(m[2]) + fromH / 2 : top + height / 2);
  stopPill(pill);

  const rawDur = getComputedStyle(document.documentElement).getPropertyValue('--panel-open-dur').trim();
  const duration = parseDurationMs(rawDur, 600);
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const axis: 'x' | 'y' = Math.abs(targetCx - fromCx) >= Math.abs(targetCy - fromCy) ? 'x' : 'y';
  const movedEnough = Math.hypot(targetCx - fromCx, targetCy - fromCy) >= 1.5 || Math.abs(width - fromW) >= 1;

  if (!animate || reduced || !movedEnough) {
    pill.style.width = `${width}px`;
    pill.style.height = `${height}px`;
    pill.style.transform = `translate(${left}px, ${top}px) scale(1, 1)`;
    return true;
  }

  const start = performance.now();
  const step = (now: number) => {
    const u = Math.min(1, Math.max(0, (now - start) / duration));
    if (u >= 1) {
      pillAnims.delete(pill);
      pill.style.width = `${width}px`;
      pill.style.height = `${height}px`;
      pill.style.transform = `translate(${left}px, ${top}px) scale(1, 1)`;
      return;
    }
    const s = samplePillMotion(u, axis);
    const sizeEase = smoothstep(Math.min(1, Math.max(0, s.progress)));
    const w = fromW + (width - fromW) * sizeEase;
    const h = fromH + (height - fromH) * sizeEase;
    const cx = fromCx + (targetCx - fromCx) * s.progress;
    const cy = fromCy + (targetCy - fromCy) * s.progress;
    applyPill(pill, cx, cy, w, h, s.scaleX, s.scaleY);
    const state: ActivePillAnim = { rafId: 0, lastCx: cx, lastCy: cy, lastW: w, lastH: h };
    state.rafId = requestAnimationFrame(step);
    pillAnims.set(pill, state);
  };
  const first: ActivePillAnim = { rafId: 0, lastCx: fromCx, lastCy: fromCy, lastW: fromW, lastH: fromH };
  first.rafId = requestAnimationFrame(step);
  pillAnims.set(pill, first);
  return true;
}

export default function SettingsDialog({ open, theme, onTheme, onClose, autoRoute, onAutoRoute, userName, onUserName, initialTab = 'personalization' }: SettingsProps) {
  const opener = useRef<HTMLElement | null>(null);
  const navRef = useRef<HTMLDivElement>(null);
  const navPillRef = useRef<HTMLSpanElement | null>(null);
  const navReady = useRef(false);
  const segRef = useRef<HTMLDivElement | null>(null);
  const segPillRef = useRef<HTMLSpanElement | null>(null);
  const segReady = useRef(false);
  const [current, setCurrent] = useState<SettingsTab>('personalization');

  // Reset initial-sync guards each time the dialog closes so reopening starts in place.
  useEffect(() => {
    if (!open) { navReady.current = false; segReady.current = false; }
    else setCurrent(initialTab);
  }, [open, initialTab]);

  useLayoutEffect(() => {
    if (!open) return;
    if (movePill(navPillRef.current, 'nav', navReady.current)) navReady.current = true;
    navRef.current?.querySelector<HTMLElement>('[data-active=true]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [current, open]);

  useLayoutEffect(() => {
    if (!open || current !== 'appearance') return;
    if (movePill(segPillRef.current, 'segment', segReady.current)) segReady.current = true;
  }, [theme, current, open]);

  useEffect(() => {
    if (!open) return;
    const onResize = () => {
      movePill(navPillRef.current, 'nav', false);
      movePill(segPillRef.current, 'segment', false);
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [open]);

  // Stable callback refs: run only when the pill DOM actually mounts/unmounts.
  // Target is resolved from pill.parentElement so mount order of parent refs never affects it.
  const setNavPill = useCallback((node: HTMLSpanElement | null) => {
    navPillRef.current = node;
    if (node && movePill(node, 'nav', false)) navReady.current = true;
  }, []);

  const setSegPill = useCallback((node: HTMLSpanElement | null) => {
    segPillRef.current = node;
    if (node && movePill(node, 'segment', false)) segReady.current = true;
  }, []);

  function onNavKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const keys = ['ArrowDown', 'ArrowUp', 'ArrowRight', 'ArrowLeft', 'Home', 'End'];
    if (!keys.includes(event.key)) return;
    event.preventDefault();
    const horizontal = window.matchMedia('(max-width: 768px)').matches;
    const index = tabs.findIndex(item => item.id === current);
    const forward = horizontal ? event.key === 'ArrowRight' : event.key === 'ArrowDown';
    const backward = horizontal ? event.key === 'ArrowLeft' : event.key === 'ArrowUp';
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
      : (index + (forward ? 1 : backward ? -1 : 0) + tabs.length) % tabs.length;
    const nextId = tabs[next].id;
    setCurrent(nextId);
    event.currentTarget.querySelector<HTMLButtonElement>(`#settings-tab-${nextId}`)?.focus();
  }

  function panelContent() {
    const activeLabel = tabs.find(item => item.id === current)?.label ?? '';
    return <>
      <h3 className="settings-panel-title">{activeLabel}</h3>
      {current === 'personalization' && <div className="settings-personalization">
        <label className="settings-field-label" htmlFor="qna-user-name">怎么称呼你</label>
        <input id="qna-user-name" className="settings-name-input" type="text" value={userName} maxLength={24}
          placeholder="输入你的名字或昵称（选填）" onChange={e => onUserName(e.target.value)} />
        <p className="settings-name-hint">用于欢迎页的问候语，选填，只保存在这台电脑上。</p>
      </div>}
      {current === 'appearance' && <div ref={segRef} className="settings-segment" role="radiogroup" aria-label="主题">
        <span ref={setSegPill} className="settings-segment-indicator" aria-hidden="true" />
        {themes.map(([value, optionLabel]) => <label key={value}>
          <input type="radio" name="settings-theme" value={value} checked={theme === value} onChange={() => onTheme(value)} />
          <span>{optionLabel}</span>
        </label>)}
      </div>}
      {current === 'mode' && <div className="settings-mode-panel">
        <label className="auto-route"><span>默认模式下的自动路由</span>
          <input type="checkbox" role="switch" checked={autoRoute} aria-describedby="routing-help"
            onChange={e => onAutoRoute(e.target.checked)} />
        </label>
        <p id="routing-help" className="settings-name-hint">开启后，智能体的路由不再询问用户</p>
      </div>}
      {current === 'knowledge' && <KnowledgePanel />}
      {current === 'keys' && <dl className="settings-keys">{shortcuts.map(([key, text]) => <div key={key}><dt>{text}</dt><dd><kbd>{key}</kbd></dd></div>)}</dl>}
      {current === 'data' && <ul className="settings-notes">
        <li>回复由本地部署的模型生成，资料只经本机回环地址上的服务读取。</li>
        <li>对话历史保存在本机的当前工作区，可在侧栏重命名或删除。</li>
        <li>回答引用的内容来自工具返回，请结合原文核对。</li>
      </ul>}
    </>;
  }

  return <Dialog open={open} onOpenChange={next => { if (!next) onClose(); }}>
    <DialogContent className="workbench-dialog settings-modal" aria-describedby={undefined}
      onOpenAutoFocus={() => { opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; }}
      onCloseAutoFocus={event => { event.preventDefault(); opener.current?.focus(); }}>
      <div className="settings-shell">
        <header className="settings-header">
          <DialogTitle>设置</DialogTitle>
          <DialogClose asChild><button className="icon-button" aria-label="关闭设置"><X size={18} /></button></DialogClose>
        </header>
        <div className="settings-body">
          <div ref={navRef} className="settings-nav" role="tablist" aria-label="设置分类" aria-orientation="vertical" onKeyDown={onNavKeyDown}
            onScroll={() => { movePill(navPillRef.current, 'nav', false); }}>
            <span ref={setNavPill} className="settings-nav-indicator" aria-hidden="true" />
            {tabs.map(({ id, label, Icon }) => <button key={id} type="button" role="tab" id={`settings-tab-${id}`}
              aria-selected={current === id} aria-controls={`settings-panel-${id}`} tabIndex={current === id ? 0 : -1}
              className="settings-nav-item" data-active={current === id || undefined} onClick={() => setCurrent(id)}>
              <Icon size={15} aria-hidden="true" /><span>{label}</span>
            </button>)}
          </div>
          <div className="settings-panel">
            <div key={current} role="tabpanel" id={`settings-panel-${current}`} aria-labelledby={`settings-tab-${current}`}
              tabIndex={0} className="settings-tabpanel">{panelContent()}</div>
          </div>
        </div>
      </div>
    </DialogContent>
  </Dialog>;
}
