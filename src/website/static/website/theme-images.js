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
async function prepareThemeImage(file) {
  const maxInput = 4 * 1024 * 1024;
  if (!["image/jpeg", "image/png"].includes(file.type)) {
    throw new Error("Bitte ein JPEG- oder PNG-Bild auswählen.");
  }
  if (file.size > 20 * 1024 * 1024) {
    throw new Error("Das Originalbild ist größer als 20 MiB. Bitte vor dem Upload verkleinern.");
  }
  if (typeof createImageBitmap !== "function" || typeof DataTransfer !== "function") {
    if (file.size > maxInput) throw new Error("Dieser Browser unterstützt keine automatische Verkleinerung. Bitte das Bild auf maximal 4 MiB verkleinern.");
    return file;
  }
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  try {
    if (!bitmap.width || !bitmap.height || bitmap.width * bitmap.height > 40_000_000) {
      throw new Error("Das Originalbild hat mehr als 40 Megapixel. Bitte zuerst verkleinern.");
    }
    if (file.size <= maxInput && Math.max(bitmap.width, bitmap.height) <= 1600) return file;
    const canvas = document.createElement("canvas");
    let scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    try {
      // PNG keeps transparency. Retry at smaller dimensions if encoding is still too large.
      for (let attempt = 0; attempt < 8; attempt++) {
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        const ctx = canvas.getContext("2d");
        if (!ctx) throw new Error("Bild konnte nicht lokal verkleinert werden.");
        ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise(resolve => canvas.toBlob(resolve, file.type, 0.85));
        if (blob && blob.type === file.type && blob.size > 0 && blob.size <= maxInput) {
          return new File([blob], file.type === "image/png" ? "bild.png" : "bild.jpg", { type: blob.type });
        }
        scale *= 0.75;
      }
      throw new Error("Das Bild konnte nicht ausreichend verkleinert werden. Bitte eine kleinere Datei auswählen.");
    } finally {
      canvas.width = canvas.height = 1;
    }
  } finally {
    bitmap.close();
  }
}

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
        const buttons = Array.from(document.querySelectorAll(".theme-slot-upload button[type=submit]"));
        uploading = true;
        buttons.forEach(button => { button.disabled = true; });
        status.hidden = false;
        status.textContent = "Bild wird geprüft und bei Bedarf verkleinert …";
        try {
          const prepared = await prepareThemeImage(original);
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
