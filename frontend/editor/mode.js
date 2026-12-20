export function editorMode(root) {
  const email = root?.dataset?.editorMode === 'email';
  return {
    email,
    includeMediaImages: !email,
    ariaLabel: email ? 'Formatierter E-Mail-Inhalt' : 'Formatierter Seiteninhalt',
  };
}
