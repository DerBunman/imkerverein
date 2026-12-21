// Optional GET-only autocomplete for portal search; all authorization stays server-side.
(() => {
  const form = document.querySelector("[data-search-form]");
  const input = form?.querySelector("[data-search-input]");
  const listbox = document.querySelector("[data-search-suggestions]");
  const status = document.querySelector("[data-search-status]");
  if (!form || !input || !listbox || !window.fetch || !window.AbortController) return;
  const minimum = Number(input.minLength) || 2;
  let timer = null;
  let controller = null;
  let version = 0;
  let activeIndex = -1;
  let pointerInList = false;

  function setExpanded(expanded) {
    input.setAttribute("aria-expanded", expanded ? "true" : "false");
  }

  function options() {
    return Array.from(listbox.querySelectorAll('[role="option"]'));
  }

  function resetActive() {
    activeIndex = -1;
    input.removeAttribute("aria-activedescendant");
    for (const option of options()) option.setAttribute("aria-selected", "false");
  }

  function hidePanel({ clearStatus = true } = {}) {
    listbox.replaceChildren();
    listbox.hidden = true;
    input.removeAttribute("aria-busy");
    if (status) status.setAttribute("aria-busy", "false");
    setExpanded(false);
    resetActive();
    if (clearStatus && status) status.textContent = "";
  }

  function abortPending() {
    window.clearTimeout(timer);
    timer = null;
    controller?.abort();
    controller = null;
    version += 1;
  }

  function clearAll() {
    abortPending();
    hidePanel();
  }

  function setActive(index) {
    const items = options();
    if (!items.length) {
      resetActive();
      return;
    }
    activeIndex = (index + items.length) % items.length;
    items.forEach((option, position) => {
      option.setAttribute("aria-selected", position === activeIndex ? "true" : "false");
    });
    input.setAttribute("aria-activedescendant", items[activeIndex].id);
  }

  function render(results) {
    listbox.replaceChildren();
    for (const result of results.slice(0, 12)) {
      if (!result || typeof result.url !== "string" || typeof result.title !== "string") continue;
      let target;
      try {
        target = new URL(result.url, window.location.href);
      } catch {
        continue;
      }
      if (target.origin !== window.location.origin) continue;
      const option = document.createElement("li");
      option.id = `portal-search-option-${listbox.children.length}`;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
      const link = document.createElement("a");
      link.href = target.href;
      link.tabIndex = -1;
      const label = document.createElement("span");
      label.className = "search-suggestion-label";
      label.textContent = typeof result.label === "string" ? result.label : "";
      const title = document.createElement("strong");
      title.textContent = result.title;
      const snippet = document.createElement("small");
      snippet.textContent = typeof result.snippet === "string" ? result.snippet : "";
      link.append(label, title, snippet);
      option.append(link);
      listbox.append(option);
      if (listbox.children.length >= 12) break;
    }
    if (!listbox.children.length) {
      hidePanel({ clearStatus: false });
      if (status) status.textContent = "Keine Vorschläge gefunden.";
      return;
    }
    listbox.hidden = false;
    input.removeAttribute("aria-busy");
    if (status) status.setAttribute("aria-busy", "false");
    setExpanded(true);
  }

  async function load(query, currentVersion) {
    if (currentVersion !== version) return;
    controller?.abort();
    controller = new AbortController();
    const url = new URL(form.action || window.location.href, window.location.href);
    url.search = "";
    url.searchParams.set("q", query);
    url.searchParams.set("format", "json");
    try {
      const response = await fetch(url, {
        credentials: "same-origin", mode: "same-origin", redirect: "error", cache: "no-store",
        signal: controller.signal, headers: {"X-Requested-With": "XMLHttpRequest"},
      });
      if (!response.ok || !response.headers.get("Content-Type")?.includes("application/json")) {
        throw new Error("Unexpected search response");
      }
      const data = await response.json();
      if (currentVersion !== version || !listbox.isConnected) return;
      if (!data || data.query !== query || !Array.isArray(data.results)) {
        throw new Error("Stale search response");
      }
      render(data.results);
      if (status && data.results.length) {
        status.textContent = `${Math.min(data.results.length, 12)} Vorschläge geladen.`;
      }
    } catch (error) {
      if (error?.name === "AbortError" || currentVersion !== version) return;
      hidePanel();
      if (status) status.textContent = "Vorschläge konnten nicht geladen werden. Bitte regulär suchen.";
    }
  }

  input.addEventListener("input", (event) => {
    if (event.isComposing) return;
    abortPending();
    hidePanel();
    const currentVersion = version;
    const query = input.value.trim();
    if (query.length < minimum) return;
    input.setAttribute("aria-busy", "true");
    if (status) {
      status.setAttribute("aria-busy", "true");
      status.textContent = "Vorschläge werden geladen …";
    }
    timer = window.setTimeout(() => load(query, currentVersion), 350);
  });

  input.addEventListener("keydown", (event) => {
    const items = options();
    if (event.key === "ArrowDown") {
      if (!listbox.hidden && items.length) {
        event.preventDefault();
        setActive(activeIndex + 1);
      }
      return;
    }
    if (event.key === "ArrowUp") {
      if (!listbox.hidden && items.length) {
        event.preventDefault();
        setActive(activeIndex - 1);
      }
      return;
    }
    if (event.key === "Escape") {
      if (!listbox.hidden || timer || controller) {
        event.preventDefault();
        abortPending();
        hidePanel();
      }
      return;
    }
    if (event.key === "Enter" && !listbox.hidden && activeIndex >= 0) {
      const link = items[activeIndex]?.querySelector("a");
      if (link) {
        event.preventDefault();
        window.location.assign(link.href);
      }
      return;
    }
    if (event.key === "Tab") {
      abortPending();
      hidePanel();
    }
  });

  input.addEventListener("focusout", (event) => {
    if (pointerInList) return;
    if (event.relatedTarget && listbox.contains(event.relatedTarget)) return;
    abortPending();
    hidePanel();
  });
  listbox.addEventListener("pointerdown", () => {
    pointerInList = true;
  });
  document.addEventListener("pointerup", () => {
    pointerInList = false;
  });
  document.addEventListener("pointercancel", () => {
    pointerInList = false;
  });

  form.addEventListener("submit", () => clearAll());
  document.addEventListener("click", (event) => {
    if (!form.contains(event.target) && !listbox.contains(event.target)) {
      abortPending();
      hidePanel();
    }
  });
})();
