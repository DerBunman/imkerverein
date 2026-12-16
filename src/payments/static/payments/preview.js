// Explicit read-only endpoint; never submit or replay a booking.
(() => {
  if (!window.fetch || !window.AbortController) return;
  for (const form of document.querySelectorAll("[data-payment-preview-url]")) {
    const panel = form.querySelector("[data-payment-preview]");
    const status = panel?.querySelector("[data-preview-status]");
    const result = panel?.querySelector("[data-preview-result]");
    const amount = form.elements.namedItem("amount");
    if (!status || !result || !amount) continue;
    const endpoint = new URL(form.dataset.paymentPreviewUrl, document.baseURI);
    if (endpoint.origin !== window.location.origin) continue;
    let timer;
    let current;
    let revision = 0;
    panel.hidden = false;
    function element(tag, value, className) {
      const node = document.createElement(tag);
      if (value) node.textContent = value;
      if (className) node.className = className;
      return node;
    }
    function render(data) {
      const metrics = element("div", "", "payment-preview-metrics");
      for (const item of data.metrics) {
        const card = element("div");
        card.append(element("small", item.label), element("strong", item.amount));
        metrics.append(card);
      }
      result.replaceChildren(metrics);
      if (data.positions.length) {
        const list = element("dl", "", "portal-review-lines");
        for (const item of data.positions) {
          const line = element("div");
          line.append(element("dt", item.label), element("dd", item.amount));
          list.append(line);
        }
        result.append(list);
      }
      result.append(element("p", data.note, "muted payment-preview-note"));
    }
    async function calculate(expected) {
      const controller = new AbortController();
      current = controller;
      try {
        const response = await fetch(endpoint, {
          method: "POST", body: new FormData(form), credentials: "same-origin", mode: "same-origin",
          redirect: "error", cache: "no-store", signal: controller.signal,
          headers: {"Accept": "application/json"},
        });
        if (!response.headers.get("Content-Type")?.includes("application/json")) throw new Error("Unexpected response");
        const data = await response.json();
        if (expected !== revision) return;
        if (!response.ok) {
          status.textContent = typeof data.error === "string" ? data.error : "Vorschau nicht verfügbar.";
          return;
        }
        if (!Array.isArray(data.metrics) || !Array.isArray(data.positions) ||
            data.metrics.length > 10 || data.positions.length > 100) throw new Error("Unexpected preview");
        render(data);
        status.textContent = "Vorschau aktualisiert.";
      } catch (error) {
        if (expected !== revision || error.name === "AbortError") return;
        status.textContent = "Vorschau nicht verfügbar. Eingaben prüfen oder erneut ändern; beim Speichern erfolgt die verbindliche Prüfung.";
      } finally {
        if (expected === revision) result.setAttribute("aria-busy", "false");
      }
    }
    function schedule() {
      revision += 1;
      window.clearTimeout(timer);
      current?.abort();
      result.replaceChildren();
      if (!amount.value.trim()) {
        status.textContent = "Bitte Betrag eingeben.";
        result.setAttribute("aria-busy", "false");
        return;
      }
      status.textContent = "Vorschau wird berechnet …";
      result.setAttribute("aria-busy", "true");
      const expected = revision;
      timer = window.setTimeout(() => calculate(expected), 350);
    }
    function relevant(event) {
      const name = event.target.name || "";
      if (["amount", "donation", "method", "received_on", "occurred_on", "keep_credit",
        "allocation", "target", "kind"].includes(name) || /^(allocation_|release_)/.test(name)) schedule();
    }
    form.addEventListener("input", relevant);
    form.addEventListener("change", relevant);
    form.addEventListener("submit", () => {
      revision += 1;
      window.clearTimeout(timer);
      current?.abort();
    });
    if (amount.value.trim()) schedule();
  }
})();
