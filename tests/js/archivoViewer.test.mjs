import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  friendlyArchivoError,
  renderVerFacturaButtonHtml,
} from "../../src/facturia_matching/static/js/comprobanteView/archivoViewer.js";

describe("friendlyArchivoError", () => {
  it("maps ambiguous / 409", () => {
    assert.match(
      friendlyArchivoError(409, "El proceso 262 existe en más de una empresa (1, 5)."),
      /más de una empresa/i
    );
  });

  it("maps missing / 404 and gs:// leaks", () => {
    assert.match(friendlyArchivoError(404, "No hay PDF ni foto…"), /No hay PDF ni foto/);
    assert.match(
      friendlyArchivoError(502, "Error leyendo gs://facturias-sudata/conversion/1/262/x.pdf: boom"),
      /No hay PDF ni foto|No se pudo acceder/
    );
  });

  it("maps 503 connect errors without exposing GCS", () => {
    const msg = friendlyArchivoError(503, "No se pudo conectar a GCS (facturias-sudata): denied");
    assert.doesNotMatch(msg, /gs:\/\//i);
    assert.doesNotMatch(msg, /GCS/i);
    assert.match(msg, /Reintentá|acceder/i);
  });
});

describe("renderVerFacturaButtonHtml", () => {
  it("empty without __fac_archivo", () => {
    assert.equal(renderVerFacturaButtonHtml([{}], 0), "");
  });

  it("includes SVG icon and pushRight by default", () => {
    const html = renderVerFacturaButtonHtml(
      [{ __fac_archivo: "conversion/1/262/a.pdf" }],
      0
    );
    assert.match(html, /facturaArchivoBtn--withIcon/);
    assert.match(html, /facturaArchivoBtn--pushRight/);
    assert.match(html, /<svg class="facturaArchivoBtnIcon"/);
    assert.match(html, /Ver factura/);
    assert.match(html, /data-ver-factura="0"/);
    assert.doesNotMatch(html, /▣/);
  });
});
