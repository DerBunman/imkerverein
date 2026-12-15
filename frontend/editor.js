import { Editor } from '@tiptap/core';
import { secureUrl, ClubLink, MediaImage } from './editor/extensions.js';
import { commands, syncFormattingControls } from './editor/toolbar.js';
import { plainDocument } from './editor/document.js';
import { installImageTools, imageSelection } from './editor/images.js';
import { installLinkSearch, installLinkCheck, applyLink } from './editor/links.js';
import { installPersistence } from './editor/persistence.js';
import { installAttachments } from './editor/attachments.js';
import StarterKit from '@tiptap/starter-kit';
import { TableKit } from '@tiptap/extension-table';

for (const root of document.querySelectorAll('[data-rich-editor]')) {
  const hidden = root.querySelector('input[name=rich]');
  const fallback = root.querySelector('textarea[name=body]');
  const status = root.querySelector('[data-editor-status]');
  const ui = root.querySelector('[data-editor-ui]');
  let editor;
  try {
    // Only the server-validated initial document, never raw invalid bound POST JSON.
    const stored = JSON.parse(root.querySelector('#rich-editor-initial').textContent);
    const initial = stored ?? plainDocument(fallback.value);
    const syncImageSelection = imageSelection(root);
    const syncToolbar = () => {
      syncImageSelection(editor);
      syncFormattingControls(root, editor);
    };
    const sync = () => {
      hidden.value = JSON.stringify(editor.getJSON());
      syncToolbar();
    };
    editor = new Editor({
      element: root.querySelector('[data-editor-surface]'),
      extensions: [
        StarterKit.configure({
          heading: { levels: [2, 3, 4] },
          code: false,
          codeBlock: false,
          link: { openOnClick: false, autolink: false, linkOnPaste: false,
            isAllowedUri: secureUrl, HTMLAttributes: { target: null, rel: 'noopener noreferrer' } },
        }),
        TableKit.configure({ table: { resizable: false } }),
        ClubLink,
        MediaImage.configure({ template: root.dataset.mediaTemplate }),
      ],
      content: initial,
      enableContentCheck: true,
      injectCSS: false,
      editorProps: {
        attributes: { role: 'textbox', 'aria-label': 'Formatierter Seiteninhalt', 'aria-multiline': 'true', tabindex: '0' },
      },
      onUpdate: () => { if (editor) sync(); },
      onSelectionUpdate: () => { if (editor) syncToolbar(); },
      onTransaction: () => { if (editor) syncToolbar(); },
    });
    sync();
    ui.hidden = false;
    root.querySelector('[data-editor-fallback]').hidden = true;
    fallback.readOnly = true;
    status.textContent = 'Änderungen werden mit „Entwurf speichern“ gesichert.';
    const form = root.closest('form');
    const activity = { saving: false, saved: false, uploading: false };
    const images = installImageTools({ root, editor, form, status, activity, sync });
    installLinkSearch(root, status);
    installLinkCheck(root, editor, form);
    const attachments = installAttachments({ form, activity, editor, syncUploadButton: images.syncUploadButton });
    installPersistence({ form, editor, status, activity, sync, syncToolbar,
      syncUploadButton: images.syncUploadButton, syncAttachmentButton: attachments?.sync });
    // Mouse toolbar actions should preserve the editor's text selection.
    root.querySelector('.editor-toolbar-main').addEventListener('mousedown', event => {
      if (event.target.closest('button')) event.preventDefault();
    });
    const tableMenu = root.querySelector('[data-table-menu]');
    document.addEventListener('click', event => {
      if (!tableMenu.contains(event.target)) tableMenu.open = false;
    });
    tableMenu.addEventListener('keydown', event => {
      if (event.key === 'Escape' && tableMenu.open) {
        event.preventDefault();
        tableMenu.open = false;
        tableMenu.querySelector('summary').focus();
      }
    });
    root.addEventListener('click', event => {
      const button = event.target.closest('button[data-command]');
      if (!button || activity.uploading || activity.saving) return;
      const command = button.dataset.command;
      if (command === 'upload') {
        images.upload(root.querySelector('#editor-image').files[0]);
        return;
      }
      if (command === 'imageText') {
        images.updateText();
        return;
      }
      const chain = editor.chain().focus();
      if (command === 'link' || command === 'internal') {
        if (!applyLink(command, root, editor, chain, status)) return;
      } else if (commands[command]) {
        commands[command](chain).run();
        if (tableMenu.contains(button)) tableMenu.open = false;
      }
      sync();
      status.textContent = 'Änderungen werden mit „Entwurf speichern“ gesichert.';
    });
  } catch {
    if (editor) editor.destroy();
    status.textContent = 'Formatierter Editor konnte nicht geladen werden. Bestehende formatierte Inhalte bleiben unverändert.';
  }
}
