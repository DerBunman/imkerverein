// Inline details are fetched on demand; ordinary links remain a no-JS fallback.
(() => {
  if (!window.fetch || !window.AbortController) return;
  const states = new WeakMap();

  function close(link, row, state) {
    state.controller?.abort();
    state.controller = null;
    link.setAttribute("aria-expanded", "false");
    row.hidden = true;
    state.panel.setAttribute("aria-busy", "false");
    state.status.textContent = "";
    state.content.replaceChildren();
  }

  async function load(link, row, state, url, pagination = false) {
    state.controller?.abort();
    const controller = new AbortController();
    state.controller = controller;
    row.hidden = false;
    link.setAttribute("aria-expanded", "true");
    state.panel.setAttribute("aria-busy", "true");
    state.status.textContent = "Mitgliedspositionen werden geladen …";
    if (!pagination) state.content.replaceChildren();
    try {
      const endpoint = new URL(url, document.baseURI);
      if (endpoint.origin !== window.location.origin) throw new Error("Unexpected origin");
      const response = await fetch(endpoint, {
        headers: {"X-Association-Drilldown": "1"},
        credentials: "same-origin", mode: "same-origin", redirect: "error", cache: "no-store",
        signal: controller.signal,
      });
      if (!response.ok || response.headers.get("X-Association-Drilldown") !== "1") {
        throw new Error("Unexpected detail response");
      }
      const parsed = new DOMParser().parseFromString(await response.text(), "text/html");
      const fragment = parsed.body.firstElementChild;
      if (!fragment || fragment.dataset.associationFragment !== link.dataset.associationToggle) {
        throw new Error("Unexpected detail fragment");
      }
      if (state.controller !== controller || row.hidden) return;
      const moveFocus = pagination && state.content.contains(document.activeElement);
      state.content.replaceChildren(fragment);
      // The shared pagination uses relative query links. Resolve against the
      // fragment endpoint, not the surrounding overview document.
      for (const pageLink of state.content.querySelectorAll(".portal-pagination a[href]")) {
        pageLink.href = new URL(pageLink.getAttribute("href"), endpoint).href;
      }
      state.status.textContent = "";
      if (moveFocus) {
        const heading = state.content.querySelector("h3");
        if (heading) {
          heading.tabIndex = -1;
          heading.focus({preventScroll: true});
        }
      }
    } catch (error) {
      if (state.controller !== controller || error.name === "AbortError") return;
      state.content.replaceChildren();
      state.status.textContent = "Mitgliedspositionen konnten nicht geladen werden. Bitte zuklappen und erneut öffnen.";
    } finally {
      if (state.controller === controller) state.panel.setAttribute("aria-busy", "false");
    }
  }

  function ordinaryClick(event) {
    return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey;
  }

  for (const link of document.querySelectorAll("[data-association-toggle]")) {
    const row = document.getElementById(link.getAttribute("aria-controls"));
    const panel = row?.querySelector("[data-association-panel]");
    if (!panel) continue;
    const state = {
      panel, status: panel.querySelector("[data-association-status]"),
      content: panel.querySelector("[data-association-content]"), controller: null,
    };
    if (!state.status || !state.content) continue;
    states.set(link, state);
    link.addEventListener("click", (event) => {
      if (!ordinaryClick(event)) return;
      event.preventDefault();
      if (link.getAttribute("aria-expanded") === "true") {
        close(link, row, states.get(link));
      } else {
        load(link, row, states.get(link), link.href);
      }
    });
    panel.addEventListener("click", (event) => {
      const pageLink = event.target.closest(".portal-pagination a[href]");
      if (!pageLink || !ordinaryClick(event)) return;
      event.preventDefault();
      load(link, row, state, pageLink.href, true);
    });
  }
})();
