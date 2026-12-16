// Store navigation preferences locally; authorization is always server-side.
const portal = document.querySelector(".portal[data-account]");
if (portal) {
  const menu = portal.querySelector("details.portal-menu");
  if (menu) {
    const mobile = window.matchMedia("(max-width: 850px)");
    const syncMenu = () => { menu.open = !mobile.matches; };
    syncMenu();
    mobile.addEventListener("change", syncMenu);
    window.addEventListener("pageshow", (event) => {
      if (event.persisted && mobile.matches) menu.open = false;
    });
    const sidebar = menu.closest(".portal-nav");
    sidebar.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && mobile.matches && menu.open) {
        event.preventDefault();
        menu.open = false;
        menu.querySelector("summary").focus();
      }
    });
  }
  for (const group of portal.querySelectorAll("details[data-group]")) {
    const key = "iv-portal:" + portal.dataset.account + ":" + group.dataset.group;
    try {
      if (!group.querySelector('[aria-current="page"]')) {
        const saved = localStorage.getItem(key);
        if (saved !== null) group.open = saved === "open";
      }
      group.addEventListener("toggle", () => {
        try {
          localStorage.setItem(key, group.open ? "open" : "closed");
        } catch {
          // Browser storage can be disabled. Native disclosure still works.
        }
      });
    } catch {
      // Native disclosure still works without browser storage.
    }
  }
}

// Copy only values already rendered by the authorized server response.
if (portal) {
  const copyReady = new WeakSet();
  function initializeCopyButtons(root) {
    for (const button of root.querySelectorAll("[data-copy-text]")) {
      if (copyReady.has(button)) continue;
      copyReady.add(button);
      button.hidden = false;
    const label = button.getAttribute("aria-label");
    let resetTimer;
    button.addEventListener("click", async () => {
      const value = button.dataset.copyText;
      if (!value) return;
      try {
        await navigator.clipboard.writeText(value);
      } catch {
        // Clipboard API can be unavailable on local HTTP or denied by the browser.
        window.prompt("Zum Kopieren markieren:", value);
        return;
      }
      button.classList.add("is-copied");
      button.title = "Kopiert";
      button.setAttribute("aria-label", "Kopiert");
      const feedback = portal.querySelector("[data-copy-feedback]");
      if (feedback) feedback.textContent = "In die Zwischenablage kopiert.";
      window.clearTimeout(resetTimer);
      resetTimer = window.setTimeout(() => {
        button.classList.remove("is-copied");
        button.title = label;
        button.setAttribute("aria-label", label);
        if (feedback) feedback.textContent = "";
      }, 1800);
    });
    }
  }
  initializeCopyButtons(portal);
  document.addEventListener("portal:list-updated", event => initializeCopyButtons(event.detail.root));
}

// Import review convenience only: validation and mutation remain server-side.
for (const form of document.querySelectorAll('[data-import-selection]')) {
  const controls = form.querySelector('[data-import-controls]');
  const boxes = Array.from(form.querySelectorAll('input[name="update_rows"]:not([disabled])'));
  if (!controls || !boxes.length) continue;
  const count = controls.querySelector('[data-import-count]');
  const refresh = () => { count.textContent = `${boxes.filter(box => box.checked).length} von ${boxes.length} Änderungen ausgewählt`; };
  controls.querySelector('[data-import-all]').addEventListener('click', () => { boxes.forEach(box => { box.checked = true; }); refresh(); });
  controls.querySelector('[data-import-none]').addEventListener('click', () => { boxes.forEach(box => { box.checked = false; }); refresh(); });
  form.addEventListener('change', refresh);
  controls.hidden = false;
  refresh();
}
