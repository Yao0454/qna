import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const vite = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)), configFile: false,
  optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true, watch: null, hmr: false },
});
after(() => vite.close());
const { checkImage } = await vite.ssrLoadModule('/src/images.ts');
const { assistantRequest } = await vite.ssrLoadModule('/src/local-chat.ts');

test('validates supported image types and the byte limit before storing the attachment', () => {
  const png = new File(['test'], 'a.png', { type: 'image/png' });
  assert.equal(checkImage(png), png);
  assert.equal(checkImage(new File(['test'], 'upload.JPEG')).type, 'image/jpeg');
  assert.throws(() => checkImage(new File(['test'], 'invalid.svg', { type: 'image/svg+xml' })));
  assert.throws(() => checkImage(new File([], 'empty.png', { type: 'image/png' })));
  assert.throws(() => checkImage(new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'too-big.webp', { type: 'image/webp' })));
});

test('sends the attachment only on its own turn and keeps image-only history valid', () => {
  const image = { name: 'sample.png', data_url: 'data:image/png;base64,iVBORw0KGgo=' };
  const initial = assistantRequest([], '', undefined, image);
  assert.deepEqual(initial.image, image);
  assert.equal(initial.messages[0].content, '请查看这张图片。');
  const follow = assistantRequest([{ image: { id: 'a', name: image.name }, question: '', text: '已收到' }], '继续');
  assert.equal(follow.messages.length, 3);
  assert.ok(follow.messages[0].content.trim());
  assert.equal(follow.image, undefined);
  assert.ok(!JSON.stringify(follow).includes('base64'));
});
