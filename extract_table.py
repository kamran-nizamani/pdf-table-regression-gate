"""Extract one explicitly selected digital PDF table into the gate's raw-cell schema."""

import argparse
from bisect import bisect_right
import json
from math import isfinite
from pathlib import Path
import sys

from table_gate import MAX_POSITIONS, ReviewNeeded, index_table

MAX_PDF_BYTES = 20_000_000
MAX_GLYPH_PAIR_CHECKS = 200_000


def reject_strongly_overlapping_glyphs(cells):
    """Conservatively reject pairs whose centers are inside each other's boxes."""
    comparisons = 0
    for boxes in cells.values():
        boxes.sort(key=lambda box: box[0])
        for i, a in enumerate(boxes):
            ax, ay = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
            # Only inspect pairs with horizontal overlap. Bound the added
            # comparison work even for dense vertically stacked text.
            for j in range(i + 1, len(boxes)):
                b = boxes[j]
                if b[0] >= a[2]:
                    break
                comparisons += 1
                if comparisons > MAX_GLYPH_PAIR_CHECKS:
                    raise ReviewNeeded("Too many overlapping glyph pairs to verify selected ruled table")
                bx, by = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                if (a[0] < bx < a[2] and a[1] < by < a[3]
                        and b[0] < ax < b[2] and b[1] < ay < b[3]):
                    raise ReviewNeeded("Strongly overlapping glyphs in selected ruled table")


