import { checkEditorLimits } from './document.js';

export function installPersistence({ form, editor, status, activity, sync, syncToolbar, syncUploadButton }) {
    const snapshot = () => JSON.stringify([...new FormData(form)].filter(([name]) => name !== 'csrfmiddlewaretoken'));
    const initialSnapshot = snapshot();
    window.addEventListener('beforeunload', event => {
      if (!activity.saved && (activity.uploading || activity.saving || snapshot() !== initialSnapshot)) {
        event.preventDefault();
        event.returnValue = '';
      }
    });
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (activity.uploading || activity.saving) { status.textContent = 'Ein Vorgang läuft noch.'; return; }
      try {
        checkEditorLimits(editor.getJSON());
      } catch (error) {
        status.textContent = error.message;
        return;
      }
      sync();
      activity.saving = true;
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
        activity.saved = true;
        window.location.assign(target.href);
      } catch (error) {
        status.textContent = error.message || 'Speichern fehlgeschlagen. Eingaben bleiben erhalten.';
      } finally {
        activity.saving = false;
        fields.forEach(field => { field.disabled = false; });
        syncUploadButton();
        editor.setEditable(true);
        syncToolbar();
      }
    });
}
