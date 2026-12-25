import { useRef } from 'react';
import { X } from 'lucide-react';
import { Dialog, DialogClose, DialogContent, DialogTitle } from './components/ui/dialog';
import type { Theme } from './types';
import './report.css';

const themes = [['system', '跟随系统'], ['light', '浅色'], ['dark', '深色']] as const;
const mac = /Mac|iPhone|iPad/.test(navigator.platform);
const shortcuts = [[mac ? '⌘ K' : 'Ctrl K', '搜索对话'], ['Enter', '发送消息'], ['Shift + Enter', '输入框换行'], ['Esc', '关闭面板或弹窗']];

interface SettingsProps {
  open: boolean;
  autoRoute: boolean;
  onAutoRoute: (enabled: boolean) => void;
  theme: Theme;
  onTheme: (theme: Theme) => void;
  onClose: () => void;
}

export default function SettingsDialog({ open, theme, onTheme, onClose, autoRoute, onAutoRoute }: SettingsProps) {
  const opener = useRef<HTMLElement | null>(null);
  return <Dialog open={open} onOpenChange={next => { if (!next) onClose(); }}>
    <DialogContent aria-describedby={undefined}
      onOpenAutoFocus={() => { opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; }}
      onCloseAutoFocus={event => { event.preventDefault(); opener.current?.focus(); }}>
      <div className="settings-content">
        <header><DialogTitle>设置</DialogTitle><DialogClose asChild><button className="icon-button" aria-label="关闭设置"><X size={18} /></button></DialogClose></header>
        <section aria-labelledby="settings-theme">
          <h3 id="settings-theme">外观</h3>
          <div className="settings-segment" role="radiogroup" aria-label="主题">
            {themes.map(([value, label]) => <label key={value}>
              <input type="radio" name="settings-theme" value={value} checked={theme === value} onChange={() => onTheme(value)} />
              <span>{label}</span>
            </label>)}
          </div>
        </section>
        <section aria-labelledby="routing-settings">
          <h3 id="routing-settings">对话模式</h3>
          <label className="auto-route"><span>默认模式下的自动路由</span>
            <input type="checkbox" role="switch" checked={autoRoute} aria-describedby="routing-help"
              onChange={e => onAutoRoute(e.target.checked)} />
          </label>
          <p id="routing-help">开启后，智能体的路由不再询问用户</p>
        </section>
        <section aria-labelledby="settings-keys">
          <h3 id="settings-keys">快捷键</h3>
          <dl className="settings-keys">{shortcuts.map(([key, label]) => <div key={key}><dt>{label}</dt><dd><kbd>{key}</kbd></dd></div>)}</dl>
        </section>
        <section aria-labelledby="settings-data">
          <h3 id="settings-data">数据与隐私</h3>
          <ul className="settings-notes">
            <li>回复由本地部署的模型生成，资料只经本机回环地址上的服务读取。</li>
            <li>对话历史保存在本机的当前工作区，可在侧栏重命名或删除。</li>
            <li>回答引用的内容来自工具返回，请结合原文核对。</li>
          </ul>
        </section>
      </div>
    </DialogContent>
  </Dialog>;
}
