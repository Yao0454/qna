import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import {
  BookOpen, Check, ChevronDown, ChevronRight, Database,
  MessageSquare, Moon, Pencil, Settings2, Sun, UserRound,
} from 'lucide-react';
import ThemeIcon from '../components/ThemeIcon';
import type { ChatMode, Theme } from '../types';

function useEscapeOnOpen(open: boolean, onClose: () => void) {
  useEffect(() => {
    if (!open) return;
    const handler = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', handler, true);
    return () => window.removeEventListener('keydown', handler, true);
  }, [open, onClose]);
}

function BottomSheet({ open, onClose, label, className = '', children }: {
  open: boolean;
  onClose: () => void;
  label: string;
  className?: string;
  children: ReactNode;
}) {
  useEscapeOnOpen(open, onClose);
  return <div className={`m-sheet-layer ${className}`} data-open={open} inert={!open}>
    <div className="m-sheet-scrim" aria-hidden="true" onClick={onClose} />
    <section className="m-sheet" role="dialog" aria-modal="true" aria-label={label}>
      {children}
    </section>
  </div>;
}

export function MobileModeSheet({ open, mode, onChange, onClose }: {
  open: boolean;
  mode: ChatMode;
  onChange: (mode: ChatMode) => void;
  onClose: () => void;
}) {
  const options: { value: ChatMode; label: string; hint: string; Icon: typeof MessageSquare }[] = [
    { value: 'default', label: '默认模式', hint: '直接对话，需要时可建议知识库', Icon: MessageSquare },
    { value: 'qa', label: '知识库问答', hint: '检索知识库资料，结合原文解答', Icon: BookOpen },
  ];
  return <BottomSheet open={open} onClose={onClose} label="选择对话模式" className="m-mode-sheet-layer">
    <div className="m-sheet-grabber" aria-hidden="true" />
    <header className="m-sheet-simple-head">
      <h2>对话模式</h2>
      <button type="button" className="m-done-btn" onClick={onClose}>完成</button>
    </header>
    <div className="m-mode-options">
      {options.map(({ value, label, hint, Icon }) => <button key={value} type="button"
        className="m-mode-option" aria-checked={mode === value} role="menuitemradio"
        onClick={() => { onChange(value); onClose(); }}>
        <span className="m-mode-option-icon"><Icon size={20} /></span>
        <span className="m-mode-option-text"><strong>{label}</strong><small>{hint}</small></span>
        <span className="m-mode-option-check">{mode === value && <Check size={18} />}</span>
      </button>)}
    </div>
  </BottomSheet>;
}

export function AccountSheet({ open, userName, onUserName, sessionCount, theme, onTheme, onClose, onOpenSettings, onOpenKnowledge }: {
  open: boolean;
  userName: string;
  onUserName: (name: string) => void;
  sessionCount: number;
  theme: Theme;
  onTheme: (theme: Theme) => void;
  onClose: () => void;
  onOpenSettings: () => void;
  onOpenKnowledge: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => { if (!open) setEditing(false); }, [open]);
  useEffect(() => { if (editing) inputRef.current?.focus(); }, [editing]);

  const darkActive = theme === 'dark' || (theme === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  const initial = userName.trim().charAt(0);

  return <BottomSheet open={open} onClose={onClose} label="个人与设置" className="m-account-sheet-layer">
    <div className="m-sheet-grabber" aria-hidden="true" />
    <div className="m-account-top">
      <button type="button" className="m-done-btn" onClick={onClose}>完成</button>
    </div>

    <div className="m-account-card">
      <button type="button" className="m-profile-row" aria-expanded={editing} onClick={() => setEditing(v => !v)}>
        <span className="m-avatar-large" aria-hidden="true">
          {initial || <UserRound size={24} />}
          <span className="m-avatar-badge"><Pencil size={11} /></span>
        </span>
        <span className="m-profile-text">
          <strong>{userName.trim() || '设置你的称呼'}</strong>
          <small>本地工作区 · {sessionCount} 个对话已保存在本机</small>
        </span>
        <ChevronDown size={18} className="m-profile-chevron" data-open={editing} />
      </button>
      <div className="m-profile-edit-wrap" data-open={editing} inert={!editing}>
        <div className="m-profile-edit-inner">
          <div className="m-profile-edit-pill">
            <UserRound size={16} />
            <input ref={inputRef} type="text" value={userName} maxLength={24}
              aria-label="设置称呼" placeholder="输入你的名字或昵称"
              onChange={e => onUserName(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); setEditing(false); } }} />
            {userName && <button type="button" className="m-clear-name" onClick={() => onUserName('')}>清除</button>}
          </div>
          <p className="m-profile-edit-hint">将用于首页的个性化问候语，仅保存在本机。</p>
        </div>
      </div>
    </div>

    <div className="m-account-card m-settings-card">
      <button type="button" className="m-settings-row" onClick={onOpenSettings}>
        <Settings2 size={19} aria-hidden="true" />
        <span>设置</span>
        <ChevronRight size={17} className="m-row-chevron" />
      </button>
      <div className="m-row-divider" />
      <button type="button" className="m-settings-row" onClick={onOpenKnowledge}>
        <Database size={19} aria-hidden="true" />
        <span>知识库管理</span>
        <ChevronRight size={17} className="m-row-chevron" />
      </button>
      <div className="m-row-divider" />
      <div className="m-settings-row m-theme-row">
        {darkActive ? <Moon size={19} aria-hidden="true" /> : <Sun size={19} aria-hidden="true" />}
        <span>深色模式</span>
        <button type="button" className="m-theme-icon-btn theme-toggle" aria-label="切换明暗主题" aria-pressed={darkActive}
          onClick={() => onTheme(darkActive ? 'light' : 'dark')}>
          <ThemeIcon sun={darkActive} />
        </button>
      </div>
    </div>

    <p className="m-account-footer">对话与偏好保存在本机 · 隐私由本地架构保障</p>
  </BottomSheet>;
}
