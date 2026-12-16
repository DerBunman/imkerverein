import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

// Load the same ES module used by both the static browser script and the editor bundle.
// The static directory has no Node package.json; a data URL keeps the source unchanged.
const source = await readFile(new URL('../../src/website/static/website/image-processing.js', import.meta.url), 'utf8');
const { prepareImage } = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
const mib = 1024 * 1024;

function image(width, height, outputSizes = []) {
  let closed = false;
  const calls = [];
  globalThis.createImageBitmap = async () => ({width, height, close(){closed = true;}});
  const canvas = {
    width: 0, height: 0,
    getContext(){return {drawImage(){}}},
    toBlob(cb, type){
      calls.push([this.width, this.height, type]);
      cb(new Blob([new Uint8Array(outputSizes.shift() ?? 1024)], {type}));
    },
  };
  globalThis.document = {createElement: () => canvas};
  return {calls, canvas, closed: () => closed};
}

const png = new File([new Uint8Array(100)], 'test.png', {type:'image/png'});
test('original kept when in envelope', async () => {
  const m = image(1000, 1000);
  assert.equal(await prepareImage(png), png);
  assert(m.closed());
  assert.equal(m.calls.length, 0);
});
test('identity threshold resizes while editor retains valid original', async () => {
  let m = image(2000, 1000);
  assert.equal(await prepareImage(png), png);
  assert(m.closed());
  m = image(2000, 1000);
  const out = await prepareImage(png, {maxOriginalEdge:1600});
  assert.equal(out.type, 'image/png');
  assert.deepEqual(m.calls, [[1600, 800, 'image/png']]);
  assert(m.closed());
});
test('oversize encoding retries with smaller dimensions', async () => {
  const m = image(3000, 2000, [5*mib, 200]);
  const out = await prepareImage(png);
  assert.equal(out.size, 200);
  assert.equal(out.type, 'image/png');
  assert.equal(m.calls.length, 2);
  assert.equal(m.calls[1][0], 1200);
  assert(m.closed());
  assert.equal(m.canvas.width, 1);
});
test('reject invalid format before decoding', async () => {
  await assert.rejects(prepareImage(new File(['x'], 'x.gif', {type:'image/gif'})), /JPEG/);
});
test('reject oversized original before decoding', async () => {
  await assert.rejects(prepareImage({type:'image/png',size:21*mib}), /20 MiB/);
});
test('reject oversized dimensions and close bitmap', async () => {
  const m = image(7000, 7000);
  await assert.rejects(prepareImage(png), /40 Megapixel/);
  assert(m.closed());
});
test('no replacement support preserves small image and rejects large file', async () => {
  assert.equal(await prepareImage(png,{canReplaceFile:false}), png);
  await assert.rejects(prepareImage({type:'image/png',size:5*mib},{canReplaceFile:false}), /4 MiB/);
});

test('profile preparation reduces large originals to its target byte size', async () => {
  const m = image(6000, 4000, [700*1024, 420*1024]);
  const original = new File([new Uint8Array(8*mib)], 'large.webp', {type:'image/webp'});
  const out = await prepareImage(original, {maxOriginalEdge:1600, targetBytes:512*1024});
  assert.equal(out.name, 'bild.webp');
  assert.equal(out.size, 420*1024);
  assert.deepEqual(m.calls, [[1600, 1067, 'image/webp'], [1200, 800, 'image/webp']]);
  assert(m.closed());
});
