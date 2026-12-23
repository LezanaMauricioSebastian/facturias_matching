/**
 * Shell compartido preview: botón Borrar de fila (Odoo + Miguitas).
 * Semántica = borrar una línea del preview, no excluir el comprobante.
 */

export function confirmDeleteRow(label) {
  const text =
    label == null || label === ""
      ? "¿Borrar esta fila?"
      : `¿Borrar la fila ${label}?`;
  return window.confirm(text);
}

/** HTML string para tablas Odoo (`data-del-r`). */
export function rowDeleteButtonHtml(rowIdx) {
  return `<button type="button" class="rowDeleteBtn" data-del-r="${rowIdx}">Borrar</button>`;
}

/** Elemento DOM para Miguitas u otros builders. */
export function createRowDeleteButton(onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "rowDeleteBtn";
  btn.textContent = "Borrar";
  btn.title = "Borrar esta línea del preview. Si es la última, el comprobante sale de la lista.";
  btn.addEventListener("click", onClick);
  return btn;
}
