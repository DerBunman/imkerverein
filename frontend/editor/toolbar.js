export const commands = {
  paragraph: chain => chain.setParagraph(),
  h2: chain => chain.toggleHeading({ level: 2 }),
  h3: chain => chain.toggleHeading({ level: 3 }),
  bold: chain => chain.toggleBold(),
  italic: chain => chain.toggleItalic(),
  underline: chain => chain.toggleUnderline(),
  bulletList: chain => chain.toggleBulletList(),
  orderedList: chain => chain.toggleOrderedList(),
  blockquote: chain => chain.toggleBlockquote(),
  undo: chain => chain.undo(),
  redo: chain => chain.redo(),
  table: chain => chain.insertTable({ rows: 3, cols: 3, withHeaderRow: true }),
  row: chain => chain.addRowAfter(),
  column: chain => chain.addColumnAfter(),
  deleteRow: chain => chain.deleteRow(),
  deleteColumn: chain => chain.deleteColumn(),
  deleteTable: chain => chain.deleteTable(),
  unlink: chain => chain.unsetLink(),
};

export function syncFormattingControls(root, editor) {
  for (const button of root.querySelectorAll('button[data-command][aria-pressed]')) {
    const command = button.dataset.command;
    const heading = /^h([23])$/.exec(command);
    const active = heading ? editor.isActive('heading', { level: Number(heading[1]) }) : editor.isActive(command);
    button.setAttribute('aria-pressed', String(active));
  }
  for (const command of ['undo', 'redo']) {
    root.querySelector(`[data-command="${command}"]`).disabled = !editor.can()[command]();
  }
  const tableMenu = root.querySelector('[data-table-menu]');
  const inTable = editor.isActive('table');
  tableMenu.dataset.inTable = String(inTable);
  const tableActions = {
    row: 'addRowAfter', column: 'addColumnAfter', deleteRow: 'deleteRow',
    deleteColumn: 'deleteColumn', deleteTable: 'deleteTable',
  };
  tableMenu.querySelector('[data-command="table"]').disabled = inTable;
  for (const [command, action] of Object.entries(tableActions)) {
    tableMenu.querySelector(`[data-command="${command}"]`).disabled = !inTable || !editor.can()[action]();
  }
}
