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
  marks: '',
  addAttributes() {
    return {
      target: { default: 'action:account' },
      label: { default: '' },
      button: { default: false },
    };
  },
  // Copy/paste preserves only bounded typed references; never trusts HTML URLs.
  parseHTML() {
    return [{ tag: 'span[data-club-link][data-club-target]', getAttrs: el => {
      const target = el.getAttribute('data-club-target') || '';
      const label = el.textContent || '';
      if (!/^(action:account|page:(home|history|goals|board|join|contact|imprint|privacy)|news:news-[0-9a-f]{24})$/.test(target) ||
          !label.trim() || label.length > 120) return false;
      return { target, label, button: el.getAttribute('data-club-button') === 'true' };
    } }];
  },
  renderHTML({ node }) {
    return ['span', mergeAttributes({ 'data-club-link': '', contenteditable: 'false',
      'data-club-target': node.attrs.target, 'data-club-button': String(node.attrs.button) }), node.attrs.label];
  },
});

const MediaImage = Node.create({
  name: 'mediaImage',
  group: 'block',
  atom: true,
  draggable: true,
  addOptions() { return { template: '' }; },
  addAttributes() { return { id: { default: '' }, alt: { default: '' }, caption: { default: '' } }; },
  parseHTML() {
    return [{ tag: 'figure[data-media-id]', getAttrs: el => {
      const id = el.getAttribute('data-media-id') || '';
      if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(id)) return false;
      const alt = el.querySelector('img')?.getAttribute('alt') || '';
      const caption = el.querySelector('figcaption')?.textContent || '';
      if (alt.length > 240 || caption.length > 240) return false;
      return { id, alt, caption };
    } }];
  },
  renderHTML({ node }) {
    const { id, alt, caption } = node.attrs;
    if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(id)) return ['p', {}, 'Bild nicht verfügbar'];
    const src = this.options.template.replace('00000000-0000-0000-0000-000000000000', id);
    return ['figure', { 'data-media-id': id }, ['img', { src, alt }], ...(caption ? [['figcaption', {}, caption]] : [])];
  },
});

async function prepareImage(file) {
  const maxInput = 4 * 1024 * 1024;
  if (!['image/jpeg', 'image/png'].includes(file.type) || file.size > 20 * 1024 * 1024) {
    throw new Error('Nur JPEG/PNG bis 20 MiB vor der lokalen Verkleinerung sind zulässig.');
  }
  if (typeof createImageBitmap !== 'function') {
    if (file.size > maxInput) throw new Error('Bitte das Bild vor dem Hochladen verkleinern.');
    return file;
  }
  const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
  try {
    if (!bitmap.width || !bitmap.height || bitmap.width * bitmap.height > 40_000_000) {
      throw new Error('Bildabmessungen zu groß. Bitte zuerst verkleinern.');
    }
    if (file.size <= maxInput && bitmap.width * bitmap.height <= 4_000_000 && Math.max(bitmap.width, bitmap.height) <= 4096) {
      return file;
    }
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Bild konnte nicht lokal verkleinert werden.');
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, file.type, 0.85));
    canvas.width = canvas.height = 1;
    if (!blob || blob.size > maxInput || blob.type !== file.type) throw new Error('Verkleinertes Bild ist zu groß oder hat ein falsches Format.');
    return new File([blob], file.type === 'image/png' ? 'bild.png' : 'bild.jpg', { type: blob.type });
  } finally {
    bitmap.close();
  }
}

