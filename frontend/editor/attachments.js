export function installAttachments({ form, activity, editor, syncUploadButton }) {
  const panel = form.querySelector('[data-attachment-editor]');
  if (!panel) return;
  const disclosure = panel.querySelector('[data-attachment-upload]');
  const choices = panel.querySelector('[data-attachment-choices]');
  const file = panel.querySelector('#attachment-file');
  const label = panel.querySelector('#attachment-label');
  const button = panel.querySelector('[data-upload-attachment]');
  const status = panel.querySelector('[data-attachment-status]');
  const checked = () => choices.querySelectorAll('input[name=attachments]:checked').length;
  const sync = () => { button.disabled = activity.uploading || activity.saving || !file.files.length; };
  file.addEventListener('change', sync);
  disclosure.hidden = false;
  sync();
  button.addEventListener('click', async () => {
    if (activity.uploading || activity.saving || !file.files.length) return;
    if (checked() >= 10) { status.textContent = 'Maximal zehn Anhänge pro Fassung.'; return; }
    const selected = file.files[0];
    if (selected.size > 4 * 1024 * 1024) { status.textContent = 'Maximal 4 MiB je PDF.'; return; }
    const data = new FormData();
    data.append('csrfmiddlewaretoken', form.querySelector('[name=csrfmiddlewaretoken]').value);
    data.append('audience', form.querySelector('select[name=audience]')?.value || 'public');
    data.append('label', label.value.trim() || selected.name.slice(0, 120));
    data.append('file', selected);
    activity.uploading = true;
    sync();
    syncUploadButton();
    editor.setEditable(false);
    status.textContent = 'PDF wird hochgeladen und geprüft …';
    try {
      const response = await fetch(panel.dataset.uploadUrl, {
        method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' }, body: data,
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(result.id)) {
        throw new Error(result.error || 'Upload fehlgeschlagen. PDF und Anmeldung prüfen.');
      }
      const row = document.createElement('label');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.name = 'attachments';
      checkbox.value = result.id;
      checkbox.checked = true;
      row.append(checkbox, document.createTextNode(' ' + result.label + ' (' + Math.round(result.size / 1024) + ' KiB)'));
      choices.append(row);
      file.value = '';
      label.value = '';
      status.textContent = 'PDF ausgewählt. Bitte Entwurf speichern.';
    } catch (error) {
      status.textContent = error.message || 'PDF konnte nicht hochgeladen werden.';
    } finally {
      activity.uploading = false;
      sync();
      syncUploadButton();
      editor.setEditable(true);
    }
  });
  return { sync };
}
