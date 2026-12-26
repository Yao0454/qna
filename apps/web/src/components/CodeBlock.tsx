import { isValidElement, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Check, Copy } from 'lucide-react';
import { copyToClipboard } from '../clipboard';

function textContent(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(textContent).join('');
  if (isValidElement<{ children?: ReactNode }>(node)) return textContent(node.props.children);
  return '';
}

export default function CodeBlock({ children }: { children?: ReactNode }) {
  const element = isValidElement<{ className?: string; children?: ReactNode }>(children) ? children : null;
  const lang = /language-([\w-]+)/.exec(element?.props.className ?? '')?.[1] ?? '';
  const raw = textContent(element ? element.props.children : children).replace(/\n$/, '');
  const [copyState, setCopyState] = useState<'idle' | 'done' | 'fail'>('idle');
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  async function copyCode() {
    clearTimeout(timer.current);
    try {
      await copyToClipboard(raw);
      setCopyState('done');
    } catch {
      setCopyState('fail');
    }
    timer.current = setTimeout(() => setCopyState('idle'), 2000);
  }
  const label = copyState === 'done' ? '已复制' : copyState === 'fail' ? '复制失败' : '复制';

  return <div className="code-block">
    <div className="code-block-head">
      <span>{lang || 'code'}</span>
      <button type="button" className="code-copy" onClick={copyCode} aria-label={label === '复制' ? '复制代码' : label} title="复制代码">
        {copyState === 'done' ? <Check size={13} /> : <Copy size={13} />}<span>{label}</span>
      </button>
    </div>
    <pre>{children}</pre>
  </div>;
}
