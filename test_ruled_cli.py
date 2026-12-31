"""Exercise both command-line entry points with generated digital PDFs."""
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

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

    def test_pdf_column_shift_with_explicit_blank_preserves_number_bag_not_associations(self):
        # Original synthetic flat budget table. The changed PDF deliberately
        # shifts two amounts and one explicitly empty cell across three columns.
        # This exercises our extractor, not MinerU or a real datasheet.
        samples = {
            "range-original.pdf": (("Metric", "Minimum", "Typical", "Maximum"),
                                   ("Budget", "", "12", "48"), ("Reserve", "4", "8", "16")),
            "range-shifted.pdf": (("Metric", "Minimum", "Typical", "Maximum"),
                                  ("Budget", "12", "48", ""), ("Reserve", "4", "8", "16")),
            "range-equivalent.pdf": ((" metric ", "Maximum", "Minimum", "Typical"),
                                     ("Reserve", "16.00", "4.0", "8.00"),
                                     ("Budget", "48.0", " ", "12.00")),
        }
        for name, rows in samples.items():
            c = canvas.Canvas(str(self.temp / name), pagesize=(740, 460), invariant=1)
            draw_table(c, rows)
            c.showPage()
            c.save()

        original = self.temp / "range-original.pdf"
        shifted = self.temp / "range-shifted.pdf"
        run = self.compare_pdfs(shifted.name, before=original)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        # Inspect actual extracted cells; no missing values or fabricated geometry.
        extracted = []
        for name in ("before", "after"):
            raw = json.loads((self.temp / f"{name}.json").read_text(encoding="utf-8"))
            cells = raw["data"]["table_cells"]
            self.assertEqual((raw["data"]["num_rows"], raw["data"]["num_cols"]), (3, 4))
            self.assertEqual(len(cells), 12)
            budget_values = [x["text"] for x in cells
                             if x["start_row_offset_idx"] == 1 and x["start_col_offset_idx"] > 0]
            extracted.append(budget_values)
        self.assertEqual(extracted, [["", "12", "48"], ["12", "48", ""]])
        self.assertEqual(sorted(extracted[0]), sorted(extracted[1]))

        output = json.loads(run.stdout)
        self.assertEqual(output["status"], "changed")
        changes = output["changes"]
        self.assertEqual([(x["row"], x["heading"], x["kind"], x["before"]["text"], x["after"]["text"])
                          for x in changes],
                         [("budget", "maximum", "changed", "48", ""),
                          ("budget", "minimum", "changed", "", "12"),
                          ("budget", "typical", "changed", "12", "48")])
        for change in changes:
            for side in ("before", "after"):
                evidence = change[side]
                self.assertEqual(evidence["page"], 1)
                self.assertEqual(evidence["bbox"]["coord_origin"], "TOPLEFT")
            self.assertEqual(change["before"]["span"], change["after"]["span"])

        equivalent = self.compare_pdfs("range-equivalent.pdf", before=original)
        self.assertEqual(equivalent.returncode, 0, equivalent.stdout + equivalent.stderr)
        self.assertEqual(json.loads(equivalent.stdout), {"status": "unchanged", "changes": []})

        # Comparing the same shifted source twice says only that the extracts
        # agree. It does not establish ground truth against the original.
        repeated = self.compare_pdfs(shifted.name, before=shifted)
        self.assertEqual(repeated.returncode, 0, repeated.stdout + repeated.stderr)
        self.assertEqual(json.loads(repeated.stdout), {"status": "unchanged", "changes": []})

    def test_ruled_table_must_fit_visible_media_and_crop_bounds(self):
        rows = (("Metric", "FY2025 (USD)"), ("Revenue", "1,200"), ("Cost", "(400)"))
        # The ruled grid spans x=40..360 in both PDFs. pdfplumber's normal
        # page extraction can still see clipped vector lines AND text.
        # The approved extractor must not emit the hidden numeric values.
        cases = [
            ("media-clipped", (225, 460), None, False),
            ("crop-right-clipped", (420, 460), (0, 0, 225, 460), False),
            ("crop-left-clipped", (420, 460), (100, 0, 420, 460), False),
            ("crop-bottom-clipped", (420, 460), (0, 140, 420, 460), False),
            ("media-contained", (360, 460), None, True),
            ("crop-contained", (420, 460), (40, 112, 360, 220), True),
        ]
        for name, size, crop, accepted in cases:
            with self.subTest(name=name):
                path = self.temp / f"{name}.pdf"
                c = canvas.Canvas(str(path), pagesize=size, invariant=1)
                if crop is not None:
                    c.setCropBox(crop)
                draw_table(c, rows)
                c.showPage()
                c.save()
                run = self.extract(path)
                if accepted:
                    self.assertEqual(run.returncode, 0, run.stderr)
                    extracted = json.loads(run.stdout)
                    self.assertEqual([item["text"] for item in extracted["data"]["table_cells"]],
                                     [word for row in rows for word in row])
                else:
                    self.assertEqual((run.returncode, run.stdout), (2, ""))
                    self.assertIn("visible page bounds", run.stderr)

    def test_glyphs_crossing_grid_or_cell_boundaries_require_review(self):
        rows = (("Metric", "FY2025 (USD)"), ("Revenue", ""), ("Cost", "400"))
        cases = (
            # Internal line x=200: midpoint is inside the numeric cell.
            ("internal", 197, 160, None),
            # Horizontal row separator y=184: midpoint is in the body row.
            ("horizontal", 209, 180, None),
            # Outer right line x=360: midpoint is OUTSIDE the selected grid.
            ("outer-right", 357, 160, None),
            ("inside", 209, 160, "1"),
            ("touch-start", 200, 160, "1"),
            ("touch-outside", 360, 160, ""),
            ("unrelated", 375, 160, ""),
        )
        for name, x, y, expected in cases:
            with self.subTest(name=name):
                path = self.temp / f"{name}.pdf"
                c = canvas.Canvas(str(path), pagesize=(420, 460), invariant=1)
                draw_table(c, rows)
                c.drawString(x, y, "1")
                c.showPage()
                c.save()
                run = self.extract(path)
                if expected is None:
                    self.assertEqual((run.returncode, run.stdout), (2, ""))
                    self.assertIn("crosses a ruled cell boundary", run.stderr)
                else:
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(json.loads(run.stdout)["data"]["table_cells"][3]["text"],
                                     expected)

    def test_distinct_coincident_glyphs_are_not_a_valid_numeric_amount_or_heading(self):
        # Helvetica tabular digits share exact bounding rectangles at a
        # common origin. The visible overprint is not the adjacent digits
        # emitted by pdfplumber; compare against an independently drawn
        # normal amount/heading in the same grid.
        for label, origin, rows, digits in (
                ("amount", (209, 160),
                 (("Metric", "FY2025 (USD)"), ("Revenue", ""), ("Cost", "400")), "12"),
                ("heading", (209, 196),
                 (("Metric", ""), ("Revenue", "12"), ("Cost", "400")), "39")):
            with self.subTest(label=label):
                plain = self.temp / f"{label}-plain.pdf"
                overprint = self.temp / f"{label}-overprint.pdf"
                for path, overlap in ((plain, False), (overprint, True)):
                    c = canvas.Canvas(str(path), pagesize=(420, 460), invariant=1)
                    draw_table(c, rows)
                    if overlap:
                        for digit in digits:
                            c.drawString(*origin, digit)
                    else:
                        c.drawString(*origin, digits)
                    c.showPage()
                    c.save()
                normal = self.extract(plain)
                self.assertEqual(normal.returncode, 0, normal.stderr)
                cells = json.loads(normal.stdout)["data"]["table_cells"]
                self.assertEqual(cells[3 if label == "amount" else 1]["text"], digits)
                result = self.extract(overprint)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("Coincident distinct glyphs", result.stderr)

        # Coincident text outside the selected grid is irrelevant.
        path = self.temp / "distinct-outside.pdf"
        c = canvas.Canvas(str(path), pagesize=(420, 460), invariant=1)
        draw_table(c, (("Metric", "FY2025"), ("Revenue", "1122"), ("Cost", "400")))
        for digit in "89":
            c.drawString(50, 400, digit)
        c.showPage()
        c.save()
        valid = self.extract(path)
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertEqual(json.loads(valid.stdout)["data"]["table_cells"][3]["text"], "1122")

    def test_distinct_near_overprinted_glyphs_require_review(self):
        # Both glyph centers lie inside the other rectangle, despite their
        # boxes differing. A numeric value/heading must not be synthesized
        # from these near overprints.
        cases = (
            ("amount-offset", (209, 160), (0.5, 0), 12, 3),
            ("amount-size", (209, 160), (0.5, 0), 10, 3),
            ("heading-vertical", (209, 196), (1, 2), 12, 1),
        )
        for name, origin, delta, size, index in cases:
            with self.subTest(name=name):
                rows = (("Metric", "" if index == 1 else "FY2025"),
                        ("Revenue", "" if index == 3 else "12"), ("Cost", "400"))
                plain = self.temp / f"{name}-plain.pdf"
                overprint = self.temp / f"{name}-overprint.pdf"
                for path, overlay in ((plain, False), (overprint, True)):
                    c = canvas.Canvas(str(path), pagesize=(420, 460), invariant=1)
                    draw_table(c, rows)
                    if overlay:
                        c.drawString(*origin, "1")
                        c.setFont("Helvetica", size)
                        c.drawString(origin[0] + delta[0], origin[1] + delta[1], "2")
                    else:
                        c.drawString(*origin, "12")
                    c.showPage()
                    c.save()
                control = self.extract(plain)
                self.assertEqual(control.returncode, 0, control.stderr)
                self.assertEqual(json.loads(control.stdout)["data"]["table_cells"][index]["text"], "12")
                r = self.extract(overprint)
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("Strongly overlapping glyphs", r.stderr)

    def test_ordinary_tight_spacing_and_outside_overprints_remain_supported(self):
        path = self.temp / "tight-spacing.pdf"
        c = canvas.Canvas(str(path), pagesize=(420, 460), invariant=1)
        draw_table(c, (("Metric", "FY2025"), ("Revenue", ""), ("Cost", "400")))
        # A small bbox overlap alone is not sufficient: neither center
        # lies inside the other box. Keep the legitimate adjacent digits.
        c.drawString(209, 160, "1")
        c.drawString(213.7, 160, "2")
        c.drawString(50, 400, "1")
        c.drawString(50.5, 400, "2")
        c.showPage()
        c.save()
        result = self.extract(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["data"]["table_cells"][3]["text"], "12")

    def test_overlapping_pair_budget_abstains_without_rejecting_disjoint_boxes(self):
        from extract_table import reject_strongly_overlapping_glyphs
        from table_gate import ReviewNeeded
        # Vertically disjoint boxes can overlap in x. Bound work even
        # when no pair meets the geometric rejection rule.
        stacked = {(0, 0): [(0, 0, 1, 1), (0, 2, 1, 3), (0, 4, 1, 5)]}
        with patch("extract_table.MAX_GLYPH_PAIR_CHECKS", 2):
            with self.assertRaisesRegex(ReviewNeeded, "Too many overlapping glyph pairs"):
                reject_strongly_overlapping_glyphs(stacked)
            reject_strongly_overlapping_glyphs({(0, 0): [(0, 0, 1, 1), (1, 0, 2, 1), (2, 0, 3, 1)]})

    def test_coincident_text_objects_require_review_in_selected_table(self):
        rows = (("Metric", "FY2025 (USD)"), ("Revenue", "123"), ("Cost", "400"))
        for kind, extra, accepted in (
                ("overprinted-amount", (209, 160, "123"), False),
                ("overprinted-heading", (209, 196, "FY2025 (USD)"), False),
                ("unrelated-overprinted-text", (50, 400, "Note"), True),
                ("plain", None, True)):
            with self.subTest(kind=kind):
                pdf = self.temp / f"{kind}.pdf"
                c = canvas.Canvas(str(pdf), pagesize=(420, 460), invariant=1)
                draw_table(c, rows)
                if extra is not None:
                    if accepted:
                        c.drawString(*extra)
                    c.drawString(*extra)
                c.showPage()
                c.save()
                result = self.extract(pdf)
                if accepted:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["data"]["table_cells"][3]["text"], "123")
                else:
                    self.assertEqual((result.returncode, result.stdout), (2, ""))
                    self.assertIn("Coincident duplicate glyph", result.stderr)

        # A visibly different plain value is valid; repeated digits at
        # distinct positions are not duplicate text objects.
        pdf = self.temp / "plain-repeated-digits.pdf"
        c = canvas.Canvas(str(pdf), pagesize=(420, 460), invariant=1)
        draw_table(c, (rows[0], ("Revenue", "112233"), rows[2]))
        c.showPage()
        c.save()
        result = self.extract(pdf)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["data"]["table_cells"][3]["text"], "112233")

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
