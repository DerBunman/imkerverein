import { secureUrl } from './extensions.js';

export function installLinkSearch(root, status) {
  const select = root.querySelector('#editor-target');
  const filters = [...root.querySelectorAll('[data-target-filter]')];
  const count = root.querySelector('[data-target-count]');
  const searchButton = root.querySelector('[data-target-search-button]');
  const types = filters.filter(button => button.dataset.targetFilter).map(button => ({
    kind: button.dataset.targetFilter,
    prefix: button.dataset.targetPrefix,
    label: button.dataset.targetGroup,
  }));
  let targets = [...select.options].map(option => [option.value, option.dataset.targetLabel]);
  let activeKind = '';
  const render = () => {
    const previous = select.value;
    const groups = [];
    let total = 0;
    for (const type of types) {
      if (activeKind && activeKind !== type.kind) continue;
      const group = document.createElement('optgroup');
      group.label = type.label;
      for (const [value, label] of targets) {
        if (typeof value !== 'string' || typeof label !== 'string' ||
            value.split(':', 1)[0] !== type.kind) continue;
        const option = new Option(type.prefix + ': ' + label, value);
        option.dataset.targetLabel = label;
        group.append(option);
        total += 1;
      }
      if (group.children.length) groups.push(group);
    }
    select.replaceChildren(...groups);
    if ([...select.options].some(option => option.value === previous)) select.value = previous;
    select.disabled = total === 0;
    count.textContent = total ? total + ' Linkziele verfügbar' : 'Keine passenden Linkziele.';
  };
  filters.forEach(button => button.addEventListener('click', () => {
    activeKind = button.dataset.targetFilter;
    filters.forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    render();
  }));
  render();
  searchButton.addEventListener('click', async () => {
    if (searchButton.disabled) return;
    searchButton.disabled = true;
    const search = root.querySelector('#editor-target-search').value.trim();
    const url = new URL(root.dataset.targetUrl, window.location.origin);
    url.searchParams.set('q', search);
    try {
      const response = await fetch(url.href, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (!response.ok) throw new Error('Linkziele konnten nicht geladen werden.');
      const result = await response.json();
      if (!Array.isArray(result.targets) ||
          !result.targets.every(item => Array.isArray(item) && item.length === 2)) {
        throw new Error('Ungültige Linkziele.');
      }
      targets = result.targets;
      render();
      status.textContent = result.targets.length ? 'Passende Linkziele geladen.' : 'Keine passenden Linkziele.';
    } catch (error) {
      status.textContent = error.message || 'Linksuche fehlgeschlagen.';
    } finally {
      searchButton.disabled = false;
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


// Explicit checks avoid a request on every keystroke. A changed document
// invalidates the displayed result until the next check or saved draft.
export function installLinkCheck(root, editor, form) {
  const button = root.querySelector('[data-link-check]');
  const panel = root.querySelector('[data-link-warnings]');
  const list = root.querySelector('[data-link-warning-list]');
  const status = root.querySelector('[data-link-check-status]');
  const audience = form.querySelector('[name=audience]');
  let version = 0;
  let checking = false;
  const invalidate = () => {
    version += 1;
    panel.hidden = true;
    status.textContent = 'Inhalt geändert. Bei Bedarf Links erneut prüfen.';
  };
  editor.on('update', invalidate);
  audience?.addEventListener('change', invalidate);
  button.addEventListener('click', async () => {
    if (checking) return;
    checking = true;
    button.disabled = true;
    const checkedVersion = version;
    const data = new URLSearchParams({
      csrfmiddlewaretoken: form.querySelector('[name=csrfmiddlewaretoken]').value,
      audience: audience ? audience.value : 'public',
      rich: JSON.stringify(editor.getJSON()),
    });
    status.textContent = 'Interne Links werden geprüft …';
    try {
      const response = await fetch(root.dataset.linkCheckUrl, {
        method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' }, body: data,
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !Array.isArray(result.warnings)) {
        throw new Error(result.error || 'Linkprüfung fehlgeschlagen. Anmeldung und Berechtigungen prüfen.');
      }
      if (checkedVersion !== version) return;
      list.replaceChildren(...result.warnings.map(label => {
        const item = document.createElement('li');
        item.textContent = label;
        return item;
      }));
      panel.hidden = result.warnings.length === 0;
      status.textContent = result.warnings.length
        ? 'Nicht verfügbare Links gefunden.'
        : 'Alle internen Links sind derzeit verfügbar.';
    } catch (error) {
      if (checkedVersion === version) {
        panel.hidden = true;
        status.textContent = error.message || 'Linkprüfung fehlgeschlagen.';
      }
    } finally {
      checking = false;
      button.disabled = false;
    }
  });
}
