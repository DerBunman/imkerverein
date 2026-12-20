import { prepareImage } from '../../src/website/static/website/image-processing.js';

export function imageSelection(root) {
  let selectedImage = null;
  const imagePanel = root.querySelector('[data-selected-image]');
  if (!imagePanel) return () => {};
  return editor => {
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
  };
}

export function installImageTools({ root, editor, form, status, activity, sync }) {
  const uploadPanel = root.querySelector('[data-image-upload]');
  const uploadOptions = root.querySelector('[data-upload-options]');
  const fileInput = root.querySelector('#editor-image');
  const uploadButton = root.querySelector('[data-command="upload"]');
  const coverToggle = root.querySelector('[data-upload-cover]');
  const coverSelect = form?.querySelector('select[name="cover_image"]');
  if (!uploadPanel || !uploadOptions || !fileInput || !uploadButton || !coverToggle || !coverSelect) {
    return { upload: async () => {}, updateText: () => {}, syncUploadButton: () => {} };
  }
  const updateAutoCover = () => {
    const automatic = [...coverSelect.options].find(option => option.value === 'auto');
    let first = null;
    editor.state.doc.descendants(node => {
      if (!first && node.type.name === 'mediaImage') first = node.attrs.id;
    });
    const url = first ? root.dataset.mediaTemplate.replace('00000000-0000-0000-0000-000000000000', first) : '';
    if (automatic && (automatic.dataset.imageUrl || '') !== url) {
      automatic.dataset.imageUrl = url;
      coverSelect.dispatchEvent(new Event('image-picker-refresh'));
    }
  };
  editor.on('update', updateAutoCover);
  updateAutoCover();
  const syncUploadButton = () => {
    uploadButton.disabled = activity.uploading || activity.saving || !fileInput.files.length;
  };
  fileInput.addEventListener('change', syncUploadButton);
  syncUploadButton();
  const upload = async (file, position = editor.state.selection.from) => {
    if (activity.uploading || activity.saving || !file) return;
    const asCover = coverToggle.checked;
    const alt = root.querySelector('#editor-image-alt').value.trim();
    const caption = root.querySelector('#editor-image-caption').value.trim();
    const data = new FormData();
    data.append('csrfmiddlewaretoken', form.querySelector('input[name=csrfmiddlewaretoken]').value);
    data.append('alt', alt);
    data.append('caption', caption);
    data.append('audience', form.querySelector('[name=audience]')?.value || 'public');
    activity.uploading = true;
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
      const option = new Option(result.alt || result.caption || 'Bild ' + result.id.slice(0, 8), result.id);
      option.dataset.imageUrl = root.dataset.mediaTemplate.replace('00000000-0000-0000-0000-000000000000', result.id);
      coverSelect.add(option);
      if (asCover) {
        coverSelect.value = result.id;
      } else if (!editor.chain().focus().insertContentAt(Math.min(position, editor.state.doc.content.size), { type: 'mediaImage', attrs: result }).run()) {
        throw new Error('Bild gespeichert, konnte aber nicht eingefügt werden.');
      }
      coverSelect.dispatchEvent(new Event('image-picker-refresh'));
      sync();
      fileInput.value = '';
      root.querySelector('#editor-image-alt').value = '';
      root.querySelector('#editor-image-caption').value = '';
      uploadOptions.open = false;
      uploadPanel.open = false;
      coverToggle.checked = false;
      status.textContent = asCover ? 'Titelbild ausgewählt. Bitte den Entwurf speichern.'
        : 'Bild eingefügt. Weitere Bilder kannst du hinzufügen oder den Entwurf speichern.';
    } catch (error) {
      status.textContent = error.message || 'Upload fehlgeschlagen.';
    } finally {
      editor.setEditable(true);
      activity.uploading = false;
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
  const updateText = () => {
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
  };
  return { upload, updateText, syncUploadButton };
}
