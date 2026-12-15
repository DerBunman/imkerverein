import { prepareImage } from "./image-processing.js";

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

// Keep the server's 4 MiB / 4 MP decoder envelope unchanged.
// Browser preparation is convenience only, not a security boundary.
// Separate uploads apply only their own slot; warn before a reload loses other edits.
{
  const editor = document.querySelector(".cms-editor");
  if (editor) {
    const snapshot = () => JSON.stringify(Array.from(new FormData(editor).entries()));
    const initial = snapshot();
    let uploading = false;
    for (const deletion of document.querySelectorAll(".theme-delete-form")) {
      deletion.addEventListener("submit", event => {
        if (uploading || (snapshot() !== initial && !window.confirm(
          "Änderungen an der Vereinsidentität sind noch nicht gespeichert. Bild trotzdem löschen und diese Änderungen verwerfen?"
        ))) event.preventDefault();
      });
    }
    for (const upload of document.querySelectorAll(".theme-slot-form")) {
      upload.addEventListener("submit", async event => {
        event.preventDefault();
        if (uploading) return;
        if (snapshot() !== initial && !window.confirm(
          "Andere Änderungen an der Vereinsidentität sind noch nicht gespeichert. Upload trotzdem durchführen und diese Änderungen verwerfen?"
        )) return;
        const input = upload.elements.namedItem("image");
        const original = input?.files[0];
        if (!original) return;
        const status = document.getElementById("theme-upload-status-" + upload.elements.namedItem("theme_slot").value);
        const flag = upload.elements.namedItem("browser_optimized");
        flag.value = "";
        const buttons = Array.from(document.querySelectorAll(".theme-slot-upload button[type=submit]"));
        uploading = true;
        buttons.forEach(button => { button.disabled = true; });
        status.hidden = false;
        status.textContent = "Bild wird geprüft und bei Bedarf verkleinert …";
        try {
          const prepared = await prepareImage(original, { maxOriginalEdge: 1600, canReplaceFile: typeof DataTransfer === "function" });
          if (prepared !== original) {
            const transfer = new DataTransfer();
            transfer.items.add(prepared);
            input.files = transfer.files;
            flag.value = "on";
          }
          status.textContent = prepared !== original
            ? "Bild automatisch verkleinert bzw. komprimiert. Upload läuft …"
            : "Bild wird hochgeladen …";
          HTMLFormElement.prototype.submit.call(upload);
        } catch (error) {
          status.textContent = error.message || "Bild konnte nicht vorbereitet werden. Bitte eine kleinere JPEG/PNG-Datei auswählen.";
          buttons.forEach(button => { button.disabled = false; });
          uploading = false;
        }
      });
    }
  }
}
