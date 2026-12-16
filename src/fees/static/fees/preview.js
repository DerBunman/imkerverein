// Progressive enhancement: the existing POST remains the only calculator.
const form = document.querySelector("[data-fee-preview-form]");
const result = document.querySelector("[data-fee-preview-result]");
const status = document.querySelector("[data-fee-preview-status]");

if (form && result && status && window.fetch && window.AbortController) {
  form.querySelector("[data-fee-preview-hint]").hidden = false;
  let timer;
  let controller;
  let revision = 0;
  let nativeFallback = false;

  function invalidate() {
    window.clearTimeout(timer);
    controller?.abort();
    revision += 1;
    result.replaceChildren();
    result.setAttribute("aria-busy", "false");
    return revision;
  }

  async function calculate(expected) {
    if (expected !== revision) return;
    if (!form.checkValidity()) {
      status.textContent = "Bitte die Eingaben vervollständigen oder korrigieren.";
      return;
    }
    const request = new AbortController();
    controller = request;
    result.setAttribute("aria-busy", "true");
    status.textContent = "Beitrag wird berechnet …";
    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: {"X-Fee-Preview": "1"},
        credentials: "same-origin",
        mode: "same-origin",
        redirect: "error",
        cache: "no-store",
        signal: request.signal,
      });
      if (response.headers.get("X-Fee-Preview") !== "1" ||
          (response.status !== 200 && response.status !== 400)) {
        throw new Error("Unexpected preview response");
      }
      const html = await response.text();
      if (expected !== revision) return;
      const parsed = new DOMParser().parseFromString(html, "text/html");
      result.replaceChildren(...parsed.body.childNodes);
      status.textContent = response.ok
        ? "Beitragsvorschau aktualisiert."
        : "Bitte die Hinweise zur Berechnung beachten.";
    } catch (error) {
      if (expected !== revision || error.name === "AbortError") return;
      nativeFallback = true;
      status.textContent = "Automatische Berechnung nicht verfügbar. Bitte „Beitrag berechnen“ verwenden.";
    } finally {
      if (expected === revision) result.setAttribute("aria-busy", "false");
    }
  }

  function scheduleCalculation() {
    const expected = invalidate();
    if (nativeFallback) return;
    status.textContent = "Beitrag wird aktualisiert …";
    timer = window.setTimeout(() => calculate(expected), 350);
  }

  form.addEventListener("input", scheduleCalculation);
  form.addEventListener("change", scheduleCalculation);
  form.addEventListener("submit", (event) => {
    if (nativeFallback) return;
    event.preventDefault();
    calculate(invalidate());
  });
}
