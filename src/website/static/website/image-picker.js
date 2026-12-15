// Enhance a server-validated native select with a local thumbnail disclosure.
(() => {
  function imageFor(option) {
    const url = option?.dataset.imageUrl;
    if (!url) return null;
    const image = document.createElement('img');
    image.className = 'image-picker-image';
    image.src = url;
    image.alt = '';
    image.loading = 'lazy';
    image.decoding = 'async';
    return image;
  }
  for (const select of document.querySelectorAll('select[data-image-picker]')) {
    const fieldLabel = select.labels?.[0];
    const label = fieldLabel?.textContent.trim() || 'Bild';
    const picker = document.createElement('details');
    picker.className = 'image-picker';
    const summary = document.createElement('summary');
    const panel = document.createElement('div');
    panel.className = 'image-picker-options';
    panel.setAttribute('role', 'group');
    panel.setAttribute('aria-label', label + ' auswählen');
    picker.append(summary, panel);
    const renderSummary = () => {
      const current = select.selectedOptions[0];
      const text = document.createElement('span');
      text.className = 'image-picker-summary-text';
      const selectedLabel = document.createElement('small');
      selectedLabel.textContent = label + ' · Ausgewählt';
      const value = document.createElement('strong');
      value.textContent = current?.textContent || 'Keine Auswahl';
      text.append(selectedLabel, value);
      const image = imageFor(current);
      summary.replaceChildren(...(image ? [image, text] : [text]));
    };
    const renderOptions = () => {
      panel.replaceChildren();
      if (!picker.open) return;
      for (const option of select.options) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'image-picker-option';
        button.disabled = option.disabled || select.disabled;
        button.setAttribute('aria-pressed', String(option.selected));
        const text = document.createElement('span');
        text.className = 'image-picker-option-text';
        const name = document.createElement('span');
        name.textContent = option.textContent;
        text.append(name);
        if (option.selected) {
          const marker = document.createElement('small');
          marker.textContent = '✓ Ausgewählt';
          text.append(marker);
        }
        const image = imageFor(option);
        button.append(...(image ? [image, text] : [text]));
        button.addEventListener('click', () => {
          if (select.disabled || option.disabled) return;
          select.value = option.value;
          picker.open = false;
          select.dispatchEvent(new Event('change', { bubbles: true }));
          summary.focus();
        });
        panel.append(button);
      }
    };
    const refresh = () => { renderSummary(); renderOptions(); };
    select.insertAdjacentElement('afterend', picker);
    picker.addEventListener('toggle', renderOptions);
    picker.addEventListener('keydown', event => {
      if (event.key === 'Escape' && picker.open) {
        event.preventDefault();
        picker.open = false;
        summary.focus();
      }
    });
    document.addEventListener('click', event => {
      if (picker.open && !picker.contains(event.target)) picker.open = false;
    });
    fieldLabel?.addEventListener('click', event => {
      if (select.hidden && !select.disabled) {
        event.preventDefault();
        summary.focus();
      }
    });
    select.addEventListener('change', refresh);
    select.addEventListener('image-picker-refresh', refresh);
    renderSummary();
    select.hidden = true;
    select.closest('.theme-image-choice')?.setAttribute('data-image-enhanced', '');
  }
})();
