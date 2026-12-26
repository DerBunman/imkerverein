// Progressive enhancement: the server computes all prices and validates quantities.
(() => {
  const form = document.querySelector("[data-order-preview-form]");
  const result = document.querySelector("[data-order-preview-result]");
  const status = document.querySelector("[data-order-preview-status]");
  if (!form || !result || !status || !window.fetch || !window.AbortController) return;

  let timer;
  let controller;
  let revision = 0;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null && text !== "") node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function render(data) {
    const fragment = element("div");
    fragment.setAttribute("data-order-preview-fragment", "");
    if (data.variable_pending) {
      fragment.append(element(
        "p",
        "Verbindliche Bestellung: Der endgültige Staffelpreis wird nach Bestellschluss über die Gesamtmenge der Kampagne pro Produkt festgelegt. Die angezeigte Spanne „von–bis“ ist der voraussichtliche Rechnungsbetrag (günstigste bis teuerste mögliche Staffelstufe). Eine Forderung entsteht erst mit der Preisfeststellung.",
        "muted",
      ));
    } else if (data.all_priced) {
      fragment.append(element(
        "p",
        "Serverberechnete Vorschau aus den eingegebenen Mengen. Verbindlich ist die Prüfung beim Abschluss.",
        "muted",
      ));
    }
    if (data.errors.length) {
      const alert = element("div");
      alert.setAttribute("role", "alert");
      alert.append(element("p", "Bitte Mengen prüfen"));
      const list = element("ul");
      for (const message of data.errors) list.append(element("li", message));
      alert.append(list);
      fragment.append(alert);
    }
    if (data.rows.length) {
      const wrap = element("div", "", "portal-table-wrap");
      wrap.setAttribute("tabindex", "0");
      const table = element("table", "", "portal-table");
      const head = element("thead");
      const headRow = element("tr");
      for (const [label, className] of [
        ["Produkt", ""], ["Menge", ""], ["Einzelpreis", "portal-amount"], ["Summe", "portal-amount"],
      ]) {
        const th = element("th", label);
        th.scope = "col";
        if (className) th.className = className;
        headRow.append(th);
      }
      head.append(headRow);
      const body = element("tbody");
      for (const row of data.rows) {
        const tr = element("tr");
        const product = element("th");
        product.scope = "row";
        product.append(document.createTextNode(row.product));
        const small = element("small", `${row.unit}`);
        product.append(small);
        const quantity = element("td", row.quantity === null ? "—" : row.quantity);
        const unitPrice = element("td", row.unit_price, "portal-amount");
        const lineTotal = element("td", row.line_total, "portal-amount");
        if (row.error) {
          const error = element("small", row.error);
          error.setAttribute("role", "alert");
          lineTotal.append(error);
        }
        tr.append(product, quantity, unitPrice, lineTotal);
        body.append(tr);
      }
      table.append(head, body);
      wrap.append(table);
      fragment.append(wrap);
    } else {
      fragment.append(element("p", "Noch keine Menge ausgewählt.", "muted"));
    }
    const total = element("div", "", "portal-review-total");
    total.append(element(
      "span",
      data.variable_pending ? "Voraussichtlicher Rechnungsbetrag (von–bis)" : "Voraussichtliche Gesamtsumme",
    ));
    const value = element("strong", data.total_label);
    value.setAttribute("data-order-preview-total", "");
    total.append(value);
    fragment.append(total);
    result.replaceChildren(fragment);
  }

  async function update(expected) {
    if (expected !== revision) return;
    const request = new AbortController();
    controller = request;
    result.setAttribute("aria-busy", "true");
    status.textContent = "Vorschau wird aktualisiert …";
    try {
      const endpoint = new URL(form.getAttribute("action") || window.location.href, document.baseURI);
      if (endpoint.origin !== window.location.origin) throw new Error("Unexpected origin");
      const body = new FormData(form);
      body.set("action", "preview");
      const response = await fetch(endpoint, {
        method: "POST",
        body,
        headers: {"X-Order-Preview": "1", "X-Requested-With": "XMLHttpRequest"},
        credentials: "same-origin",
        mode: "same-origin",
        redirect: "error",
        cache: "no-store",
        signal: request.signal,
      });
      if (response.headers.get("X-Order-Preview") !== "1" ||
          !response.headers.get("Content-Type")?.includes("application/json") || !response.ok) {
        throw new Error("Unexpected preview response");
      }
      const data = await response.json();
      if (!data || !Array.isArray(data.rows) || !Array.isArray(data.errors) ||
          data.rows.length > 200 || data.errors.length > 200 || typeof data.total_label !== "string") {
        throw new Error("Invalid preview payload");
      }
      if (expected !== revision) return;
      const tokenInput = form.querySelector('input[name="preview_token"]');
      if (tokenInput) tokenInput.value = typeof data.preview_token === "string" ? data.preview_token : "";
      render(data);
      status.textContent = data.has_errors
        ? "Bitte die Hinweise in der Vorschau beachten."
        : "Vorschau aktualisiert.";
    } catch (error) {
      if (expected !== revision || error.name === "AbortError") return;
      result.replaceChildren();
      status.textContent = "Vorschau nicht verfügbar. Bitte „Vorschau berechnen“ verwenden; beim Abschluss prüft der Server verbindlich.";
    } finally {
      if (expected === revision) result.setAttribute("aria-busy", "false");
    }
  }

  function schedule() {
    revision += 1;
    const expected = revision;
    window.clearTimeout(timer);
    controller?.abort();
    const tokenInput = form.querySelector('input[name="preview_token"]');
    if (tokenInput) tokenInput.value = "";
    status.textContent = "Vorschau wird aktualisiert …";
    timer = window.setTimeout(() => update(expected), 350);
  }

  function relevant(event) {
    const name = event.target.name || "";
    if (name.startsWith("qty_")) schedule();
  }

  form.addEventListener("input", relevant);
  form.addEventListener("change", relevant);
  form.addEventListener("submit", (event) => {
    if (event.submitter?.value === "preview") {
      event.preventDefault();
      schedule();
      return;
    }
    revision += 1;
    window.clearTimeout(timer);
    controller?.abort();
  });
})();
