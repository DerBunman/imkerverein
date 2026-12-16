// Filter a bounded, already authorized selection; the server remains authoritative.
(() => {
  const form = document.querySelector("[data-batch-select]");
  const tools = form?.querySelector("[data-batch-tools]");
  if (!tools) return;
  const rows = [...form.querySelectorAll("[data-batch-row]")];
  const search = tools.querySelector("[data-batch-search]");
  const filter = tools.querySelector("[data-batch-filter]");
  const count = tools.querySelector("[data-batch-count]");
  const format = new Intl.NumberFormat("de-DE", {style: "currency", currency: "EUR"});
  const selected = () => rows.flatMap(row => {
    const box = row.querySelector("input[name=members]");
    return box?.checked ? [{box, hidden: row.hidden}] : [];
  });
  function update() {
    const term = search.value.toLocaleLowerCase("de-DE").trim();
    let visible = 0;
    for (const row of rows) {
      row.hidden = !row.querySelector("[data-batch-name]").textContent.toLocaleLowerCase("de-DE").includes(term)
        || Boolean(filter.value && row.dataset.batchState !== filter.value);
      if (!row.hidden) visible += 1;
    }
    const items = selected();
    const cents = items.reduce((sum, item) => sum + Number(item.box.dataset.batchCents), 0);
    const hidden = items.filter(item => item.hidden).length;
    count.textContent = visible + " von " + rows.length + " sichtbar · " + items.length + " ausgewählt · "
      + format.format(cents / 100) + (hidden ? " · " + hidden + " ausgewählte außerhalb des Filters" : "")
      + " · unverbindliche Auswahlsumme";
  }
  tools.hidden = false;
  search.addEventListener("input", update);
  filter.addEventListener("change", update);
  form.addEventListener("change", update);
  tools.querySelector("[data-batch-all]")?.addEventListener("click", () => {
    for (const row of rows) if (!row.hidden) {
      const box = row.querySelector("input[name=members]");
      if (box) box.checked = true;
    }
    update();
  });
  tools.querySelector("[data-batch-clear]")?.addEventListener("click", () => {
    for (const item of selected()) item.box.checked = false;
    update();
  });
  update();
})();
