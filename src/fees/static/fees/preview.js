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
    result.setAttribute("data-stale", "");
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
      // Named controls (e.g. the annual form\u0027s action buttons) can shadow form.action.
      const endpoint = new URL(form.getAttribute("action") || window.location.href, document.baseURI);
      const response = await fetch(endpoint, {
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
      const focusId = result.contains(document.activeElement) ? document.activeElement.id : "";
      result.replaceChildren(...parsed.body.childNodes);
      result.removeAttribute("data-stale");
      result.removeAttribute("data-scope-changing");
      if (focusId) document.getElementById(focusId)?.focus({preventScroll: true});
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

  function scheduleCalculation(event) {
    const target = event.target;
    if (form.hasAttribute("data-annual-declaration") && !["count", "options"].includes(target.name)) return;
    if (target.name === "membership_type" || target.name === "association_group") {
      result.setAttribute("data-scope-changing", "");
      for (const option of result.querySelectorAll('input[name="options"]')) {
        option.checked = false;
        option.disabled = true;
      }
      const assumption = result.querySelector('[name="assumption"]');
      if (assumption) {
        assumption.value = "";
        assumption.disabled = true;
      }
    } else if (target.name === "options" && target.checked && target.dataset.optionGroup) {
      for (const option of result.querySelectorAll('input[name="options"]')) {
        if (option !== target && option.dataset.optionGroup === target.dataset.optionGroup) {
          option.checked = false;
        }
      }
    }
    const expected = invalidate();
    nativeFallback = false;
    status.textContent = "Beitrag wird aktualisiert …";
    timer = window.setTimeout(() => calculate(expected), 350);
  }

  form.addEventListener("input", scheduleCalculation);
  form.addEventListener("change", scheduleCalculation);
  form.addEventListener("submit", (event) => {
    if (form.hasAttribute("data-annual-declaration") && event.submitter?.value !== "preview") {
      window.clearTimeout(timer);
      controller?.abort();
      return;
    }
    if (nativeFallback) return;
    event.preventDefault();
    calculate(invalidate());
  });
}
