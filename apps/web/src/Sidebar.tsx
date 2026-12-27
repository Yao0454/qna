import { useEffect, useRef, useState } from 'react';
import {
  ArrowUpRight, ChevronRight, CirclePlus, Database, Ellipsis, HardDrive,
  MessageCircleQuestion, MessageSquare, PanelLeftClose, Pencil, Search, Settings, Settings2, SquarePen, Trash2, X,
} from 'lucide-react';
import type { Session, Theme } from './types';
import ThemeIcon from './components/ThemeIcon';
import schoolBanner from './assets/scmu-logo.png';
import './sidebar.css';

function SchoolBanner() {
  return <img className="ws-brand-banner" src={schoolBanner} width={1055} height={153} alt="中南民族大学 信息化建设管理处（现代教育技术中心）" />;
}

function ProductName() {
  return <div className="ws-brand-product">
    <span className="ws-brand-symbol" aria-hidden="true"><MessageCircleQuestion size={13} strokeWidth={2.4} /></span>
    <strong>小塔 · 智能问答助手</strong>
  </div>;
}

interface SidebarProps {
  open: boolean;
  sessions: Session[];
  active: string | null;
  onNew: () => void;
  onSelect: (id: string) => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  onClose: () => void;
  autoSearch?: boolean;
  storageError?: boolean;
  onOpenSettings?: () => void;
  onOpenKnowledge?: () => void;
  mobile?: boolean;
  theme?: Theme;
  onTheme?: (theme: Theme) => void;
}

type MenuView = 'actions' | 'search' | 'rename' | 'delete';
type SearchMatch = { session: Session; snippet?: string };

function findSessions(sessions: Session[], query: string): SearchMatch[] {
  const needle = query.trim().toLocaleLowerCase();
  if (!needle) return sessions.map(session => ({ session }));
  const matches: SearchMatch[] = [];
  for (const session of sessions) {
    const titleMatches = session.title.toLocaleLowerCase().includes(needle);
    const message = session.turns.flatMap(turn => [turn.question, turn.text])
      .find(text => text?.toLocaleLowerCase().includes(needle));
    if (!titleMatches && !message) continue;
    const start = message ? Math.max(0, message.toLocaleLowerCase().indexOf(needle) - 16) : 0;
    matches.push({ session, snippet: message?.slice(start, start + 100) });
  }
  return matches;
}

