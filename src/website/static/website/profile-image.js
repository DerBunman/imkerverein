import { prepareImage } from "./image-processing.js";

const form = document.getElementById("public-profile-form");
if (form) {
  const input = form.elements.namedItem("upload");
  const status = document.getElementById("profile-upload-status");
  const button = form.querySelector("button[type=submit]");
  let preparing = false;
  form.addEventListener("submit", async event => {
    if (preparing) {
      event.preventDefault();
      return;
    }
    const original = input.files[0];
    if (!original) return;
    event.preventDefault();
    preparing = true;
    button.disabled = true;
    status.hidden = false;
    status.textContent = "Bild wird geprüft und bei Bedarf verkleinert …";
    try {
      const prepared = await prepareImage(original, {
        maxOriginalEdge: 1600, targetBytes: 512 * 1024,
        canReplaceFile: typeof DataTransfer === "function",
      });
      if (input.files[0] !== original) throw new Error("Bild wurde gewechselt. Bitte erneut speichern.");
      if (prepared !== original) {
        const transfer = new DataTransfer();
        transfer.items.add(prepared);
        input.files = transfer.files;
      }
      status.textContent = prepared !== original
        ? "Bild automatisch verkleinert. Einstellungen werden gespeichert …"
        : "Einstellungen werden gespeichert …";
      HTMLFormElement.prototype.submit.call(form);
    } catch (error) {
      status.textContent = error.message || "Bild konnte nicht vorbereitet werden.";
      button.disabled = false;
      preparing = false;
    }
  });
}
