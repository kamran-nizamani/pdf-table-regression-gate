"""The public demo is restricted to bundled examples."""
import unittest

from app import app


class PortfolioDemoTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_home_and_assets(self):
        for name in ("/demo/index.html", "/demo/style.css", "/demo/demo.js"):
            response = self.client.get(name)
            self.assertEqual(response.status_code, 200)
            response.close()
        redirect = self.client.get("/")
        self.assertEqual((redirect.status_code, redirect.headers["Location"]), (302, "/demo/index.html"))
        redirect.close()
        page = self.client.get("/", follow_redirects=True)
        self.assertIn(b"PORTFOLIO DEMO", page.data)
        self.assertNotIn(b'type="file"', page.data)
        self.assertIn("frame-ancestors", page.headers["Content-Security-Policy"])
        page.close()

    def test_real_fixture_results(self):
        for case, status in (("swapped", "changed"), ("reformatted", "unchanged"),
                             ("merged", "review_needed")):
            response = self.client.get("/api/demo/" + case)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["status"], status)
            response.close()
        response = self.client.get("/api/demo/swapped")
        self.assertEqual([(x["row"], x["after"]["text"]) for x in response.json["changes"]],
                         [("cost", "1,200"), ("revenue", "(400)")])
        response.close()

    def test_no_upload_or_arbitrary_inputs(self):
        for path, code in (("/api/demo/swapped", 405), ("/api/compare", 404)):
            with self.client.post(path, json={"pdf": "not a fixture"}) as response:
                self.assertEqual(response.status_code, code)
        for path in ("/api/demo/not-a-case", "/examples/synthetic-table.pdf"):
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 404)
