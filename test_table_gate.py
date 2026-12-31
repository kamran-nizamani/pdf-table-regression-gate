"""Synthetic fixtures and public compare() entry-point tests."""

from copy import deepcopy
import unittest
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from io import BytesIO

from table_gate import compare


def cell(text, row, col, width=1, bbox=None):
    return dict(text=text, start_row_offset_idx=row, end_row_offset_idx=row + 1,
                start_col_offset_idx=col, end_col_offset_idx=col + width,
                column_header=row == 0, row_header=col == 0 and row > 0, bbox=bbox)


def fixture(values=(("Metric", "FY2025 (USD)"), ("Revenue", "1,200"), ("Cost", "(400)"))):
    return {"prov": [{"page_no": 1}], "data": {"num_rows": len(values),
            "num_cols": len(values[0]), "table_cells": [
            cell(x, r, c) for r, row in enumerate(values) for c, x in enumerate(row)
            if x is not None]}}


def pdf_sample():
    """Create an actual digital PDF. PDFium control uses known fixture boxes, not a parser."""
    from reportlab.pdfgen import canvas
    from pypdfium2 import PdfDocument
    rows = [("Metric", "FY2025 (USD)"), ("Revenue", "1,200"), ("Cost", "(400)")]
    columns, origins_y = (40, 200, 360), (225, 185, 145, 105)
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=(400, 250), invariant=1)
    c.setFont("Helvetica", 12)
    for x in columns:
        c.line(x, origins_y[-1], x, origins_y[0])
    for y in origins_y:
        c.line(columns[0], y, columns[-1], y)
    for row, names in enumerate(rows):
        for col, name in enumerate(names):
            c.drawString(columns[col] + 8, origins_y[row] - 27, name)
    c.showPage()
    c.save()
    blob = buffer.getvalue()
    document = PdfDocument(blob)
    page = document[0]
    text_page = page.get_textpage()
    actual = tuple(tuple(text_page.get_text_bounded(
        left=columns[j], bottom=origins_y[i + 1], right=columns[j+1],
        top=origins_y[i]).strip() for j in range(2)) for i in range(3))
    for resource in (text_page, page, document):
        resource.close()
    assert actual == tuple(rows), actual
    return blob, fixture(actual)


