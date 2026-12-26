import { useEffect, useRef, useState } from 'react';
import { ImageIcon, Plus, X } from 'lucide-react';
import { Dialog, DialogClose, DialogContent, DialogTitle } from './ui/dialog';
import { imageAccept, readImage } from '../images';
import type { Turn } from '../types';
import '../images.css';

export function AddImage({ onSelect, disabled, variant = 'image' }: { onSelect: (file: File) => void; disabled: boolean; variant?: 'image' | 'plus' }) {
  const picker = useRef<HTMLInputElement>(null);
  return <>
    <button type="button" className={`icon-button add-image${variant === 'plus' ? ' add-image-plus' : ''}`} onClick={() => picker.current?.click()}
      disabled={disabled} aria-label="添加图片" title="添加图片">{variant === 'plus' ? <Plus size={22} /> : <ImageIcon size={19} />}</button>
    <input ref={picker} type="file" accept={imageAccept} hidden onChange={event => {
      const file = event.currentTarget.files?.[0];
      event.currentTarget.value = '';
      if (file) onSelect(file);
    }} />
  </>;
}

export function ImagePreview({ blob, name, onRemove }: { blob: Blob; name: string; onRemove?: () => void }) {
  const [url, setUrl] = useState('');
  const [expanded, setExpanded] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const next = URL.createObjectURL(blob);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [blob]);
  return <div className={'image-attachment' + (onRemove ? ' is-draft' : '')}>
    <button type="button" ref={trigger} className="image-preview" title={name} aria-label={'查看图片 ' + name}
      onClick={() => setExpanded(true)}>{url && <img src={url} alt={name} />}</button>
    {onRemove && <button type="button" className="image-remove" onClick={onRemove} aria-label="移除图片" title="移除图片"><X size={13} /></button>}
    <Dialog open={expanded} onOpenChange={setExpanded}>
      <DialogContent aria-describedby={undefined} onCloseAutoFocus={event => { event.preventDefault(); trigger.current?.focus(); }}>
        <div className="attachment-lightbox">
          <header><DialogTitle>{name}</DialogTitle><DialogClose asChild><button type="button" className="icon-button" aria-label="关闭图片"><X size={18} /></button></DialogClose></header>
          {url && <img src={url} alt={name} />}
        </div>
      </DialogContent>
    </Dialog>
  </div>;
}

export function SentImage({ image }: { image: NonNullable<Turn['image']> }) {
  const [blob, setBlob] = useState<Blob | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let active = true;
    readImage(image.id).then(file => {
      if (active) setBlob(file);
    }).catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [image.id]);
  if (!blob) return <span className="image-placeholder"><ImageIcon size={14} />{image.name}{error && ' · 本机图片不可用'}</span>;
  return <ImagePreview blob={blob} name={image.name} />;
}