def extract_ruled(path, page_number, table_number):
    """Discover a grid from vector rulings, with no caller-supplied coordinates."""
    import pdfplumber

    with pdfplumber.open(path, pages=[page_number]) as doc:
        if len(doc.pages) != 1:
            raise ReviewNeeded(f"Page {page_number} does not exist")
        page = doc.pages[0]
        tables = sorted(page.find_tables({
            "vertical_strategy": "lines_strict",
            "horizontal_strategy": "lines_strict",
        }), key=lambda table: (table.bbox[1], table.bbox[0]))
        if not tables:
            raise ReviewNeeded(f"No ruled table found on page {page_number}")
        if table_number is None and len(tables) != 1:
            raise ReviewNeeded(f"{len(tables)} tables found; select one with --table")
        ix = table_number or 1
        if ix > len(tables):
            raise ReviewNeeded(f"Page has {len(tables)} tables, not {ix}")
        table = tables[ix - 1]
        # pdfplumber finds vector rulings/text outside the displayed page, too.
        # Its page.bbox and cropbox share top-left coordinates with table.bbox.
        # Require the selected grid to fit both (their visible intersection),
        # rather than compare values hidden by a page/crop boundary.
        x0, top, x1, bottom = table.bbox
        for bounds in (page.bbox, page.cropbox):
            left, page_top, right, page_bottom = bounds
            if not (all(isfinite(z) for z in (*table.bbox, *bounds))
                    and left <= x0 < x1 <= right
                    and page_top <= top < bottom <= page_bottom):
                raise ReviewNeeded("Selected ruled table exceeds visible page bounds (MediaBox/CropBox)")
        rows = [row.cells for row in table.rows]
        if len(rows) < 2 or len(rows[0]) < 2 or len(rows[0]) * len(rows) > MAX_POSITIONS:
            raise ReviewNeeded("Unsupported ruled table dimensions")
        # Refuse a nonuniform grid. In a merged table a box can span several detected
        # boundaries; assigning its text to just the first coordinate is not valid.
        ys = sorted({coordinate for row in rows for box in row if box
                     for coordinate in (box[1], box[3])})
        xs = sorted({coordinate for row in rows for box in row if box
                     for coordinate in (box[0], box[2])})
        if (not all(isfinite(z) for z in xs + ys)
                or len(xs) != len(rows[0]) + 1 or len(ys) != len(rows) + 1
                or not all(len(row) == len(xs) - 1 for row in rows)
                or any(box != (xs[c], ys[r], xs[c + 1], ys[r + 1])
                       for r, row in enumerate(rows) for c, box in enumerate(row))):
            raise ReviewNeeded("Merged, missing, or irregular ruled cells")
        # Match pdfplumber's half-open midpoint inclusion rule for this
        # selected grid. Text objects with identical boxes can be
        # overprinted (even when their text differs) but concatenated into
        # an apparent amount or heading. Geometry, not text identity, is
        # the key. Do not guess which glyph is meaningful or reject
        # unrelated page text outside the selected grid.
        seen_glyphs = {}
        cell_glyphs = {}
        for char in page.chars:
            gx0, gt, gx1, gb = (char[k] for k in ("x0", "top", "x1", "bottom"))
            # A midpoint alone cannot disambiguate a non-whitespace glyph
            # that overlaps two cells or straddles the outside grid edge.
            # Include partly overlapping glyphs even when their midpoint
            # would be discarded. Merely touching a boundary is allowed.
            if (char["text"].strip()
                    and max(x0, gx0) < min(x1, gx1)
                    and max(top, gt) < min(bottom, gb)):
                xi, yi = bisect_right(xs, gx0), bisect_right(ys, gt)
                if ((xi < len(xs) and xs[xi] < gx1)
                        or (yi < len(ys) and ys[yi] < gb)):
                    raise ReviewNeeded("Glyph crosses a ruled cell boundary")
            if not (x0 <= (gx0 + gx1) / 2 < x1 and top <= (gt + gb) / 2 < bottom):
                continue
            key = (gx0, gt, gx1, gb)
            if key in seen_glyphs:
                if seen_glyphs[key] == char["text"]:
                    raise ReviewNeeded("Coincident duplicate glyph in selected ruled table")
                raise ReviewNeeded("Coincident distinct glyphs in selected ruled table")
            seen_glyphs[key] = char["text"]
            if char["text"].strip() and gx0 < gx1 and gt < gb:
                cell = (bisect_right(xs, (gx0 + gx1) / 2) - 1,
                        bisect_right(ys, (gt + gb) / 2) - 1)
                cell_glyphs.setdefault(cell, []).append(key)
        reject_strongly_overlapping_glyphs(cell_glyphs)
        values = table.extract()
        cells = []
        for r, (row, texts) in enumerate(zip(rows, values, strict=True)):
            for c, (box, value) in enumerate(zip(row, texts, strict=True)):
                l, t, right, b = box
                cells.append({
                    "text": value,
                    "start_row_offset_idx": r, "end_row_offset_idx": r + 1,
                    "start_col_offset_idx": c, "end_col_offset_idx": c + 1,
                    "column_header": r == 0, "row_header": r > 0 and c == 0,
                    "bbox": {"l": l, "t": t, "r": right, "b": b,
                             "coord_origin": "TOPLEFT"},
                })
        return {
            "extractor": "pdfplumber-ruled",
            "prov": [{"page_no": page_number}],
            "data": {"num_rows": len(rows), "num_cols": len(rows[0]), "table_cells": cells},
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--page", type=int, required=True, help="one-based source page")
    parser.add_argument("--table", type=int, help="one-based index on the page, top to bottom")
    args = parser.parse_args(argv)
    if args.page < 1 or (args.table is not None and args.table < 1):
        parser.error("page and table numbers start at 1")
    try:
        if not args.pdf.is_file() or args.pdf.stat().st_size > MAX_PDF_BYTES:
            raise ReviewNeeded("Expected a local PDF file no larger than 20 MB")
        if args.pdf.suffix.lower() != ".pdf":
            raise ReviewNeeded("Expected a .pdf file")
        table = extract_ruled(args.pdf, args.page, args.table)
        index_table(table)  # do not emit an ambiguous candidate as usable data
    except ImportError:
        print("Review needed: install pdfplumber==0.11.9", file=sys.stderr)
        return 2
    except Exception as e:
        # External parse errors never become a successful empty table. stdout stays
        # empty, so piping failed extraction into the gate cannot pass.
        print(f"Review needed: {str(e)[:240] or type(e).__name__}", file=sys.stderr)
        return 2
    print(json.dumps(table, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
