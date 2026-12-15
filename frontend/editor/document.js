export function checkEditorLimits(doc) {
  let nodes = 0;
  let links = 0;
  function walk(node, depth) {
    if (++nodes > 1200 || depth > 10) throw new Error('Der Inhalt ist zu groß oder zu tief verschachtelt.');
    if (node.type === 'clubLink' && ++links > 32) throw new Error('Maximal 32 interne Links pro Artikel.');
    if (node.type === 'table') {
      const rows = node.content || [];
      if (rows.length > 30 || rows.some(row => (row.content || []).length > 12)) {
        throw new Error('Tabellen dürfen höchstens 30 Zeilen und 12 Spalten haben.');
      }
      if (new Set(rows.map(row => (row.content || []).length)).size > 1) throw new Error('Tabellen müssen rechteckig sein.');
    }
    if (['tableCell', 'tableHeader'].includes(node.type)) {
      if ((node.attrs?.rowspan ?? 1) !== 1 || (node.attrs?.colspan ?? 1) !== 1 ||
          node.attrs?.colwidth != null || node.attrs?.align != null) {
        throw new Error('Verbundene, individuell breite oder ausgerichtete Tabellenzellen werden nicht unterstützt.');
      }
    }
    for (const child of node.content || []) walk(child, depth + 1);
  }
  walk(doc, 0);
}

export function plainDocument(text) {
  return { type: 'doc', content: text.split(/\r?\n/).map(line => ({
    type: 'paragraph', ...(line ? { content: [{ type: 'text', text: line }] } : {}),
  })) };
}
