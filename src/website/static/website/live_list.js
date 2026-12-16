// Opt-in GET-only progressive lists. All data and permissions remain server-rendered.
(() => {
  if (!window.fetch || !window.AbortController || !window.DOMParser || !window.history.pushState) return;
  const states = new WeakMap();
  const account = document.querySelector(".portal[data-account]")?.dataset.account;
  const endpoint = (url) => {
    const target = new URL(url, window.location.href);
    if (target.origin !== window.location.origin || target.pathname !== window.location.pathname) {
      throw new Error("Unexpected list route");
    }
    target.hash = "";
    return target;
  };

  function stateFor(root) {
    if (!states.has(root)) states.set(root, {timer: null, request: null, version: 0, pending: false});
    return states.get(root);
  }

  function cancel(state) {
    window.clearTimeout(state.timer);
    state.request?.abort();
    state.request = null;
    state.version += 1;
  }

  function formUrl(form) {
    const url = endpoint(form.action || window.location.href);
    url.search = new URLSearchParams(new FormData(form)).toString();
    return url;
  }

  function mark(root, pending, message) {
    const result = root.querySelector("[data-live-results]");
    result?.setAttribute("aria-busy", String(pending));
    if (result) result.inert = pending;
    const actions = root.querySelector("[data-live-action-panel]");
    if (actions) actions.inert = pending;
    const status = root.querySelector("[data-live-status]");
    if (status) status.textContent = message;
  }

  async function load(root, url, mode, version, focusResults) {
    const state = stateFor(root);
    const controller = new AbortController();
    state.request = controller;
    try {
      const response = await fetch(url, {
        credentials: "same-origin", mode: "same-origin", redirect: "error", cache: "no-store",
        signal: controller.signal, headers: {"X-Requested-With": "XMLHttpRequest"},
      });
      if (!response.ok || !response.headers.get("Content-Type")?.includes("text/html")) {
        throw new Error("Unexpected list response");
      }
      const body = await response.text();
      if (body.length > 2000000) throw new Error("List response too large");
      const parsed = new DOMParser().parseFromString(body, "text/html");
      if (account && parsed.querySelector(".portal[data-account]")?.dataset.account !== account) {
        throw new Error("Account changed");
      }
      const fragment = Array.from(parsed.querySelectorAll("[data-live-list]")).find(
        (item) => item.dataset.liveList === root.dataset.liveList,
      );
      if (!fragment || fragment.querySelector("script, iframe, object, embed")) {
        throw new Error("Unexpected list fragment");
      }
      const postForms = fragment.querySelectorAll("form[method=post]");
      if (postForms.length && (!root.hasAttribute("data-live-actions") ||
          !fragment.hasAttribute("data-live-actions") || Array.from(postForms).some(form =>
            new URL(form.getAttribute("action") || url, url).origin !== window.location.origin ||
            !form.querySelector("input[name=csrfmiddlewaretoken]")))) {
        throw new Error("Unexpected action forms");
      }
      if (version !== state.version || !root.isConnected) return;
      const active = document.activeElement;
      const inputId = root.contains(active) && active.matches("input[type=search]") ? active.id : null;
      const start = inputId ? active.selectionStart : null;
      const end = inputId ? active.selectionEnd : null;
      root.replaceChildren(...Array.from(fragment.childNodes, (node) => document.importNode(node, true)));
      if (mode === "replace") history.replaceState(null, "", url);
      else if (url.href !== window.location.href) history.pushState(null, "", url);
      mark(root, false, "Liste aktualisiert.");
      if (inputId) {
        const input = document.getElementById(inputId);
        if (input && root.contains(input)) {
          input.focus({preventScroll: true});
          if (start !== null && end !== null) input.setSelectionRange(start, end);
        }
      } else if (focusResults) {
        root.querySelector("[data-live-results]")?.focus({preventScroll: true});
      }
      document.dispatchEvent(new CustomEvent("portal:list-updated", {detail: {root}}));
    } catch (error) {
      if (version !== state.version || error.name === "AbortError") return;
      // Do not continue to display stale protected rows after failed or denied reads.
      root.querySelector("[data-live-results]")?.replaceChildren();
      root.querySelector("[data-live-action-panel]")?.replaceChildren();
      document.dispatchEvent(new CustomEvent("portal:list-failed", {detail: {root}}));
      mark(root, false, "Die Liste konnte nicht aktualisiert werden. Bitte regulär laden.");
      const fallback = root.querySelector("[data-live-fallback]");
      if (fallback) {
        fallback.href = url.href;
        fallback.hidden = false;
      }
    } finally {
      if (version === state.version) {
        state.request = null;
        state.pending = false;
      }
    }
  }

  function schedule(root, url, delay, mode, focusResults = false) {
    const state = stateFor(root);
    cancel(state);
    state.pending = true;
    const version = state.version;
    mark(root, true, "Liste wird aktualisiert …");
    const fallback = root.querySelector("[data-live-fallback]");
    if (fallback) fallback.hidden = true;
    state.timer = window.setTimeout(() => load(root, url, mode, version, focusResults), delay);
  }

  document.addEventListener("input", (event) => {
    const field = event.target;
    if (!field.matches("input[type=search]") || event.isComposing) return;
    const form = field.closest("[data-live-form]");
    const root = form?.closest("[data-live-list]");
    if (root) schedule(root, formUrl(form), 350, "replace");
  });
  document.addEventListener("change", (event) => {
    const field = event.target;
    if (!field.matches("select, input[type=checkbox], input[type=date]")) return;
    const form = field.closest("[data-live-form]");
    const root = form?.closest("[data-live-list]");
    if (root && form.checkValidity()) schedule(root, formUrl(form), 0, "push", true);
  });
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches("[data-live-form]") || form.method.toLowerCase() !== "get") return;
    const root = form.closest("[data-live-list]");
    if (!root) return;
    const url = formUrl(form);
    event.preventDefault();
    schedule(root, url, 0, "push", true);
  });
  document.addEventListener("click", (event) => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest("[data-live-reset], .portal-pagination a[href], .news-pagination a[href]");
    const root = link?.closest("[data-live-list]");
    if (!root) return;
    let url;
    try { url = endpoint(link.href); } catch { return; }
    event.preventDefault();
    if (stateFor(root).pending && !link.hasAttribute("data-live-reset")) return;
    schedule(root, url, 0, "push", true);
  });
  window.addEventListener("popstate", () => {
    if (document.querySelector("[data-live-list]")) window.location.reload();
  });
})();
