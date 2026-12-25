const acceptedTypes = ['image/png', 'image/jpeg', 'image/webp'] as const;
export const imageAccept = acceptedTypes.join(',');

export function checkImage(file: File): File {
  const extension = file.name.split('.').at(-1)?.toLowerCase();
  const byExtension: Record<string, string> = { jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png', webp: 'image/webp' };
  const type = file.type || byExtension[extension ?? ''];
  if (!acceptedTypes.some(t => t === type)) throw new Error('请选择 PNG、JPEG 或 WebP 图片。');
  if (!file.size) throw new Error('图片为空，请重新选择。');
  if (file.size > 10 * 1024 * 1024) throw new Error('请选择不超过 10 MiB 的图片。');
  return file.type ? file : new File([file], file.name, { type });
}

export function imageDataUrl(blob: Blob) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error('读取图片失败，请重新选择。'));
    reader.readAsDataURL(blob);
  });
}

// Keep binary images outside the small, frequently rewritten localStorage conversation history.
function imageTransaction<T>(mode: IDBTransactionMode, operation: (store: IDBObjectStore) => IDBRequest<T>) {
  return new Promise<T>((resolve, reject) => {
    const open = indexedDB.open('qna.attachments', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('images');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const tx = db.transaction('images', mode);
      const request = operation(tx.objectStore('images'));
      tx.oncomplete = () => { db.close(); resolve(request.result); };
      tx.onabort = () => { db.close(); reject(tx.error ?? new Error('图片存储不可用。')); };
    };
  });
}

export function saveImage(id: string, image: File) {
  return imageTransaction('readwrite', store => store.put(image, id));
}

export async function readImage(id: string): Promise<Blob> {
  const blob: unknown = await imageTransaction('readonly', store => store.get(id));
  if (!(blob instanceof Blob)) throw new Error('本机未找到这张图片，请重新选择。');
  return blob;
}

export async function deleteImages(ids: string[]) {
  if (!ids.length) return;
  await imageTransaction('readwrite', store => {
    const requests = ids.map(id => store.delete(id));
    return requests[requests.length - 1];
  });
}
