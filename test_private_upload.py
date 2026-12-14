"""Tests for real upload handling with the comparison engine and isolated process."""
import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import app
from private_upload import MAX_REQUEST_BYTES

ROOT = Path(__file__).resolve().parent
TOKEN = "test-only-token-never-configure-in-production"
AUTH = "Basic " + base64.b64encode(("pdfgate:" + TOKEN).encode()).decode()
HEADERS = {"Authorization": AUTH, "X-PDFGate-Request": "compare-v1"}


def example(name="synthetic-table.pdf", page=1):
    return {"pdf": base64.b64encode((ROOT / "examples" / name).read_bytes()).decode(),
            "page": page, "table": None}


class PrivateUploadTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.with_token = patch.dict("os.environ", {"PDF_GATE_ACCESS_TOKEN": TOKEN})

    def test_disabled_by_default_and_no_auth(self):
        with patch.dict("os.environ", {"PDF_GATE_ACCESS_TOKEN": ""}):
            self.assertEqual(self.client.get("/private/").status_code, 503)
            self.assertEqual(self.client.post("/private/compare", json={}).status_code, 503)
        with self.with_token:
            disabled = self.client.get("/private/")
            self.assertEqual(disabled.status_code, 401)
            self.assertIn("Basic", disabled.headers["WWW-Authenticate"])
            self.assertEqual(self.client.get("/private/app.js").status_code, 401)
            self.assertEqual(self.client.get("/private/", headers={"Authorization":"Basic cGRmZ2F0ZTp3cm9uZw=="}).status_code, 401)

    def test_ui_is_private_and_compares_uploaded_pair(self):
        with self.with_token:
            screen = self.client.get("/private/", headers=HEADERS)
            self.assertIn(b'input name="before_pdf"', screen.data)
            self.assertIn("no-store", screen.headers["Cache-Control"])
            screen.close()
            with tempfile.TemporaryDirectory() as root, patch("tempfile.tempdir", root):
                response = self.client.post("/private/compare", headers=HEADERS, json={
                    "before": example(), "after": example("changed-table-swapped.pdf")})
                self.assertEqual(list(Path(root).iterdir()), [])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["status"], "changed")
            self.assertEqual([(x["row"], x["after"]["text"], x["after"]["page"])
                              for x in response.json["changes"]],
                             [("cost", "1,200", 1), ("revenue", "(400)", 1)])
            self.assertNotIn(TOKEN.encode(), response.data)

    def test_no_fabricated_results_and_rejects_bad_inputs(self):
        with self.with_token:
            before = example()
            for name, page, state in (("same-table-reformatted.pdf", 1, "unchanged"),
                                      ("unsupported-merged.pdf", 1, "review_needed"),
                                      ("synthetic-table.pdf", 2, "review_needed")):
                result = self.client.post("/private/compare", headers=HEADERS,
                                          json={"before": before, "after": example(name, page)})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json["status"], state)
                self.assertEqual(result.json["changes"], [])
            for invalid in ({"pdf": "aGVsbG8="}, {"page": True}, {"table": 1000}):
                result = self.client.post("/private/compare", headers=HEADERS,
                                          json={"before": before, "after": before | invalid})
                self.assertEqual(result.status_code, 400)

    def test_limits_and_no_cross_origin_form(self):
        with self.with_token:
            actual = {"before": example(), "after": example()}
            no_marker = self.client.post("/private/compare", headers={"Authorization": AUTH}, json=actual)
            self.assertEqual(no_marker.status_code, 403)
            large = self.client.post("/private/compare", headers=HEADERS,
                                     content_type="application/json", data=" " * (MAX_REQUEST_BYTES + 1))
            self.assertEqual(large.status_code, 413)
            cors = self.client.options("/private/compare",
                                       headers={"Origin": "https://example.com", "Access-Control-Request-Method": "POST"})
            self.assertNotIn("Access-Control-Allow-Origin", cors.headers)
