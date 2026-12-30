"""Integration tests for FastAPI Review UI and Batch endpoints."""

import unittest
from fastapi.testclient import TestClient
from server import app


class TestServerEndpoints(unittest.TestCase):

    def setUp(self):
        self.client = TestClient(app)

    def test_serve_index_html(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Electoral Roll Converter", response.text)
        self.assertIn("Review Screen", response.text)

    def test_invalid_upload_format(self):
        response = self.client.post(
            "/api/convert",
            files={"file": ("test.txt", b"dummy content", "text/plain")},
        )
        self.assertEqual(response.status_code, 400)

    def test_invalid_batch_upload_format(self):
        response = self.client.post(
            "/api/convert-batch",
            files=[("files", ("bad.txt", b"dummy", "text/plain"))],
        )
        self.assertEqual(response.status_code, 400)

    def test_missing_job_and_batch_and_image_404(self):
        self.assertEqual(self.client.get("/api/status/missing_job").status_code, 404)
        self.assertEqual(self.client.get("/api/batch/missing_batch").status_code, 404)
        self.assertEqual(self.client.get("/api/card-image/missing_job/c1").status_code, 404)


if __name__ == "__main__":
    unittest.main()
