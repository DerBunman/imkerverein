// Explicit, bounded invitation review across GET-only list navigation.
(() => {
  const root = document.querySelector('[data-live-list="members"]');
  if (!root || !window.fetch || !window.AbortController || !window.DOMParser) return;
  const selected = new Map();
  const keyOf = value => value.split(":")[0];
  const checkboxes = () => [...root.querySelectorAll('input[name=selected][form=member-batch]')];
  const form = () => root.querySelector("#member-batch");
  function resetConfirmation() {
    const confirm = form()?.elements.namedItem("confirm");
    if (confirm) confirm.checked = false;
  }
  function refresh(open = false) {
    const currentForm = form();
    const review = currentForm?.querySelector("[data-member-selection-review]");
    if (!review) {
      selected.clear();
      return;
    }
    const visible = new Set(checkboxes().map(box => box.value));
    const visibleKeys = new Set([...root.querySelectorAll("[data-member-key]")].map(row => row.dataset.memberKey));
    for (const value of [...selected.keys()]) {
      if (visibleKeys.has(keyOf(value)) && !visible.has(value)) selected.delete(value);
    }
    for (const box of checkboxes()) box.checked = selected.has(box.value);
    const entries = review.querySelector("[data-selection-entries]");
    const hidden = review.querySelector("[data-selection-hidden]");
    entries.replaceChildren();
    hidden.replaceChildren();
    for (const [value, label] of selected) {
      const row = document.createElement("div");
      row.className = "member-selected-entry";
      const text = document.createElement("span");
      text.textContent = label;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "button secondary";
      remove.textContent = "Entfernen";
      remove.dataset.selectionRemove = value;
      remove.setAttribute("aria-label", label + " aus Auswahl entfernen");
      row.append(text, remove);
      entries.append(row);
      if (!visible.has(value)) {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = "selected";
        input.value = value;
        hidden.append(input);
      }
    }
    review.querySelector("[data-selection-count]").textContent =
      selected.size + " von maximal 25 ausgewählt · " + [...selected.keys()].filter(value => !visible.has(value)).length
      + " auf anderen Seiten oder außerhalb des Filters.";
    review.hidden = false;
    if (open && selected.size) currentForm.closest("details").open = true;
  }
  root.addEventListener("change", event => {
    const box = event.target;
    if (!box.matches('input[name=selected][form=member-batch]')) return;
    if (box.checked) {
      if (selected.size >= 25) {
        box.checked = false;
        const review = form()?.querySelector("[data-member-selection-review]");
        if (review) {
          form().closest("details").open = true;
          review.querySelector("[data-selection-count]").textContent = "Maximal 25 Empfänger je Versand möglich.";
        }
        return;
      }
      selected.set(box.value, box.getAttribute("aria-label") || box.value);
    } else {
      selected.delete(box.value);
    }
    resetConfirmation();
    refresh();
  });
  root.addEventListener("click", event => {
    const remove = event.target.closest("[data-selection-remove]");
    if (remove) selected.delete(remove.dataset.selectionRemove);
    else if (event.target.closest("[data-selection-clear]")) selected.clear();
    else return;
    resetConfirmation();
    refresh();
  });
  root.addEventListener("submit", event => {
    if (event.target.id !== "member-batch") return;
    if (!selected.size || selected.size > 25) {
      event.preventDefault();
      refresh(true);
    }
  });
  document.addEventListener("portal:list-updated", event => {
    if (event.detail.root !== root) return;
    resetConfirmation();
    refresh(true);
  });
  document.addEventListener("portal:list-failed", event => {
    if (event.detail.root === root) selected.clear();
  });
  window.addEventListener("pageshow", event => {
    if (!event.persisted) return;
    selected.clear();
    resetConfirmation();
    refresh();
  });
  for (const box of checkboxes()) if (box.checked && selected.size < 25) {
    selected.set(box.value, box.getAttribute("aria-label") || box.value);
  }
  resetConfirmation();
  refresh();
})();
