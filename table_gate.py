"""Compare raw cells in a single selected Docling-style financial table."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
import re
import unicodedata


class ReviewNeeded(ValueError):
    """The table cannot be mapped unambiguously within the prototype contract."""


MAX_POSITIONS = 100_000
MAX_RAW_TEXT = 1024
NUMBER = re.compile(r"([+-]?)(?:\$)?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)", re.ASCII)


# ASCII fullwidth forms are accepted formatting. Do not apply broad NFKC:
# e.g. FY2025¹ and FY20251, or m² and m2, are distinct headings.
LABEL_WIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}


def label(text):
    normalized = unicodedata.normalize("NFC", text.translate(LABEL_WIDTH))
    return " ".join(unicodedata.normalize("NFC", normalized.casefold()).split())


# Only the width variants of the supported numeric alphabet and the
# mathematical minus sign are equivalent formatting. Broad compatibility
# normalization would turn superscripts/footnote markers into value digits.
AMOUNT_CHARACTERS = str.maketrans("０１２３４５６７８９＋－＄，．（）−", "0123456789+-$,.()-")


def amount(text):
    s = text.translate(AMOUNT_CHARACTERS).strip()
    parens = s.startswith("(") and s.endswith(")")
    match = NUMBER.fullmatch(s[1:-1].strip() if parens else s)
    if not match or (parens and match[1]):
        raise ReviewNeeded(f"Unsupported amount: {text[:80]!r}")
    value = Decimal(match[1] + match[2].replace(",", ""))
    return value.copy_negate() if parens else value


@dataclass(frozen=True)
class Cell:
    text: str
    span: tuple
    source_page: int | None
    bbox: dict | None
    column_header: bool
    row_header: bool

    def evidence(self):
        return {"text": self.text, "span": self.span, "page": self.source_page,
                "bbox": self.bbox, "column_header": self.column_header,
                "row_header": self.row_header}


def read_cells(table):
    try:
        data = table["data"]
        nr, nc = data["num_rows"], data["num_cols"]
        items = data["table_cells"]
    except (KeyError, TypeError) as e:
        raise ReviewNeeded("Expected Docling TableItem.data with raw table_cells") from e
    if not (type(nr) is int and type(nc) is int and nr >= 2 and nc >= 2
            and nr * nc <= MAX_POSITIONS and isinstance(items, list)
            and 1 <= len(items) <= MAX_POSITIONS):
        raise ReviewNeeded("Invalid or oversized table")
    prov = table.get("prov", [])
    page = prov[0].get("page_no") if (
        isinstance(prov, list) and len(prov) == 1 and isinstance(prov[0], dict)
    ) else None
    page = page if type(page) is int and page > 0 else None
    occupied = {}
    keys = ("start_row_offset_idx", "end_row_offset_idx",
            "start_col_offset_idx", "end_col_offset_idx")
    for item in items:
        try:
            r0, r1, c0, c1 = (item[k] for k in keys)
            raw = item["text"]
        except (KeyError, TypeError) as e:
            raise ReviewNeeded("Malformed cell") from e
        if not (all(type(x) is int for x in (r0, r1, c0, c1))
                and 0 <= r0 < r1 <= nr and 0 <= c0 < c1 <= nc
                and isinstance(raw, str) and len(raw) <= MAX_RAW_TEXT):
            raise ReviewNeeded("Invalid or oversized cell span or text")
        # Docling can carry the extent twice. Accept compact fixtures that
        # omit explicit spans, but never silently select one contradictory
        # representation when both are supplied.
        for key, extent in (("row_span", r1 - r0), ("col_span", c1 - c0)):
            if key in item and (type(item[key]) is not int or item[key] != extent):
                raise ReviewNeeded(f"Cell {key} disagrees with offsets")
        # Header roles affect the semantic index, so a malformed flag must
        # not silently act like False. Compact records may omit these fields.
        for key in ("column_header", "row_header", "row_section"):
            if key in item and type(item[key]) is not bool:
                raise ReviewNeeded(f"Cell {key} must be a boolean")
        # Section titles introduce grouping beyond a flat row-label index.
        if item.get("row_section") is True:
            raise ReviewNeeded("Row section title is outside the prototype contract")
        if r0 != 0 and (r1 - r0 != 1 or c1 - c0 != 1):
            raise ReviewNeeded("Merged body cells are outside the prototype contract")
        if r0 == 0 and r1 != 1:
            raise ReviewNeeded("Header spans into body")
        box = item.get("bbox")
        cell = Cell(raw, (r0, r1, c0, c1), page,
                    dict(box) if isinstance(box, dict) else None,
                    item.get("column_header") is True, item.get("row_header") is True)
        for row in range(r0, r1):
            for col in range(c0, c1):
                if (row, col) in occupied:
                    raise ReviewNeeded(f"Overlapping raw cells at row {row}, column {col}")
                occupied[row, col] = cell
    return nr, nc, occupied


def _index_table(table):
    nr, nc, raw = read_cells(table)
    cols = []
    if (0, 0) not in raw or not label(raw[0, 0].text) or raw[0, 0].span[3] != 1:
        raise ReviewNeeded("Unique row-label heading required in first column")
    for col in range(1, nc):
        cell = raw.get((0, col))
        if cell is None or not label(cell.text):
            raise ReviewNeeded("Missing numeric column heading")
        cols.append(label(cell.text))
    if len(set(cols)) != len(cols):
        raise ReviewNeeded("Ambiguous repeated or merged numeric column heading")
    result, row_labels = {}, set()
    for row in range(1, nr):
        cell = raw.get((row, 0))
        if cell is None or not label(cell.text) or cell.column_header:
            raise ReviewNeeded("Missing or repeated header in body")
        row_label = label(cell.text)
        if row_label in row_labels:
            raise ReviewNeeded("Ambiguous repeated row label")
        row_labels.add(row_label)
        for col, heading in enumerate(cols, start=1):
            value = raw.get((row, col))
            if value is None:
                continue
            # A header role inside the numeric body contradicts the
            # single-level table contract, even if its text looks numeric.
            if value.column_header or value.row_header:
                raise ReviewNeeded("Unexpected header-marked numeric body cell")
            # Preserve a real blank as a distinct observed cell. Uncovered positions stay missing.
            number = amount(value.text) if value.text.strip() else None
            result[row_label, heading] = (number, value)
    if not result:
        raise ReviewNeeded("Table has no observable value cells")
    return result, row_labels, set(cols), label(raw[0, 0].text)


def index_table(table):
    """Return the observed cell index (uncovered positions are not blank cells)."""
    indexed, _, _, _ = _index_table(table)
    return indexed


def compare(before, after):
    """Return explicit review state or numeric changes. Offsets and bbox are evidence only."""
    try:
        a, a_rows, a_cols, a_row_heading = _index_table(before)
        b, b_rows, b_cols, b_row_heading = _index_table(after)
        # The corner heading can carry unit/scale or metric context for all
        # otherwise identical numeric keys. Do not assume the same semantics.
        if a_row_heading != b_row_heading:
            raise ReviewNeeded("Row-label heading changed; verify table identity and units")
        # A changed axis with no observed values would be invisible in the
        # numeric-key diff. Request review instead of silently passing it.
        for side, values, rows, cols in (
                ("before", a, a_rows - b_rows, a_cols - b_cols),
                ("after", b, b_rows - a_rows, b_cols - a_cols)):
            visible_rows = {row for row, _ in values}
            visible_cols = {heading for _, heading in values}
            if rows - visible_rows:
                raise ReviewNeeded(f"{side}: changed row label has no observed value cells")
            if cols - visible_cols:
                raise ReviewNeeded(f"{side}: changed column heading has no observed value cells")
        # A shared semantic position missing from both versions never enters
        # the key union below. There is no evidence those values agree, even
        # when other observed positions match (or have detectable changes).
        # Both input grids are bounded by MAX_POSITIONS, so their intersection
        # can be checked without expanding an unbounded Cartesian product.
        shared_cols = a_cols & b_cols
        if any((row, col) not in a and (row, col) not in b
               for row in a_rows & b_rows for col in shared_cols):
            raise ReviewNeeded("Shared row/column value is unobserved in both tables")
    except ReviewNeeded as e:
        return {"status": "review_needed", "reason": str(e), "changes": []}
    changes = []
    for k in sorted(a.keys() | b.keys()):
        old, new = a.get(k), b.get(k)
        if old is not None and new is not None and old[0] == new[0]:
            continue
        changes.append({"row": k[0], "heading": k[1], "kind":
                        "added" if old is None else "removed" if new is None else "changed",
                        "before": old[1].evidence() if old is not None else None,
                        "after": new[1].evidence() if new is not None else None})
    return {"status": "changed" if changes else "unchanged", "changes": changes}


def unique_json_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReviewNeeded(f"Duplicate JSON field: {key[:80]!r}")
        result[key] = value
    return result


def reject_nonfinite(token):
    raise ReviewNeeded("Non-finite JSON number")


def finite_json_float(token):
    value = float(token)
    if not isfinite(value):
        reject_nonfinite(token)
    return value



def validate_json_unicode(value):
    """Reject invalid Unicode scalar strings before indexing or reporting."""
    # Python's JSON decoder accepts unpaired surrogate escapes (including in
    # otherwise unused metadata). Such strings cannot be emitted as UTF-8.
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, str):
            try:
                current.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ReviewNeeded("Unpaired Unicode surrogate in table JSON") from exc
        elif isinstance(current, dict):
            pending.extend(current)
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)
    return value


def main(argv=None):
    import argparse
    import json
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="serialized Docling TableItem JSON")
    parser.add_argument("after", type=Path, help="serialized Docling TableItem JSON")
    args = parser.parse_args(argv)
    try:
        sources = []
        for path in (args.before, args.after):
            with path.open("rb") as file:
                payload = file.read(8_000_001)
            if len(payload) > 8_000_000:
                raise ReviewNeeded("Table JSON exceeds byte limit")
            table = json.loads(payload, object_pairs_hook=unique_json_fields,
                               parse_constant=reject_nonfinite,
                               parse_float=finite_json_float)
            sources.append(validate_json_unicode(table))
        result = compare(*sources)
    except (OSError, ValueError, RecursionError) as e:
        result = {"status": "review_needed", "reason": str(e), "changes": []}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {"unchanged": 0, "changed": 1, "review_needed": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
