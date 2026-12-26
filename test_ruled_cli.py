"""Exercise both command-line entry points with generated digital PDFs."""
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from generate_ruled_examples import draw_table, generate
from reportlab.pdfgen import canvas

ROOT = Path(__file__).parent.resolve()
ORIGINAL = ROOT / "examples" / "synthetic-table.pdf"


class RuledCliTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        generate(self.temp)

    def run_cli(self, script, *arguments):
        return subprocess.run([sys.executable, str(ROOT / script), *map(str, arguments)],
                              check=False, capture_output=True, text=True, timeout=20)

    def extract(self, pdf, *args):
        return self.run_cli("extract_table.py", pdf, "--page", 1, *args)

    def compare_pdfs(self, after, before=ORIGINAL):
        before = self.extract(before)
        after = self.extract(self.temp / after)
        for name, result in (("before", before), ("after", after)):
            self.assertEqual(result.returncode, 0, result.stderr)
            (self.temp / f"{name}.json").write_text(result.stdout, encoding="utf-8")
        return self.run_cli("table_gate.py", self.temp / "before.json", self.temp / "after.json")

    def test_auto_detection_recovers_values_and_boxes(self):
        r = self.extract(ORIGINAL)
        self.assertEqual(r.returncode, 0, r.stderr)
        output = json.loads(r.stdout)
        self.assertEqual(output["extractor"], "pdfplumber-ruled")
        cells = output["data"]["table_cells"]
        self.assertEqual([c["text"] for c in cells],
                         ["Metric", "FY2025 (USD)", "Revenue", "1,200", "Cost", "(400)"])
        self.assertEqual(cells[3]["bbox"]["coord_origin"], "TOPLEFT")
        self.assertGreater(cells[3]["bbox"]["b"], cells[3]["bbox"]["t"])
        self.assertEqual(output["prov"][0]["page_no"], 1)

    def test_pdf_to_pdf_reorder_and_number_format(self):
        r = self.compare_pdfs("same-table-reformatted.pdf")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"], "unchanged")

    def test_pdf_to_pdf_changed_unit_context_requires_review(self):
        inputs = []
        for unit in ("thousands", "millions"):
            path = self.temp / f"{unit}.pdf"
            c = canvas.Canvas(str(path), pagesize=(420, 460), invariant=1)
            draw_table(c, ((f"Metric ({unit})", "FY2025 (USD)"),
                           ("Revenue", "1,200"), ("Cost", "(400)")))
            c.showPage()
            c.save()
            inputs.append(path)
        r = self.compare_pdfs(inputs[1].name, before=inputs[0])
        self.assertEqual(r.returncode, 2, r.stdout)
        result = json.loads(r.stdout)
        self.assertEqual(result["status"], "review_needed")
        self.assertIn("row-label heading changed", result["reason"].lower())

    def test_pdf_label_footnote_does_not_alias_plain_digit(self):
        inputs = []
        for i, heading in enumerate(("Metric¹", "Metric1")):
            path = self.temp / f"label-{i}.pdf"
            c = canvas.Canvas(str(path), pagesize=(420, 460), invariant=1)
            draw_table(c, ((heading, "FY2025 (USD)"),
                           ("Revenue", "1,200"), ("Cost", "(400)")))
            c.showPage()
            c.save()
            inputs.append(path)
        result = self.compare_pdfs(inputs[1].name, before=inputs[0])
        for filename, expected in (("before.json", "Metric¹"), ("after.json", "Metric1")):
            extracted = json.loads((self.temp / filename).read_text(encoding="utf-8"))
            self.assertEqual(extracted["data"]["table_cells"][0]["text"], expected)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("row-label heading changed", json.loads(result.stdout)["reason"].lower())

    def test_footnote_glyph_is_not_a_numeric_digit(self):
        from extract_table import extract_ruled
        pdf = self.temp / "amount-footnote.pdf"
        c = canvas.Canvas(str(pdf), pagesize=(420, 460), invariant=1)
        draw_table(c, (("Metric", "FY2025 (USD)"), ("Revenue", "1200¹"), ("Cost", "(400)")))
        c.showPage()
        c.save()
        raw = extract_ruled(pdf, 1, None)
        self.assertEqual(raw["data"]["table_cells"][3]["text"], "1200¹")
        result = self.extract(pdf)
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("Unsupported amount", result.stderr)

    def test_shared_extraction_omission_cannot_hide_changed_pdf_value(self):
        # Generate an actual changed PDF; deliberately remove one raw cell
        # from both extracted JSONs to model upstream extraction loss.
        edited = self.temp / "shared-gap-edited.pdf"
        c = canvas.Canvas(str(edited), pagesize=(420, 460), invariant=1)
        draw_table(c, (("Metric", "FY2025 (USD)"), ("Revenue", "1,300"), ("Cost", "(400)")))
        c.showPage()
        c.save()
        full = self.compare_pdfs(edited.name)
        self.assertEqual(full.returncode, 1, full.stdout)
        self.assertEqual(json.loads(full.stdout)["changes"][0]["after"]["text"], "1,300")
        for name in ("before", "after"):
            path = self.temp / f"{name}.json"
            raw = json.loads(path.read_text(encoding="utf-8"))
            cells = raw["data"]["table_cells"]
            self.assertEqual(len(cells), 6)
            raw["data"]["table_cells"] = [
                v for v in cells if (v["start_row_offset_idx"], v["start_col_offset_idx"]) != (1, 1)
            ]
            self.assertEqual(len(raw["data"]["table_cells"]), 5)
            path.write_text(json.dumps(raw), encoding="utf-8")
        omitted = self.run_cli("table_gate.py", self.temp / "before.json", self.temp / "after.json")
        self.assertEqual(omitted.returncode, 2, omitted.stdout + omitted.stderr)
        self.assertIn("unobserved in both", json.loads(omitted.stdout)["reason"])

    def test_pdf_to_pdf_swap(self):
        r = self.compare_pdfs("changed-table-swapped.pdf")
        self.assertEqual(r.returncode, 1, r.stderr)
        changes = json.loads(r.stdout)["changes"]
        self.assertEqual([(c["row"], c["before"]["text"], c["after"]["text"]) for c in changes],
                         [("cost", "(400)", "1,200"), ("revenue", "1,200", "(400)")])
        self.assertEqual(changes[0]["after"]["page"], 1)

    def test_no_table_does_not_fake_success(self):
        r = self.extract(self.temp / "unsupported-unruled.pdf")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("No ruled table", r.stderr)

    def test_merged_grid_is_ambiguous(self):
        r = self.extract(self.temp / "unsupported-merged.pdf")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("Merged", r.stderr)

    def test_multiple_tables_require_explicit_selection(self):
        pdf = self.temp / "multiple-tables.pdf"
        r = self.extract(pdf)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("--table", r.stderr)
        r = self.extract(pdf, "--table", 1)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["data"]["table_cells"][3]["text"], "(400)")

    def test_invalid_page_is_a_review_result(self):
        r = self.run_cli("extract_table.py", ORIGINAL, "--page", 2)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("does not exist", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
