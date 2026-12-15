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
