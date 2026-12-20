import { Editor } from '@tiptap/core';
import { secureUrl, ClubLink, MediaImage } from './editor/extensions.js';
import { commands, syncFormattingControls } from './editor/toolbar.js';
import { plainDocument } from './editor/document.js';
import { installImageTools, imageSelection } from './editor/images.js';
import { editorMode } from './editor/mode.js';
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
    const mode = editorMode(root);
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
        ...(mode.includeMediaImages ? [MediaImage.configure({ template: root.dataset.mediaTemplate })] : []),
      ],
      content: initial,
      enableContentCheck: true,
      injectCSS: false,
      editorProps: {
        attributes: {
          role: 'textbox',
          'aria-label': mode.ariaLabel,
          'aria-multiline': 'true', tabindex: '0',
        },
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
    const toolbar = root.querySelector('.editor-toolbar-main');
    toolbar.addEventListener('mousedown', event => {
      if (event.target.closest('.editor-button-group > button, [data-table-menu] button')) {
        event.preventDefault();
      }
    });
    const menus = [...toolbar.querySelectorAll('.editor-dropdown')];
    document.addEventListener('click', event => {
      for (const menu of menus) {
        if (!menu.contains(event.target)) menu.open = false;
      }
    });
    for (const menu of menus) {
      menu.addEventListener('toggle', () => {
        if (menu.open) {
          for (const other of menus) if (other !== menu) other.open = false;
        }
      });
      menu.addEventListener('keydown', event => {
        if (event.key === 'Escape' && menu.open) {
          event.preventDefault();
          menu.open = false;
          menu.querySelector('summary').focus();
        }
      });
    }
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
      } else {
        return;
      }
      const menu = button.closest('.editor-dropdown');
      if (menu) menu.open = false;
      sync();
      status.textContent = 'Änderungen werden mit „Entwurf speichern“ gesichert.';
    });
  } catch {
    if (editor) editor.destroy();
    status.textContent = 'Formatierter Editor konnte nicht geladen werden. Bestehende formatierte Inhalte bleiben unverändert.';
  }
}
