import { secureUrl } from './extensions.js';

export function installLinkSearch(root, status) {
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
}

export function applyLink(command, root, editor, chain, status) {
      if (command === 'link') {
        const href = root.querySelector('#editor-external-url').value.trim();
        if (!secureUrl(href) || editor.state.selection.empty) {
          status.textContent = 'Bitte Text markieren und einen gültigen HTTPS-Link eingeben.';
          return false;
        }
        chain.setLink({ href }).run();
      } else if (command === 'internal') {
        const select = root.querySelector('#editor-target');
        const label = root.querySelector('#editor-label').value.trim();
        if (!select.value || !label) {
          status.textContent = 'Bitte Ziel und Linktext auswählen.';
          return false;
        }
        chain.insertContent({ type: 'clubLink', attrs: {
          target: select.value, label, button: root.querySelector('#editor-cta').checked,
        } }).run();
      }
    return true;
}
