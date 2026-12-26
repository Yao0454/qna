export async function copyToClipboard(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch { /* Fall back to a temporary selection below. */ }
  }
  const field = document.createElement('textarea');
  const trigger = document.activeElement;
  field.value = text;
  field.style.cssText = 'position:fixed;left:-9999px;top:0';
  document.body.append(field);
  try {
    field.select();
    if (!document.execCommand('copy')) throw new Error('Copy unavailable');
  } finally {
    field.remove();
    if (trigger instanceof HTMLElement) trigger.focus();
  }
}
