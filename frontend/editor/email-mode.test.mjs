import { test } from 'node:test';
import assert from 'node:assert/strict';
import { editorMode } from './mode.js';
import { imageSelection, installImageTools } from './images.js';

test('email mode omits media images and labels the editor for e-mail', () => {
  const email = editorMode({ dataset: { editorMode: 'email' } });
  assert.equal(email.email, true);
  assert.equal(email.includeMediaImages, false);
  assert.equal(email.ariaLabel, 'Formatierter E-Mail-Inhalt');
  const content = editorMode({ dataset: { editorMode: 'content' } });
  assert.equal(content.email, false);
  assert.equal(content.includeMediaImages, true);
  assert.equal(content.ariaLabel, 'Formatierter Seiteninhalt');
  const fallback = editorMode({});
  assert.equal(fallback.email, false);
  assert.equal(fallback.includeMediaImages, true);
});

test('hidden image tools are inert in email mode', async () => {
  const root = {
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  const selection = imageSelection(root);
  assert.equal(typeof selection, 'function');
  assert.doesNotThrow(() => selection({ state: null }));
  const tools = installImageTools({
    root, editor: null, form: null, status: null, activity: null, sync: null,
  });
  assert.equal(typeof tools.upload, 'function');
  assert.equal(typeof tools.updateText, 'function');
  assert.equal(typeof tools.syncUploadButton, 'function');
  await tools.upload();
  tools.updateText();
  tools.syncUploadButton();
});
