"""Tests de resolución de archivo original FacturIA."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from facturia_matching.facturia.archivo import (
    _basename_match_key,
    _basename_space_underscore_variants,
    _collapse_nested_slashes_to_spaced_file,
    _find_blob_by_prefix_listing,
    archivo_paths_by_comprobante,
    attach_facturia_archivo,
    build_facturia_file_url,
    fetch_archivo_bytes_from_gcs,
    guess_content_type,
    normalize_archivo_path,
    pick_archivo_raw,
    resolve_media_content_type,
    sniff_content_type,
    to_gcs_blob_candidates,
)


class TestPickAndNormalize(unittest.TestCase):
    def test_pick_archivo_original(self):
        j = {"archivo_original": "conversion/5/79/a.pdf", "factura": {"file_name": "other.pdf"}}
        self.assertEqual(pick_archivo_raw(j), "conversion/5/79/a.pdf")

    def test_pick_file_name_fallback(self):
        j = {"factura": {"file_name": "Escaneado.pdf"}}
        self.assertEqual(pick_archivo_raw(j), "Escaneado.pdf")

    def test_normalize_full_path(self):
        self.assertEqual(
            normalize_archivo_path("conversion/5/79/a.pdf"),
            "conversion/5/79/a.pdf",
        )

    def test_normalize_rewrites_foreign_company(self):
        """user1 (cid=1) con path de otra empresa → carpeta del proceso cargado."""
        self.assertEqual(
            normalize_archivo_path(
                "conversion/5/262/foto.jpg", company_id=1, process_number=262
            ),
            "conversion/1/262/foto.jpg",
        )

    def test_normalize_basename(self):
        self.assertEqual(
            normalize_archivo_path(
                "Escaneado.pdf", company_id=5, process_number=79
            ),
            "conversion/5/79/Escaneado.pdf",
        )

    def test_normalize_rejects_traversal(self):
        self.assertEqual(
            normalize_archivo_path("../etc/passwd", company_id=1, process_number=1),
            "",
        )


class TestSniffContentType(unittest.TestCase):
    def test_jpeg_png_pdf(self):
        self.assertEqual(sniff_content_type(b"\xff\xd8\xff\xe0rest"), "image/jpeg")
        self.assertEqual(
            sniff_content_type(b"\x89PNG\r\n\x1a\nrest"), "image/png"
        )
        self.assertEqual(sniff_content_type(b"%PDF-1.4 rest"), "application/pdf")

    def test_resolve_prefers_magic_over_octet_stream(self):
        self.assertEqual(
            resolve_media_content_type(
                b"\xff\xd8\xff\xe0xxxx",
                "conversion/1/262/x.pdf",
                "application/octet-stream",
            ),
            "image/jpeg",
        )


class TestPathsByComprobante(unittest.TestCase):
    def test_map(self):
        data = {
            "facturas": [
                {
                    "json": {
                        "archivo_original": "conversion/5/79/a.pdf",
                        "factura": {},
                    }
                },
                {
                    "json": {
                        "factura": {"file_name": "solo.pdf"},
                    }
                },
            ]
        }
        paths = archivo_paths_by_comprobante(
            data, company_id=5, process_number=79
        )
        self.assertEqual(paths[0], "conversion/5/79/a.pdf")
        self.assertEqual(paths[1], "conversion/5/79/solo.pdf")


class TestBuildUrl(unittest.TestCase):
    @patch(
        "facturia_matching.facturia.archivo.resolve_file_url_template",
        return_value="",
    )
    def test_no_template(self, _t):
        self.assertIsNone(build_facturia_file_url(path="conversion/5/79/a.pdf"))

    @patch(
        "facturia_matching.facturia.archivo.resolve_facturia_base_url",
        return_value="https://facturia-staging.sudata.co",
    )
    @patch(
        "facturia_matching.facturia.archivo.resolve_file_url_template",
        return_value="{base}/files/{path_encoded}?p={process_number}&i={comprobante_idx}",
    )
    def test_template(self, _t, _b):
        url = build_facturia_file_url(
            path="conversion/5/79/a.pdf",
            process_number=79,
            company_id=5,
            comprobante_idx=0,
        )
        self.assertEqual(
            url,
            "https://facturia-staging.sudata.co/files/conversion/5/79/a.pdf?p=79&i=0",
        )


class TestGuessContentType(unittest.TestCase):
    def test_pdf(self):
        self.assertEqual(guess_content_type("a.pdf"), "application/pdf")

    def test_jpeg(self):
        self.assertEqual(guess_content_type("a.jpeg"), "image/jpeg")


class TestGcsCandidates(unittest.TestCase):
    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=True,
    )
    def test_staging_prefers_conversion_staging(self, _stg):
        cands = to_gcs_blob_candidates("conversion/5/79/a.pdf")
        self.assertEqual(
            cands,
            ["conversion-staging/5/79/a.pdf", "conversion/5/79/a.pdf"],
        )

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    def test_prod_prefers_conversion(self, _stg):
        cands = to_gcs_blob_candidates("conversion/5/79/a.pdf")
        self.assertEqual(
            cands,
            ["conversion/5/79/a.pdf", "conversion-staging/5/79/a.pdf"],
        )

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    def test_underscore_basename_also_tries_space(self, _stg):
        """Regresión Central Ticket 88: json tiene _ y GCS tiene espacio."""
        cands = to_gcs_blob_candidates("conversion/5/88/PATRICIO_ALEANDRI.pdf")
        self.assertEqual(
            cands,
            [
                "conversion/5/88/PATRICIO_ALEANDRI.pdf",
                "conversion/5/88/PATRICIO ALEANDRI.pdf",
                "conversion-staging/5/88/PATRICIO_ALEANDRI.pdf",
                "conversion-staging/5/88/PATRICIO ALEANDRI.pdf",
            ],
        )

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    def test_space_basename_also_tries_underscore(self, _stg):
        cands = to_gcs_blob_candidates("conversion/5/88/PATRICIO ALEANDRI.pdf")
        self.assertEqual(
            cands,
            [
                "conversion/5/88/PATRICIO ALEANDRI.pdf",
                "conversion/5/88/PATRICIO_ALEANDRI.pdf",
                "conversion-staging/5/88/PATRICIO ALEANDRI.pdf",
                "conversion-staging/5/88/PATRICIO_ALEANDRI.pdf",
            ],
        )

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    def test_soft_underscore_keeps_date_underscore(self, _stg):
        """Regresión Central Ticket 121: json todo-_ vs blob con espacios + fecha _."""
        variants = _basename_space_underscore_variants("la_alemana_7_10.pdf")
        self.assertEqual(
            variants,
            [
                "la_alemana_7_10.pdf",
                "la alemana 7_10.pdf",
                "la alemana 7 10.pdf",
            ],
        )
        cands = to_gcs_blob_candidates("conversion/5/121/la_alemana_7_10.pdf")
        self.assertIn("conversion/5/121/la alemana 7_10.pdf", cands)
        self.assertEqual(
            cands[:3],
            [
                "conversion/5/121/la_alemana_7_10.pdf",
                "conversion/5/121/la alemana 7_10.pdf",
                "conversion/5/121/la alemana 7 10.pdf",
            ],
        )

    def test_basename_match_key_collapses_space_underscore(self):
        self.assertEqual(
            _basename_match_key("la_alemana_7_10.pdf"),
            _basename_match_key("la alemana 7_10.pdf"),
        )
        self.assertEqual(
            _basename_match_key("Gran crianza 13_10.pdf"),
            _basename_match_key("Gran_crianza_13_10.PDF"),
        )

    def test_basename_match_key_strips_copy_suffix(self):
        """user1 269: json uuid.pdf vs blob ``uuid (1).pdf``."""
        self.assertEqual(
            _basename_match_key("e4fceab4-cb98-4fb6-bf1c-61e8d45dab01.pdf"),
            _basename_match_key("e4fceab4-cb98-4fb6-bf1c-61e8d45dab01 (1).pdf"),
        )


class TestAttach(unittest.TestCase):
    @patch("facturia_matching.persistence.back_check.get_process")
    def test_attach_fills_first_row(self, mock_get):
        mock_get.return_value = {
            "company_id": 5,
            "process_number": 79,
            "json_data": (
                '{"facturas":[{"json":{"archivo_original":"conversion/5/79/a.pdf",'
                '"factura":{"items":[{}]}}}]}'
            ),
        }
        rows = [
            {"__comprobante_idx": 0, "invoice_line_ids/name": "a"},
            {"__comprobante_idx": 0, "invoice_line_ids/name": "b"},
        ]
        out = attach_facturia_archivo(rows, "79")
        self.assertEqual(out[0]["__fac_archivo"], "conversion/5/79/a.pdf")
        self.assertNotIn("__fac_archivo", out[1])


class _FakeBlob:
    def __init__(self, name, data=b"pdf", exists=True, content_type="application/pdf"):
        self.name = name
        self._data = data
        self._exists = exists
        self.content_type = content_type

    def exists(self):
        return self._exists

    def download_as_bytes(self):
        if not self._exists:
            raise FileNotFoundError(self.name)
        return self._data


class _FakeBucket:
    def __init__(self, blobs_by_name):
        self._blobs = blobs_by_name

    def blob(self, name):
        if name in self._blobs:
            return self._blobs[name]
        return _FakeBlob(name, exists=False)


class _FakeClient:
    def __init__(self, blobs_by_name):
        self._blobs = blobs_by_name
        self._bucket = _FakeBucket(blobs_by_name)

    def bucket(self, _name):
        return self._bucket

    def list_blobs(self, _bucket_name, prefix="", delimiter="/"):
        for name, blob in self._blobs.items():
            if name.startswith(prefix):
                yield blob


class TestFetchGcsFallback(unittest.TestCase):
    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    @patch("facturia_matching.facturia.archivo._gcs_client")
    def test_fetch_uses_soft_variant_before_listing(self, mock_client, _stg):
        real = "conversion/5/121/la alemana 7_10.pdf"
        client = _FakeClient({real: _FakeBlob(real, data=b"%PDF")})
        mock_client.return_value = client
        data, ctype, blob_name = fetch_archivo_bytes_from_gcs(
            "conversion/5/121/la_alemana_7_10.pdf"
        )
        self.assertEqual(data, b"%PDF")
        self.assertEqual(ctype, "application/pdf")
        self.assertEqual(blob_name, real)

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    @patch("facturia_matching.facturia.archivo._gcs_client")
    def test_fetch_lists_prefix_when_variants_miss(self, mock_client, _stg):
        # Nombre con casing distinto: no está en variantes exactas, sí en listing.
        real = "conversion/5/121/LA ALEMANA 7_10.pdf"
        client = _FakeClient({real: _FakeBlob(real, data=b"%PDF-case")})
        mock_client.return_value = client
        data, _ctype, blob_name = fetch_archivo_bytes_from_gcs(
            "conversion/5/121/la_alemana_7_10.pdf"
        )
        self.assertEqual(data, b"%PDF-case")
        self.assertEqual(blob_name, real)

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    def test_find_blob_by_prefix_listing(self, _stg):
        real = "conversion/5/121/la alemana 7_10.pdf"
        client = _FakeClient({real: _FakeBlob(real)})
        found = _find_blob_by_prefix_listing(
            client,
            "facturias-sudata",
            "conversion/5/121/la_alemana_7_10.pdf",
        )
        self.assertEqual(found, real)

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    @patch("facturia_matching.facturia.archivo._gcs_client")
    def test_fetch_matches_copy_suffix_pdf(self, mock_client, _stg):
        real = "conversion/1/269/e4fceab4-cb98-4fb6-bf1c-61e8d45dab01 (1).pdf"
        client = _FakeClient({real: _FakeBlob(real, data=b"%PDF-dup")})
        mock_client.return_value = client
        data, _ctype, blob_name = fetch_archivo_bytes_from_gcs(
            "conversion/1/269/e4fceab4-cb98-4fb6-bf1c-61e8d45dab01.pdf"
        )
        self.assertEqual(data, b"%PDF-dup")
        self.assertEqual(blob_name, real)

    def test_collapse_nested_slashes_to_spaced_file(self):
        self.assertEqual(
            _collapse_nested_slashes_to_spaced_file(
                "conversion/1/262/Bai/10_10.pdf"
            ),
            "conversion/1/262/Bai 10_10.pdf",
        )
        self.assertIsNone(
            _collapse_nested_slashes_to_spaced_file(
                "conversion/1/262/Bai 10_10.pdf"
            )
        )
        self.assertIsNone(
            _collapse_nested_slashes_to_spaced_file("Femsa_07_10.pdf")
        )

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    @patch("facturia_matching.facturia.archivo._gcs_client")
    def test_fetch_collapses_nested_slash_before_any_pdf(self, mock_client, _stg):
        """user1 262: json Bai/10_10.pdf → GCS Bai 10_10.pdf (no agarra Femsa)."""
        bai = "conversion/1/262/Bai 10_10.pdf"
        femsa = "conversion/1/262/Femsa 07_10.pdf"
        client = _FakeClient(
            {
                bai: _FakeBlob(bai, data=b"%PDF-bai"),
                femsa: _FakeBlob(femsa, data=b"%PDF-femsa"),
            }
        )
        mock_client.return_value = client
        data, _ctype, blob_name = fetch_archivo_bytes_from_gcs(
            "conversion/1/262/Bai/10_10.pdf"
        )
        self.assertEqual(data, b"%PDF-bai")
        self.assertEqual(blob_name, bai)

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    @patch("facturia_matching.facturia.archivo._gcs_client")
    def test_fetch_skips_csv_and_picks_pdf_in_folder(self, mock_client, _stg):
        pdf = "conversion/1/262/Bai 10_10.pdf"
        client = _FakeClient({pdf: _FakeBlob(pdf, data=b"%PDF-bai")})
        mock_client.return_value = client
        data, _ctype, blob_name = fetch_archivo_bytes_from_gcs(
            "conversion/1/262/ARCA-1009-00017319.csv"
        )
        self.assertEqual(data, b"%PDF-bai")
        self.assertEqual(blob_name, pdf)

    @patch(
        "facturia_matching.facturia.archivo.is_staging_process_schema",
        return_value=False,
    )
    @patch("facturia_matching.facturia.archivo._gcs_client")
    def test_fetch_empty_folder_friendly_message(self, mock_client, _stg):
        client = _FakeClient({})
        mock_client.return_value = client
        with self.assertRaises(FileNotFoundError) as ctx:
            fetch_archivo_bytes_from_gcs(
                "conversion/1/263/ARCA-1009-00017319.csv"
            )
        msg = str(ctx.exception)
        self.assertIn("No hay PDF ni foto", msg)
        self.assertNotIn("probados:", msg)


class TestFriendlyArchivoDetail(unittest.TestCase):
    def test_missing_and_gcs_leak_mapped(self):
        from facturia_matching.api.route_proceso import (
            _ARCHIVO_MISSING_MSG,
            _ARCHIVO_UNAVAILABLE_MSG,
            _friendly_archivo_detail,
        )

        self.assertEqual(
            _friendly_archivo_detail(FileNotFoundError("No hay PDF ni foto…"), missing=True),
            _ARCHIVO_MISSING_MSG,
        )
        self.assertEqual(
            _friendly_archivo_detail(
                RuntimeError("Error leyendo gs://facturias-sudata/conversion/1/262/x.pdf: boom")
            ),
            _ARCHIVO_UNAVAILABLE_MSG,
        )
        self.assertNotIn("gs://", _ARCHIVO_UNAVAILABLE_MSG)


if __name__ == "__main__":
    unittest.main()
