"""API tests for the single-run server: one upload, one automatic run, one Excel download."""

import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import server
from server import app


class TestServerEndpoints(unittest.TestCase):

    def setUp(self):
        self.client = TestClient(app)

    def test_serve_index_html_has_single_convert_and_download(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Electoral Roll PDF to Excel", response.text)
        self.assertIn("Convert to Excel", response.text)
        self.assertIn("Download Excel", response.text)
        # old multi-download options are gone
        for gone in ("downloadReportBtn", "downloadBundleBtn", "downloadVerifiedBtn", "Reverse Cross-Verify"):
            self.assertNotIn(gone, response.text)

    def test_invalid_upload_format(self):
        response = self.client.post("/api/convert", files={"file": ("test.txt", b"dummy content", "text/plain")})
        self.assertEqual(response.status_code, 400)

    def test_removed_endpoints_are_gone(self):
        self.assertEqual(self.client.post("/api/convert-batch").status_code, 404)
        self.assertEqual(self.client.post("/api/reverse-verify/x").status_code, 404)
        self.assertEqual(self.client.get("/api/download/x/report").status_code, 404)
        self.assertEqual(self.client.get("/api/download/x/bundle").status_code, 404)

    def test_missing_job_404(self):
        self.assertEqual(self.client.get("/api/status/missing_job").status_code, 404)
        self.assertEqual(self.client.get("/api/download/missing_job").status_code, 404)
        self.assertEqual(self.client.get("/api/card-image/missing_job/3/1").status_code, 404)

    def test_one_run_one_download_named_after_pdf(self):
        """Upload -> run (engine mocked) -> exactly one download named <pdf_name>_voters.xlsx."""
        def fake_run(pdf_path, out_dir, progress=None, **kw):
            out = Path(out_dir)
            out.mkdir(parents=True, exist_ok=True)
            xlsx = out / (Path(pdf_path).stem + "_voters.xlsx")
            xlsx.write_bytes(b"PK\x03\x04fake")
            progress("DONE", 100, "done")
            return {
                "verdict": "NOT VERIFIED", "rows": 1, "active": 1, "deleted": 0, "active_male": 1, "active_female": 0,
                "active_third": 0, "father_cards": 1, "blank_father_on_father_cards": 0, "yellow_cells": 0,
                "unreadable_rows": 0, "missing_serials": [], "repeated_serials": [], "duplicate_epics_active": [],
                "timings_s": {"total": 0.1}, "cover": None, "checks": [], "output_file": str(xlsx), "cards": [],
            }

        with mock.patch.object(server, "run_single_pdf", side_effect=fake_run), \
                mock.patch.object(server.threading, "Thread") as thread_cls:
            thread_cls.side_effect = lambda target, args, daemon: mock.Mock(start=lambda: target(*args))
            r = self.client.post("/api/convert", files={"file": ("Booth 9 TEST.pdf", b"%PDF-1.4", "application/pdf")})
            self.assertEqual(r.status_code, 200)
            job_id = r.json()["job_id"]
        st = self.client.get(f"/api/status/{job_id}").json()
        self.assertEqual(st["status"], "completed")
        self.assertEqual(st["result"]["output_name"], "Booth 9 TEST_voters.xlsx")
        d = self.client.get(f"/api/download/{job_id}")
        self.assertEqual(d.status_code, 200)
        from urllib.parse import unquote

        self.assertIn("Booth 9 TEST_voters.xlsx", unquote(d.headers.get("content-disposition", "")))


if __name__ == "__main__":
    unittest.main()