function checkEditorLimits(doc) {
  let nodes = 0;
  let links = 0;
  function walk(node, depth) {
    if (++nodes > 1200 || depth > 10) throw new Error('Der Inhalt ist zu groß oder zu tief verschachtelt.');
    if (node.type === 'clubLink' && ++links > 32) throw new Error('Maximal 32 interne Links pro Artikel.');
    if (node.type === 'table') {
      const rows = node.content || [];
      if (rows.length > 30 || rows.some(row => (row.content || []).length > 12)) {
        throw new Error('Tabellen dürfen höchstens 30 Zeilen und 12 Spalten haben.');
      }
      if (new Set(rows.map(row => (row.content || []).length)).size > 1) throw new Error('Tabellen müssen rechteckig sein.');
    }
    if (['tableCell', 'tableHeader'].includes(node.type)) {
      if ((node.attrs?.rowspan ?? 1) !== 1 || (node.attrs?.colspan ?? 1) !== 1 ||
          node.attrs?.colwidth != null || node.attrs?.align != null) {
        throw new Error('Verbundene, individuell breite oder ausgerichtete Tabellenzellen werden nicht unterstützt.');
      }
    }
    for (const child of node.content || []) walk(child, depth + 1);
  }
  walk(doc, 0);
}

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
    // Only the server-validated initial document, never raw invalid bound POST JSON.
    const stored = JSON.parse(root.querySelector('#rich-editor-initial').textContent);
    const initial = stored ?? plainDocument(fallback.value);
    let selectedImage = null;
    const imagePanel = root.querySelector('[data-selected-image]');
    const uploadPanel = root.querySelector('[data-image-upload]');
    const uploadOptions = root.querySelector('[data-upload-options]');
    const fileInput = root.querySelector('#editor-image');
    const uploadButton = root.querySelector('[data-command="upload"]');
    const syncToolbar = () => {
      const selection = editor.state.selection;
      const node = selection.node;
      imagePanel.hidden = node?.type.name !== 'mediaImage';
      if (!imagePanel.hidden) {
        const image = JSON.stringify([selection.from, node.attrs.id, node.attrs.alt, node.attrs.caption]);
        if (image !== selectedImage) {
          root.querySelector('#editor-selected-alt').value = node.attrs.alt;
          root.querySelector('#editor-selected-caption').value = node.attrs.caption;
          selectedImage = image;
        }
      } else {
        selectedImage = null;
      }
      for (const button of root.querySelectorAll('button[aria-pressed]')) {
        const command = button.dataset.command;
        const heading = /^h([23])$/.exec(command);
        const active = heading ? editor.isActive('heading', { level: Number(heading[1]) }) : editor.isActive(command);
        button.setAttribute('aria-pressed', String(active));
      }
      for (const command of ['undo', 'redo']) {
        root.querySelector(`[data-command="${command}"]`).disabled = !editor.can()[command]();
      }
      const tableMenu = root.querySelector('[data-table-menu]');
      const inTable = editor.isActive('table');
      tableMenu.dataset.inTable = String(inTable);
      const tableActions = {
        row: 'addRowAfter', column: 'addColumnAfter', deleteRow: 'deleteRow',
        deleteColumn: 'deleteColumn', deleteTable: 'deleteTable',
      };
      tableMenu.querySelector('[data-command="table"]').disabled = inTable;
      for (const [command, action] of Object.entries(tableActions)) {
        tableMenu.querySelector(`[data-command="${command}"]`).disabled = !inTable || !editor.can()[action]();
      }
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
    const snapshot = () => JSON.stringify([...new FormData(form)].filter(([name]) => name !== 'csrfmiddlewaretoken'));
    const initialSnapshot = snapshot();
    let saving = false;
    let saved = false;
    let uploading = false;
    const syncUploadButton = () => {
      uploadButton.disabled = uploading || saving || !fileInput.files.length;
    };
    fileInput.addEventListener('change', syncUploadButton);
    syncUploadButton();
    window.addEventListener('beforeunload', event => {
      if (!saved && (uploading || saving || snapshot() !== initialSnapshot)) {
        event.preventDefault();
        event.returnValue = '';
      }
    });
    const upload = async (file, position = editor.state.selection.from) => {
      if (uploading || saving || !file) return;
      const alt = root.querySelector('#editor-image-alt').value.trim();
      const caption = root.querySelector('#editor-image-caption').value.trim();
      const data = new FormData();
      data.append('csrfmiddlewaretoken', form.querySelector('input[name=csrfmiddlewaretoken]').value);
      data.append('alt', alt);
      data.append('caption', caption);
      data.append('audience', form.querySelector('select[name=audience]')?.value || 'public');
      uploading = true;
      syncUploadButton();
      editor.setEditable(false);
      status.textContent = 'Bild wird lokal vorbereitet und hochgeladen.';
      try {
        data.append('image', await prepareImage(file));
        const response = await fetch(root.dataset.uploadUrl, {
          method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' }, body: data,
        });
        if (!response.ok) {
          const result = await response.json().catch(() => ({}));
          throw new Error(result.error || 'Upload fehlgeschlagen. MFA und Datei prüfen.');
        }
        const result = await response.json();
        if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(result.id)) throw new Error('Ungültige Bildreferenz.');
        editor.setEditable(true);
        if (!editor.chain().focus().insertContentAt(Math.min(position, editor.state.doc.content.size), { type: 'mediaImage', attrs: result }).run()) {
          throw new Error('Bild gespeichert, konnte aber nicht eingefügt werden.');
        }
        sync();
        fileInput.value = '';
        root.querySelector('#editor-image-alt').value = '';
        root.querySelector('#editor-image-caption').value = '';
        uploadOptions.open = false;
        uploadPanel.open = false;
        status.textContent = 'Bild eingefügt. Weitere Bilder kannst du hinzufügen oder den Entwurf speichern.';
      } catch (error) {
        status.textContent = error.message || 'Upload fehlgeschlagen.';
      } finally {
        editor.setEditable(true);
        uploading = false;
        syncUploadButton();
      }
    };
    root.querySelector('[data-editor-surface]').addEventListener('drop', event => {
      if (event.dataTransfer?.files.length) {
        event.preventDefault();
        event.stopPropagation();
        if (event.dataTransfer.files.length === 1) {
          const position = editor.view.posAtCoords({ left: event.clientX, top: event.clientY })?.pos;
          upload(event.dataTransfer.files[0], position);
        }
        else status.textContent = 'Bitte jeweils ein Bild hochladen.';
      }
    }, true);
    root.querySelector('[data-editor-surface]').addEventListener('dragover', event => {
      if (event.dataTransfer?.types.includes('Files')) event.preventDefault();
    });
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
      deleteRow: chain => chain.deleteRow(),
      deleteColumn: chain => chain.deleteColumn(),
      deleteTable: chain => chain.deleteTable(),
      unlink: chain => chain.unsetLink(),
    };
    root.querySelector('[data-target-search-button]').addEventListener('click', async () => {
      const select = root.querySelector('#editor-target');
      const search = root.querySelector('#editor-target-search').value.trim();
      const url = new URL(root.dataset.targetUrl, window.location.origin);
      url.searchParams.set('q', search);
      try {
        const response = await fetch(url.href, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
        if (!response.ok) throw new Error('Linkziele konnten nicht geladen werden.');
        const result = await response.json();
        select.replaceChildren(...result.targets.map(([value, label]) => new Option(label, value)));
        status.textContent = result.targets.length ? 'Passende Linkziele geladen.' : 'Keine passenden Linkziele.';
      } catch (error) {
        status.textContent = error.message || 'Linksuche fehlgeschlagen.';
      }
    });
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
      if (!button || uploading || saving) return;
      const command = button.dataset.command;
      if (command === 'upload') {
        upload(root.querySelector('#editor-image').files[0]);
        return;
      }
      if (command === 'imageText') {
        const selected = editor.state.selection.node;
        if (selected?.type.name !== 'mediaImage') {
          status.textContent = 'Bitte zuerst das Bild im Editor auswählen.';
          return;
        }
        const alt = root.querySelector('#editor-selected-alt').value.trim();
        const caption = root.querySelector('#editor-selected-caption').value.trim();
        if (!editor.chain().focus().updateAttributes('mediaImage', { alt, caption }).run()) {
          status.textContent = 'Bildtexte konnten nicht übernommen werden.';
          return;
        }
        sync();
        status.textContent = 'Bildtexte übernommen. Entwurf speichern.';
        return;
      }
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
        if (tableMenu.contains(button)) tableMenu.open = false;
      }
      sync();
      status.textContent = 'Änderungen werden mit „Entwurf speichern“ gesichert.';
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (uploading || saving) { status.textContent = 'Ein Vorgang läuft noch.'; return; }
      try {
        checkEditorLimits(editor.getJSON());
      } catch (error) {
        status.textContent = error.message;
        return;
      }
      sync();
      saving = true;
      editor.setEditable(false);
      const data = new URLSearchParams(new FormData(form));
      const fields = [...form.querySelectorAll('input:not([type=hidden]), select, textarea, button')].filter(field => !field.disabled);
      fields.forEach(field => { field.disabled = true; });
      try {
        const response = await fetch(form.action || window.location.href, {
          method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' }, body: data,
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok || !result.url) {
          const errors = Object.values(result.errors || {}).flat().map(error => error.message).join(' ');
          throw new Error(errors || result.error || 'Speichern fehlgeschlagen. Berechtigungen/MFA prüfen. Eingaben bleiben erhalten.');
        }
        const target = new URL(result.url, window.location.origin);
        if (target.origin !== window.location.origin) throw new Error('Ungültiges Speicherziel.');
        saved = true;
        window.location.assign(target.href);
      } catch (error) {
        status.textContent = error.message || 'Speichern fehlgeschlagen. Eingaben bleiben erhalten.';
      } finally {
        saving = false;
        fields.forEach(field => { field.disabled = false; });
        syncUploadButton();
        editor.setEditable(true);
        syncToolbar();
      }
    });
  } catch {
    if (editor) editor.destroy();
    status.textContent = 'Formatierter Editor konnte nicht geladen werden. Bestehende formatierte Inhalte bleiben unverändert.';
  }
}
