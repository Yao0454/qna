import { useEffect, useRef, useState } from 'react';
import { Check, Copy, QrCode, X } from 'lucide-react';
import { Dialog, DialogClose, DialogContent, DialogTitle } from './ui/dialog';
import { copyToClipboard } from '../clipboard';
import appQrUrl from '../assets/app-qr.svg';
import './qr-modal.css';

export const SHARE_QR_URL = 'https://1.13.195.109:5173/';

interface QrCodeButtonProps {
  mobile?: boolean;
}

export function QrCodeButton({ mobile = false }: QrCodeButtonProps) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => () => clearTimeout(timerRef.current), []);

  async function handleCopy() {
    try {
      await copyToClipboard(SHARE_QR_URL);
      setCopied(true);
      clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be blocked in restricted contexts; URL remains selectable.
    }
  }

  return <>
    <button
      ref={triggerRef}
      type="button"
      className={mobile ? 'm-circle-btn' : 'icon-button'}
      aria-label="打开访问二维码"
      title="扫码访问"
      onClick={() => setOpen(true)}
    >
      <QrCode size={mobile ? 19 : 17} />
    </button>
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent
        className="workbench-dialog qr-modal"
        aria-describedby={undefined}
        onCloseAutoFocus={event => {
          event.preventDefault();
          triggerRef.current?.focus();
        }}
      >
        <div className="qr-modal-shell">
          <header className="qr-modal-header">
            <DialogTitle asChild><h2>扫码访问</h2></DialogTitle>
            <DialogClose asChild>
              <button type="button" className="icon-button" aria-label="关闭二维码">
                <X size={18} />
              </button>
            </DialogClose>
          </header>
          <div className="qr-modal-body">
            <div className="qr-modal-frame">
              <img
                src={appQrUrl}
                alt={`扫码访问 ${SHARE_QR_URL}`}
                className="qr-modal-image"
                width={256}
                height={256}
              />
            </div>
            <div className="qr-modal-url-row">
              <span className="qr-modal-url" title={SHARE_QR_URL}>{SHARE_QR_URL}</span>
              <button
                type="button"
                className="qr-modal-copy"
                data-copied={copied || undefined}
                aria-label={copied ? '已复制链接' : '复制链接'}
                title={copied ? '已复制' : '复制链接'}
                onClick={() => void handleCopy()}
              >
                {copied ? <Check size={14} /> : <Copy size={14} />}
              </button>
            </div>
            <p className="qr-modal-hint">使用手机扫描二维码即可打开页面</p>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  </>;
}