class GateTests(unittest.TestCase):
    def test_reordered_rows_and_harmless_number_format(self):
        different = fixture((("metric", " FY2025 (USD) "), ("Cost", "-400"),
                             ("Revenue", "$1200")))
        self.assertEqual(compare(fixture(), different)["status"], "unchanged")

    def test_changed_row_label_heading_requires_review(self):
        a = fixture((("Metric (thousands)", "FY2025 (USD)"),
                     ("Revenue", "1,200"), ("Cost", "(400)")))
        b = fixture((("Metric (millions)", "FY2025 (USD)"),
                     ("Revenue", "1,200"), ("Cost", "(400)")))
        for before, after in ((a, b), (b, a)):
            with self.subTest(before=before["data"]["table_cells"][0]["text"]):
                result = compare(before, after)
                self.assertEqual(result["status"], "review_needed")
                self.assertIn("row-label heading changed", result["reason"].lower())
                self.assertEqual(result["changes"], [])
        b["data"]["table_cells"][3]["text"] = "1,300"
        self.assertEqual(compare(a, b)["status"], "review_needed")

    def test_compatibility_glyphs_do_not_alias_label_identity(self):
        for left, right in (("FY2025¹", "FY20251"), ("Revenue②", "Revenue2"),
                            ("Metric ⑩", "Metric 10"), ("Area m²", "Area m2")):
            with self.subTest(left=left, right=right):
                # Corner heading changes need review; row and column changes
                # must not silently disappear either.
                a = fixture(((left, "Year"), ("Revenue", "1200")))
                b = fixture(((right, "Year"), ("Revenue", "1200")))
                self.assertEqual(compare(a, b)["status"], "review_needed")
                a = fixture((("Metric", left), ("Revenue", "1200")))
                b = fixture((("Metric", right), ("Revenue", "1200")))
                self.assertEqual(compare(a, b)["status"], "changed")
                a = fixture((("Metric", "Year"), (left, "1200")))
                b = fixture((("Metric", "Year"), (right, "1200")))
                self.assertEqual(compare(a, b)["status"], "changed")

    def test_width_canonical_accents_and_whitespace_still_equivalent(self):
        a = fixture((("Ｍｅｔｒｉｃ", "ＦＹ２０２５"), ("Café", "1200")))
        b = fixture(((" metric ", "fy2025"), ("CAFE\u0301", "$1,200")))
        self.assertEqual(compare(a, b)["status"], "unchanged")

    def test_swap_flags_two_semantic_keys_and_keeps_evidence(self):
        a = fixture()
        b = deepcopy(a)
        cells = b["data"]["table_cells"]
        cells[3]["text"], cells[5]["text"] = cells[5]["text"], cells[3]["text"]
        cells[3]["bbox"] = {"l": 20, "r": 30, "t": 40, "b": 35}
        result = compare(a, b)
        self.assertEqual(result["status"], "changed")
        self.assertEqual([x["row"] for x in result["changes"]], ["cost", "revenue"])
        change = result["changes"][1]
        self.assertEqual(change["after"]["span"], (1, 2, 1, 2))
        self.assertEqual(change["after"]["page"], 1)
        self.assertEqual(change["after"]["bbox"]["l"], 20)

    def test_declared_span_metadata_must_match_offsets(self):
        clean = fixture()
        for field in ("row_span", "col_span"):
            for invalid in (2, 0, -1, True, "1", None):
                for index in (0, 3):
                    bad = deepcopy(clean)
                    bad["data"]["table_cells"][index][field] = invalid
                    for before, after in ((clean, bad), (bad, clean), (bad, bad)):
                        with self.subTest(field=field, invalid=invalid, cell=index):
                            result = compare(before, after)
                            self.assertEqual(result["status"], "review_needed")
                            self.assertIn(field, result["reason"])
                            self.assertEqual(result["changes"], [])

    def test_malformed_header_roles_never_become_unmarked(self):
        clean = fixture()
        for flag in ("column_header", "row_header", "row_section"):
            for invalid in (1, 0, "true", "false", None, [], {}):
                for index in (0, 2, 3):
                    bad = deepcopy(clean)
                    bad["data"]["table_cells"][index][flag] = invalid
                    for before, after in ((clean, bad), (bad, clean), (bad, bad)):
                        with self.subTest(flag=flag, invalid=invalid, index=index):
                            result = compare(before, after)
                            self.assertEqual(result["status"], "review_needed")
                            self.assertIn(flag, result["reason"])
                            self.assertEqual(result["changes"], [])

    def test_row_sections_require_review_not_flattening(self):
        clean = fixture()
        for index in (0, 2, 3):
            bad = deepcopy(clean)
            bad["data"]["table_cells"][index]["row_section"] = True
            for before, after in ((clean, bad), (bad, clean), (bad, bad)):
                with self.subTest(index=index):
                    result = compare(before, after)
                    self.assertEqual(result["status"], "review_needed")
                    self.assertIn("section", result["reason"].lower())
                    self.assertEqual(result["changes"], [])

    def test_omitted_or_boolean_roles_remain_compatible(self):
        clean = fixture()
        compact = deepcopy(clean)
        for item in compact["data"]["table_cells"]:
            for flag in ("column_header", "row_header", "row_section"):
                item.pop(flag, None)
        self.assertEqual(compare(clean, compact)["status"], "unchanged")
        for item in compact["data"]["table_cells"]:
            item.update(column_header=False, row_header=False, row_section=False)
        self.assertEqual(compare(clean, compact)["status"], "unchanged")

    def test_cli_rejects_semantic_role_metadata(self):
        clean = fixture()
        for flag, value in (("column_header", "true"), ("row_header", 1), ("row_section", True)):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as directory:
                bad = deepcopy(clean)
                bad["data"]["table_cells"][3][flag] = value
                before, after = Path(directory) / "before.json", Path(directory) / "after.json"
                before.write_text(json.dumps(clean), encoding="utf-8")
                after.write_text(json.dumps(bad), encoding="utf-8")
                result = subprocess.run(
                    [sys.executable, str(Path(__file__).with_name("table_gate.py")), str(before), str(after)],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "review_needed")

    def test_consistent_or_omitted_span_metadata_remains_accepted(self):
        clean = fixture()
        declared = deepcopy(clean)
        for item in declared["data"]["table_cells"]:
            item.update(row_span=1, col_span=1)
        self.assertEqual(compare(clean, declared)["status"], "unchanged")
        declared["data"]["table_cells"][3]["text"] = "1300"
        self.assertEqual(compare(clean, declared)["status"], "changed")

    def test_stored_native_span_records_still_compare(self):
        evidence = Path(__file__).parent / "evidence" / "native"
        def native(name):
            return json.loads((evidence / (name + ".native-tables.json")).read_text(encoding="utf-8"))["tables"][0]
        original = native("synthetic-table")
        for name, status, count in (("same-table-reformatted", "unchanged", 0),
                                    ("changed-table-swapped", "changed", 2)):
            with self.subTest(name=name):
                result = compare(original, native(name))
                self.assertEqual((result["status"], len(result["changes"])), (status, count))

    def test_cli_rejects_conflicting_span_metadata(self):
        clean = fixture()
        bad = deepcopy(clean)
        bad["data"]["table_cells"][3]["col_span"] = 2
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory) / "before.json", Path(directory) / "after.json"
            before.write_text(json.dumps(clean), encoding="utf-8")
            after.write_text(json.dumps(bad), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("table_gate.py")), str(before), str(after)],
                capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("col_span", json.loads(result.stdout)["reason"])

    def test_explicit_blank_differs_from_missing(self):
        a = fixture((("Metric", "FY2025 (USD)"), ("Revenue", ""), ("Cost", "(400)")))
        b = fixture((("Metric", "FY2025 (USD)"), ("Revenue", None), ("Cost", "(400)")))
        self.assertEqual(compare(a, b)["changes"][0]["kind"], "removed")

    def test_same_unobserved_value_cannot_be_certified(self):
        a = fixture((("Metric", "FY2025", "FY2024"),
                     ("Revenue", "1200", None), ("Cost", "400", "500")))
        b = fixture((("Metric", "FY2024", "FY2025"),
                     ("Cost", "500", "400"), ("Revenue", None, "1200")))
        for before, after in ((a, b), (b, a), (a, a)):
            with self.subTest(rows=before["data"]["num_rows"]):
                result = compare(before, after)
                self.assertEqual(result["status"], "review_needed")
                self.assertIn("unobserved in both", result["reason"])
                self.assertEqual(result["changes"], [])

    def test_shared_unobserved_value_not_hidden_by_another_change(self):
        a = fixture((("Metric", "FY2025"), ("Revenue", "1200"), ("Cost", None)))
        b = fixture((("Metric", "FY2025"), ("Revenue", "1300"), ("Cost", None)))
        result = compare(a, b)
        self.assertEqual(result["status"], "review_needed")
        self.assertIn("unobserved in both", result["reason"])

    def test_explicit_blank_in_both_is_observed_and_can_pass(self):
        a = fixture((("Metric", "FY2025"), ("Revenue", "1200"), ("Cost", "")))
        b = fixture((("Metric", "FY2025"), ("Revenue", "$1,200"), ("Cost", " ")))
        self.assertEqual(compare(a, b)["status"], "unchanged")

    def test_unobserved_added_or_removed_row_requires_review(self):
        a = fixture()
        b = fixture((("Metric", "FY2025 (USD)"), ("Revenue", "1,200"),
                     ("Cost", "(400)"), ("Tax", None)))
        for before, after in ((a, b), (b, a)):
            with self.subTest(before=before["data"]["num_rows"]):
                result = compare(before, after)
                self.assertEqual(result["status"], "review_needed")
                self.assertIn("changed row label", result["reason"])

    def test_unobserved_added_or_removed_column_requires_review(self):
        a = fixture()
        b = fixture((("Metric", "FY2025 (USD)", "FY2024 (USD)"),
                     ("Revenue", "1,200", None), ("Cost", "(400)", None)))
        for before, after in ((a, b), (b, a)):
            with self.subTest(before=before["data"]["num_cols"]):
                result = compare(before, after)
                self.assertEqual(result["status"], "review_needed")
                self.assertIn("changed column heading", result["reason"])

    def test_observed_blank_on_added_axis_remains_a_change(self):
        a = fixture()
        b = fixture((("Metric", "FY2025 (USD)"), ("Revenue", "1,200"),
                     ("Cost", "(400)"), ("Tax", "")))
        result = compare(a, b)
        self.assertEqual(result["status"], "changed")
        self.assertEqual(result["changes"][0]["kind"], "added")
        self.assertEqual(result["changes"][0]["after"]["text"], "")

    def test_unobserved_axis_does_not_get_hidden_by_other_changes(self):
        a = fixture()
        b = fixture((("Metric", "FY2025 (USD)"), ("Revenue", "1,300"),
                     ("Cost", "(400)"), ("Tax", None)))
        self.assertEqual(compare(a, b)["status"], "review_needed")

    def test_cli_exits_review_on_unobserved_changed_axis(self):
        a = fixture()
        b = fixture((("Metric", "FY2025 (USD)"), ("Revenue", "1,200"),
                     ("Cost", "(400)"), ("Tax", None)))
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory) / "before.json", Path(directory) / "after.json"
            before.write_text(json.dumps(a), encoding="utf-8")
            after.write_text(json.dumps(b), encoding="utf-8")
            run = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("table_gate.py")), str(before), str(after)],
                capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["status"], "review_needed")

    def test_cli_rejects_ambiguous_or_nonfinite_json_before_scoring(self):
        clean = json.dumps(fixture(), ensure_ascii=False)
        bad_payloads = [
            (clean.replace('"text": "1,200"', '"text": "1,300", "text": "1,200"'), "Duplicate JSON field"),
            (clean.replace('"num_rows": 3', '"num_rows": 99, "num_rows": 3'), "Duplicate JSON field"),
            (clean.replace('"bbox": null', '"bbox": {"l": NaN}', 1), "Non-finite JSON number"),
            (clean.replace('"bbox": null', '"bbox": {"l": Infinity}', 1), "Non-finite JSON number"),
            (clean.replace('"bbox": null', '"bbox": {"l": 1e999}', 1), "Non-finite JSON number"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory) / "a.json", Path(directory) / "b.json"
            script = str(Path(__file__).with_name("table_gate.py"))
            for payload, reason in bad_payloads:
                self.assertNotEqual(clean, payload)
                for before, after in ((clean, payload), (payload, clean)):
                    with self.subTest(payload=payload[:120], reason=reason):
                        a.write_text(before, encoding="utf-8")
                        b.write_text(after, encoding="utf-8")
                        run = subprocess.run([sys.executable, script, str(a), str(b)],
                                             capture_output=True, text=True, timeout=10)
                        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                        result = json.loads(run.stdout)
                        self.assertEqual(result["status"], "review_needed")
                        self.assertIn(reason, result["reason"])
                        self.assertEqual(result["changes"], [])
            a.write_text(clean, encoding="utf-8")
            b.write_text(clean.replace('"bbox": null', '"bbox": {"l": 10.5}', 1), encoding="utf-8")
            run = subprocess.run([sys.executable, script, str(a), str(b)],
                                 capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stdout)
            self.assertEqual(json.loads(run.stdout)["status"], "unchanged")

    def test_cli_rejects_unpaired_surrogates_in_json_strings_and_keys(self):
        clean = fixture()
        malformed_heading = deepcopy(clean)
        malformed_heading["data"]["table_cells"][0]["text"] = "Metric\ud800"
        malformed_row = deepcopy(clean)
        malformed_row["data"]["table_cells"][2]["text"] = "Revenue\udfff"
        malformed_bbox = deepcopy(clean)
        malformed_bbox["data"]["table_cells"][3].update(
            text="1300", bbox={"nested": ["\ud800"]})
        malformed_key = deepcopy(clean)
        malformed_key["data"]["table_cells"][3].update(
            text="1300", bbox={"\udfff": 1})
        ignored_metadata = deepcopy(clean)
        ignored_metadata["metadata"] = {"notes": ["\ud800"]}
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory) / "a.json", Path(directory) / "b.json"
            script = str(Path(__file__).with_name("table_gate.py"))
            for name, malformed in (("heading", malformed_heading), ("row", malformed_row),
                                    ("bbox value", malformed_bbox), ("bbox key", malformed_key),
                                    ("ignored metadata", ignored_metadata)):
                for direction, (before, after) in enumerate(((clean, malformed),
                        (malformed, clean), (malformed, malformed))):
                    with self.subTest(name=name, direction=direction):
                        a.write_text(json.dumps(before), encoding="utf-8")
                        b.write_text(json.dumps(after), encoding="utf-8")
                        run = subprocess.run([sys.executable, script, str(a), str(b)],
                                             capture_output=True, text=True, timeout=10)
                        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                        result = json.loads(run.stdout)
                        self.assertEqual(result["status"], "review_needed")
                        self.assertIn("Unpaired Unicode surrogate", result["reason"])
                        self.assertEqual(result["changes"], [])
                        self.assertEqual(run.stderr, "")

    def test_cli_accepts_valid_supplementary_unicode_and_escaped_pairs(self):
        before = fixture((("Metric", "FY2025"), ("Revenue 🧾", "1200")))
        after = deepcopy(before)
        after["data"]["table_cells"][3].update(text="1300", bbox={"note": "سنڌي 🧾"})
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory) / "a.json", Path(directory) / "b.json"
            a.write_text(json.dumps(before, ensure_ascii=True), encoding="utf-8")
            b.write_text(json.dumps(after, ensure_ascii=False), encoding="utf-8")
            run = subprocess.run([sys.executable, str(Path(__file__).with_name("table_gate.py")),
                                  str(a), str(b)], capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            result = json.loads(run.stdout)
        self.assertEqual(result["status"], "changed")
        self.assertEqual(result["changes"][0]["row"], "revenue 🧾")
        self.assertEqual(result["changes"][0]["after"]["bbox"]["note"], "سنڌي 🧾")

    def test_overlap_with_spanning_header_abstains(self):
        a = fixture((("Metric", "FY2025", "FY2024"), ("Revenue", "1200", "1100")))
        b = deepcopy(a)
        b["data"]["table_cells"].append(cell("Years", 0, 1, width=2))
        result = compare(a, b)
        self.assertEqual(result["status"], "review_needed")
        self.assertIn("Overlapping raw cells", result["reason"])

    def test_numeric_body_header_flags_require_review(self):
        normal = fixture()
        # These controlled structured fixtures simulate contradictory parser
        # metadata, not a claim that a real PDF parser behaved this way.
        for flag in ("column_header", "row_header"):
            suspect = deepcopy(normal)
            suspect["data"]["table_cells"][3][flag] = True
            for before, after in ((normal, suspect), (suspect, normal), (suspect, suspect)):
                with self.subTest(flag=flag):
                    result = compare(before, after)
                    self.assertEqual(result["status"], "review_needed")
                    self.assertIn("header-marked numeric body", result["reason"])
                    self.assertEqual(result["changes"], [])
        # The first-column row-label flag itself is optional, including for
        # native parser records. This stays compatible with prior evidence.
        unmarked = deepcopy(normal)
        unmarked["data"]["table_cells"][2]["row_header"] = False
        self.assertEqual(compare(normal, unmarked)["status"], "unchanged")

    def test_merged_column_header_without_subheaders_abstains(self):
        b = fixture((("Metric", "Years", None), ("Revenue", "1200", "1100")))
        b["data"]["table_cells"][1]["end_col_offset_idx"] = 3
        self.assertIn("Ambiguous", compare(b, b)["reason"])

    def test_duplicate_normalized_row_abstains(self):
        b = fixture((("Metric", "FY2025"), ("Revenue", "1200"), (" revenue ", "1100")))
        self.assertIn("repeated row", compare(b, b)["reason"])

    def test_compatibility_digits_are_not_silently_turned_into_amounts(self):
        for annotated, ordinary in (("1200¹", "12001"), ("10²", "102"), ("①200", "1200"),
                                    ("⑩", "10"), ("１２３⁴", "1234")):
            a = fixture((("Metric", "FY2025"), ("Revenue", annotated)))
            b = fixture((("Metric", "FY2025"), ("Revenue", ordinary)))
            for before, after in ((a, b), (b, a), (a, a)):
                with self.subTest(annotated=annotated, ordinary=ordinary):
                    result = compare(before, after)
                    self.assertEqual(result["status"], "review_needed")
                    self.assertIn("Unsupported amount", result["reason"])

    def test_fullwidth_amounts_and_unicode_minus_keep_equivalent_values(self):
        a = fixture((("Metric", "FY2025"), ("Revenue", "＄１，２００．００"), ("Cost", "（４００）")))
        b = fixture((("Metric", "FY2025"), ("Revenue", "$1200"), ("Cost", "−400")))
        self.assertEqual(compare(a, b)["status"], "unchanged")

    def test_large_accounting_number_is_exact(self):
        n = "12345678901234567890123456789012.99"
        changed_n = "12345678901234567890123456789012.98"
        a = fixture((("Metric", "FY2025"), ("Revenue", "(" + n + ")")))
        b = fixture((("Metric", "FY2025"), ("Revenue", "-" + n)))
        c = fixture((("Metric", "FY2025"), ("Revenue", "(" + changed_n + ")")))
        self.assertEqual(compare(a, b)["status"], "unchanged")
        self.assertEqual(compare(a, c)["status"], "changed")

    def test_invalid_offsets_abstain(self):
        a, b = fixture(), fixture()
        b["data"]["table_cells"][0]["end_row_offset_idx"] = 99
        self.assertEqual(compare(a, b)["status"], "review_needed")

    def test_synthetic_pdfium_geometry_control_then_mutated_cell_fixture(self):
        _, reference = pdf_sample()
        self.assertEqual(compare(fixture(), reference)["status"], "unchanged")
        mutated = deepcopy(reference)
        cells = mutated["data"]["table_cells"]
        cells[3]["text"], cells[5]["text"] = cells[5]["text"], cells[3]["text"]
        self.assertEqual(len(compare(reference, mutated)["changes"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
