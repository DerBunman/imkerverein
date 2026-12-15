// Preview only authorized, server-rendered library images; no upload or publication here.
{
  const library = new Map(
    Array.from(document.querySelectorAll(".theme-image-card[data-asset]"), card => [
      card.dataset.asset, card.querySelector("img"),
    ])
  );
  for (const choice of document.querySelectorAll(".theme-image-choice")) {
    const select = choice.querySelector("select");
    const preview = choice.querySelector(".theme-selected-image");
    const empty = choice.querySelector(".theme-image-empty");
    if (!select || !preview || !empty) continue;
    select.addEventListener("change", () => {
      const image = library.get(select.value);
      if (image) {
        preview.src = image.src;
        preview.alt = image.alt;
        preview.hidden = false;
        empty.hidden = true;
      } else {
        preview.removeAttribute("src");
        preview.alt = "";
        preview.hidden = true;
        empty.hidden = false;
      }
    });
  }
}

// Separate uploads save only their own slot; warn before a reload loses other edits.
{
  const editor = document.querySelector(".cms-editor");
  if (editor) {
    const snapshot = () => JSON.stringify(Array.from(new FormData(editor).entries()));
    const initial = snapshot();
    for (const upload of document.querySelectorAll(".theme-slot-form")) {
      upload.addEventListener("submit", event => {
        if (snapshot() !== initial && !window.confirm(
          "Andere Designänderungen sind noch nicht gespeichert. Upload trotzdem durchführen und diese Änderungen verwerfen?"
        )) event.preventDefault();
      });
    }
  }
}
