// Shared browser preparation for CMS images. Server limits remain authoritative.
export async function prepareImage(file, {
  maxOriginalEdge = 4096, canReplaceFile = true, targetBytes = 4 * 1024 * 1024,
} = {}) {
  const maxInput = 4 * 1024 * 1024;
  const extensions = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"};
  if (!Object.hasOwn(extensions, file.type)) {
    throw new Error("Bitte ein JPEG-, PNG- oder WebP-Bild auswählen.");
  }
  if (file.size > 20 * 1024 * 1024) {
    throw new Error("Das Originalbild ist größer als 20 MiB. Bitte vor dem Upload verkleinern.");
  }
  if (typeof createImageBitmap !== "function" || !canReplaceFile) {
    if (file.size > maxInput) throw new Error("Dieser Browser unterstützt keine automatische Verkleinerung. Bitte das Bild auf maximal 4 MiB verkleinern.");
    return file;
  }
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  try {
    if (!bitmap.width || !bitmap.height || bitmap.width * bitmap.height > 40_000_000) {
      throw new Error("Das Originalbild hat mehr als 40 Megapixel. Bitte zuerst verkleinern.");
    }
    if (file.size <= Math.min(maxInput, targetBytes) && bitmap.width * bitmap.height <= 4_000_000 &&
        Math.max(bitmap.width, bitmap.height) <= maxOriginalEdge) return file;
    const canvas = document.createElement("canvas");
    let scale = Math.min(1, Math.min(1600, maxOriginalEdge) / Math.max(bitmap.width, bitmap.height));
    try {
      // PNG keeps transparency. Retry at smaller dimensions if encoding is still too large.
      for (let attempt = 0; attempt < 8; attempt++) {
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        const ctx = canvas.getContext("2d");
        if (!ctx) throw new Error("Bild konnte nicht lokal verkleinert werden.");
        ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise(resolve => canvas.toBlob(resolve, file.type, 0.85));
        if (blob && blob.type === file.type && blob.size > 0 && blob.size <= Math.min(maxInput, targetBytes)) {
          return new File([blob], "bild." + extensions[file.type], { type: blob.type });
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
