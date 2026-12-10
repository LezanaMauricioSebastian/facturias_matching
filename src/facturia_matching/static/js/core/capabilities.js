import { isPepeGastosMode } from "../pepe/gastosUi.js";
import { isEmbedMode, isExcelUserMode, matchedExcelAlias } from "../utils/url.js";

/** Modo de UI derivado una vez de la URL y del state. No agrega query params. */
export function deriveCapabilities(state, urlParams = null) {
  const excel = !!(state?.excelUser || isExcelUserMode(urlParams));
  const alias = String(state?.excelAlias || matchedExcelAlias(urlParams) || "")
    .trim()
    .toLowerCase();
  const pepe = isPepeGastosMode(state) || (excel && alias === "pepe");
  const embed = isEmbedMode();
  const viewMode = state?.viewMode === "carrusel" ? "carrusel" : "lista";
  return { excel, pepe, embed, viewMode };
}