export default function Sidebar({ open, sessions, active, onNew, onSelect, onRename, onDelete, onClose, autoSearch = false, storageError = false, onOpenSettings, onOpenKnowledge, mobile = false, theme = 'system', onTheme }: SidebarProps) {
  const [view, setView] = useState<MenuView | null>(null);
  const [query, setQuery] = useState('');
  const [mobileSearch, setMobileSearch] = useState(false);
  const [mobileQuery, setMobileQuery] = useState('');
  const mobileField = useRef<HTMLInputElement>(null);
  const [subjectId, setSubjectId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const afterClose = useRef<(() => void) | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const subject = sessions.find(session => session.id === subjectId);
  const results = view === 'search' ? findSessions(sessions, query) : [];
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K';

  function openSearch() {
    if (dialog.current?.dataset.closing) return;
    setQuery('');
    setView('search');
  }
  function dismiss(then?: () => void) {
    const node = dialog.current;
    if (!node?.open || node.dataset.closing) return;
    afterClose.current = then ?? null;
    node.dataset.closing = 'true';
    const exit = node.getAnimations().find(animation =>
      animation instanceof CSSAnimation && animation.animationName === 'workbench-pop-out');
    if (exit) void exit.finished.catch(() => {}).then(() => node.close());
    else node.close();
  }
  function openActions(session: Session, button: HTMLButtonElement) {
    trigger.current = button;
    setSubjectId(session.id);
    setDraft(session.title);
    setView('actions');
  }
  function select(id: string) {
    dismiss(() => onSelect(id));
  }

  useEffect(() => {
    if (open && autoSearch && !mobile) openSearch();
    if (!open) { setMobileSearch(false); setMobileQuery(''); }
    if (!open && dialog.current?.open) dialog.current.close();
  }, [open, autoSearch, mobile]);
  useEffect(() => {
    if (mobileSearch && open) mobileField.current?.focus();
  }, [mobileSearch, open]);
  useEffect(() => {
    if (!view) return;
    if (!dialog.current?.open) dialog.current?.showModal();
    if (view === 'search' || view === 'rename') {
      field.current?.focus();
      if (view === 'rename') field.current?.select();
    }
  }, [view]);
  useEffect(() => {
    if (!open) return;
    const keydown = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === 'k' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        openSearch();
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [open]);

  const dialogMarkup = <dialog className={`ws-dialog ${view === 'search' ? 'ws-search-dialog' : ''}`} ref={dialog}
      aria-labelledby="ws-dialog-title"
      onCancel={event => { event.preventDefault(); dismiss(); }}
      onClose={() => {
        if (dialog.current) delete dialog.current.dataset.closing;
        setView(null);
        trigger.current?.focus();
        trigger.current = null;
        const next = afterClose.current;
        afterClose.current = null;
        next?.();
      }}
      onClick={event => { if (event.target === dialog.current) dismiss(); }}
      onKeyDown={event => { if (event.key === 'Escape') event.stopPropagation(); }}>
      <div className="ws-dialog-content">
        <header className="ws-dialog-head">
          <h2 id="ws-dialog-title">{view && ({ search: '搜索对话', actions: '管理对话', rename: '重命名对话', delete: '删除对话？' })[view]}</h2>
          <button className="ws-icon" aria-label="关闭对话框" onClick={() => dismiss()}><X size={18} /></button>
        </header>
        {view === 'search' && <>
          <div className="ws-query"><Search size={17} aria-hidden="true" /><input ref={field} value={query} aria-label="搜索标题或消息"
            placeholder="搜索标题或消息…" onChange={event => setQuery(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && !event.nativeEvent.isComposing && results.length) {
                event.preventDefault(); select(results[0].session.id);
              }
            }} /></div>
          <div className="ws-results">
            {!results.length && <p role="status">{query.trim() ? '没有找到相关对话' : '暂无可搜索的对话'}</p>}
            {results.map(({ session, snippet }) => <button key={session.id} onClick={() => select(session.id)}>
              <MessageSquare size={16} /><span><strong>{session.title}</strong>{snippet && <small>{snippet}</small>}</span><ArrowUpRight size={15} />
            </button>)}
          </div>
        </>}
        {view === 'actions' && subject && <>
          <p className="ws-subject">{subject.title}</p>
          <button className="ws-action-item" onClick={() => setView('rename')}><Pencil size={16} />重命名<ChevronRight size={14} /></button>
          <button className="ws-action-item ws-destructive" onClick={() => setView('delete')}><Trash2 size={16} />删除对话<ChevronRight size={14} /></button>
        </>}
        {view === 'rename' && subject && <form onSubmit={event => {
          event.preventDefault();
          if (draft.trim()) dismiss(() => onRename(subject.id, draft.trim()));
        }}>
          <label className="ws-field-label" htmlFor="ws-new-title">对话名称</label>
          <input ref={field} className="ws-textfield" id="ws-new-title" value={draft}
            maxLength={160} onChange={event => setDraft(event.target.value)} required />
          <div className="ws-form-actions"><button type="button" onClick={() => dismiss()}>取消</button>
            <button className="ws-primary" disabled={!draft.trim()}>保存</button></div>
        </form>}
        {view === 'delete' && subject && <>
          <p className="ws-delete-detail">「{subject.title}」及其中的消息将从本地工作区删除。</p>
          <div className="ws-form-actions"><button autoFocus onClick={() => dismiss()}>取消</button>
            <button className="ws-danger" onClick={() => dismiss(() => onDelete(subject.id))}>删除</button></div>
        </>}
      </div>
    </dialog>;

  const visibleSessions = mobile && mobileSearch ? findSessions(sessions, mobileQuery).map(item => item.session) : sessions;

  if (mobile) return <aside className="workspace-sidebar is-mobile-drawer" aria-label="会话列表">
    <div className="m-drawer-head">
      <SchoolBanner />
      <div className="ws-brand-row">
        <ProductName />
        <div className="m-drawer-capsule" data-searching={mobileSearch || undefined}>
          <button type="button" aria-label="搜索对话" aria-pressed={mobileSearch}
            onClick={() => { setMobileSearch(v => !v); if (mobileSearch) setMobileQuery(''); }}><Search size={19} /></button>
          <span className="m-capsule-divider" aria-hidden="true" />
          <button type="button" aria-label="收起会话列表" onClick={onClose}><X size={19} /></button>
        </div>
      </div>
    </div>
    {mobileSearch && <div className="m-drawer-search">
      <input ref={mobileField} type="search" value={mobileQuery} placeholder="搜索标题或消息…" aria-label="搜索会话内容"
        onChange={e => setMobileQuery(e.target.value)} />
    </div>}
    <div className="m-drawer-links">
      <button type="button" className="m-drawer-link" onClick={onNew}><CirclePlus size={20} /><span>新对话</span></button>
      <button type="button" className="m-drawer-link" onClick={() => { onOpenKnowledge?.(); }}><Database size={19} /><span>知识库管理</span></button>
      <button type="button" className="m-drawer-link" onClick={() => { onOpenSettings?.(); }}><Settings2 size={19} /><span>偏好与设置</span></button>
    </div>
    <div className="m-drawer-section"><span>{mobileSearch && mobileQuery.trim() ? '搜索结果' : '最近对话'}</span></div>
    <nav className="ws-list m-drawer-list" aria-label="最近对话">
      {visibleSessions.length === 0 && <p className="ws-empty">{mobileQuery.trim() ? '没有找到相关对话' : '暂无对话'}</p>}
      {visibleSessions.map(session => <div key={session.id} className="ws-row" data-selected={session.id === active}>
        <button className="ws-session" onClick={() => onSelect(session.id)}
          aria-current={session.id === active ? 'page' : undefined} title={session.title}>
          <span>{session.title}</span>
        </button>
        <button className="ws-icon ws-more" aria-label={`管理对话「${session.title}」`}
          onClick={event => openActions(session, event.currentTarget)}><Ellipsis size={17} /></button>
      </div>)}
    </nav>
    <div className="m-drawer-footer">
      <div className="m-drawer-footer-left">
        <button type="button" className="m-drawer-gear" aria-label="打开设置" onClick={() => onOpenSettings?.()}><Settings size={20} /></button>
        <button type="button" className="m-drawer-gear theme-toggle" aria-label="切换明暗主题" title="切换明暗主题"
          onClick={() => onTheme?.(theme === 'dark' || (theme === 'system' && matchMedia('(prefers-color-scheme: dark)').matches) ? 'light' : 'dark')}>
          <ThemeIcon sun={theme === 'dark'} />
        </button>
      </div>
      <button type="button" className="m-drawer-new" onClick={onNew}><SquarePen size={17} /><span>新对话</span></button>
    </div>
    {dialogMarkup}
  </aside>;

  return <aside className="workspace-sidebar" aria-label="会话列表">
    <div className="ws-brand">
      <SchoolBanner />
      <div className="ws-brand-row">
        <ProductName />
        <button className="ws-icon ws-collapse" aria-label="收起会话列表" title="收起会话列表" onClick={onClose}><PanelLeftClose size={17} /></button>
      </div>
    </div>
    <div className="ws-actions">
      <button className="ws-link ws-new" onClick={onNew}><CirclePlus size={18} aria-hidden="true" />新建对话</button>
      <button className="ws-link" onClick={event => { trigger.current = event.currentTarget; openSearch(); }}>
        <Search size={17} aria-hidden="true" />搜索对话<kbd>{shortcut}</kbd>
      </button>
    </div>
    <h2 className="ws-section-label">最近对话</h2>
    <nav className="ws-list" aria-label="最近对话">
      {sessions.length === 0 && <p className="ws-empty">暂无对话</p>}
      {sessions.map(session => <div key={session.id} className="ws-row" data-selected={session.id === active}>
        <button className="ws-session" onClick={() => onSelect(session.id)}
          aria-current={session.id === active ? 'page' : undefined} title={session.title}>
          <span>{session.title}</span>
        </button>
        <button className="ws-icon ws-more" aria-label={`管理对话「${session.title}」`}
          onClick={event => openActions(session, event.currentTarget)}><Ellipsis size={16} /></button>
      </div>)}
    </nav>
    <button type="button" className="ws-local" data-error={storageError || undefined} onClick={() => onOpenSettings?.()} title="打开设置">
      <span className="ws-drive"><HardDrive size={17} aria-hidden="true" /></span>
      <div><strong>{storageError ? '本地存储异常' : '本地工作区'}</strong><small>{storageError ? '无法写入本机，请检查存储空间' : `${sessions.length} 个对话已保存在本机`}</small></div>
      <Settings2 size={14} className="ws-local-gear" aria-hidden="true" />
    </button>

    {dialogMarkup}
  </aside>;
}

export { Sidebar };
