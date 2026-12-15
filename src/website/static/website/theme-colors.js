// Progressive enhancement: only the existing hex inputs are submitted.
const hexPattern = /^#[0-9a-f]{6}$/i;

function previewInk(hex) {
  const channels = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
  const linear = channels.map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
  const luminance = linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722;
  return luminance > Math.sqrt(0.0525) - 0.05 ? "#000000" : "#ffffff";
}

for (const form of document.querySelectorAll(".cms-editor")) {
  const preset = form.querySelector('select[name="preset"]');
  if (!preset) continue;
  const refreshers = [];
  for (const control of form.querySelectorAll(".theme-color-control")) {
    const field = control.querySelector("[data-theme-color]");
    const picker = control.querySelector('input[type="color"]');
    if (!field || !picker || picker.type !== "color") continue;

    function refresh() {
      const inherited = field.getAttribute("data-preset-" + preset.value);
      if (hexPattern.test(inherited || "")) field.placeholder = inherited;
      const value = field.value.trim();
      const effective = value || field.placeholder;
      if (!hexPattern.test(effective)) {
        field.classList.remove("color-preview");
        return;
      }
      picker.value = effective.toLowerCase();
      field.style.setProperty("--preview-color", effective);
      field.style.setProperty("--preview-ink", previewInk(effective));
      field.classList.add("color-preview");
    }

    function choose() {
      if (!hexPattern.test(picker.value)) return;
      field.value = picker.value;
      refresh();
    }
    field.addEventListener("input", refresh);
    picker.addEventListener("input", choose);
    picker.addEventListener("change", choose);
    picker.hidden = false;
    refresh();
    refreshers.push(refresh);
  }
  preset.addEventListener("change", () => refreshers.forEach(refresh => refresh()));
}
