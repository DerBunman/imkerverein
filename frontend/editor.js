import { Editor, Node, mergeAttributes } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { TableKit } from '@tiptap/extension-table';

const secureUrl = value => {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password &&
      (!url.port || url.port === '443') && !/[\s\\]/u.test(value);
  } catch {
    return false;
  }
};

const ClubLink = Node.create({
  name: 'clubLink',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,
  addAttributes() {
    return {
      target: { default: 'action:account' },
      label: { default: '' },
      button: { default: false },
    };
  },
  // No arbitrary HTML import for internal references. Copy/paste uses text.
  parseHTML() { return []; },
  renderHTML({ node }) {
    return ['span', mergeAttributes({ 'data-club-link': '', contenteditable: 'false' }), node.attrs.label];
  },
});

function plainDocument(text) {
  return { type: 'doc', content: text.split(/\r?\n/).map(line => ({
    type: 'paragraph', ...(line ? { content: [{ type: 'text', text: line }] } : {}),
  })) };
}

for (const root of document.querySelectorAll('[data-rich-editor]')) {
  const hidden = root.querySelector('input[name=rich]');
  const fallback = root.querySelector('textarea[name=body]');
  const status = root.querySelector('[data-editor-status]');
  const ui = root.querySelector('[data-editor-ui]');
  let editor;
  try {
    const initial = hidden.value ? JSON.parse(hidden.value) : plainDocument(fallback.value);
    const sync = () => {
      hidden.value = JSON.stringify(editor.getJSON());
      for (const button of root.querySelectorAll('button[aria-pressed]')) {
        button.setAttribute('aria-pressed', String(editor.isActive(button.dataset.command)));
      }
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
      ],
      content: initial,
      enableContentCheck: true,
      injectCSS: false,
      editorProps: {
        attributes: { role: 'textbox', 'aria-label': 'Formatierter Seiteninhalt', 'aria-multiline': 'true', tabindex: '0' },
      },
      onUpdate: () => { if (editor) sync(); },
      onSelectionUpdate: () => { if (editor) sync(); },
    });
    sync();
    ui.hidden = false;
    root.querySelector('[data-editor-fallback]').hidden = true;
    fallback.readOnly = true;
    status.textContent = 'Änderungen werden mit „Entwurf speichern“ gesichert.';
    const commands = {
      paragraph: chain => chain.setParagraph(),
      h2: chain => chain.toggleHeading({ level: 2 }),
      h3: chain => chain.toggleHeading({ level: 3 }),
      bold: chain => chain.toggleBold(),
      italic: chain => chain.toggleItalic(),
      underline: chain => chain.toggleUnderline(),
      bulletList: chain => chain.toggleBulletList(),
      orderedList: chain => chain.toggleOrderedList(),
      blockquote: chain => chain.toggleBlockquote(),
      undo: chain => chain.undo(),
      redo: chain => chain.redo(),
      table: chain => chain.insertTable({ rows: 3, cols: 3, withHeaderRow: true }),
      row: chain => chain.addRowAfter(),
      column: chain => chain.addColumnAfter(),
      deleteTable: chain => chain.deleteTable(),
      unlink: chain => chain.unsetLink(),
    };
    root.addEventListener('click', event => {
      const button = event.target.closest('button[data-command]');
      if (!button) return;
      const command = button.dataset.command;
      const chain = editor.chain().focus();
      if (command === 'link') {
        const href = root.querySelector('#editor-external-url').value.trim();
        if (!secureUrl(href) || editor.state.selection.empty) {
          status.textContent = 'Bitte Text markieren und einen gültigen HTTPS-Link eingeben.';
          return;
        }
        chain.setLink({ href }).run();
      } else if (command === 'internal') {
        const select = root.querySelector('#editor-target');
        const label = root.querySelector('#editor-label').value.trim();
        if (!select.value || !label) {
          status.textContent = 'Bitte Ziel und Linktext auswählen.';
          return;
        }
        chain.insertContent({ type: 'clubLink', attrs: {
          target: select.value, label, button: root.querySelector('#editor-cta').checked,
        } }).run();
      } else if (commands[command]) {
        commands[command](chain).run();
      }
      sync();
      status.textContent = 'Änderungen werden mit „Entwurf speichern“ gesichert.';
    });
    root.closest('form').addEventListener('submit', sync);
  } catch {
    if (editor) editor.destroy();
    status.textContent = 'Formatierter Editor konnte nicht geladen werden. Bestehende formatierte Inhalte bleiben unverändert.';
  }
}
