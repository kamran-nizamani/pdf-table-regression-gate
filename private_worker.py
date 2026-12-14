"""Compare two validated temporary PDF files using the existing ruled extractor."""
import json
from pathlib import Path
import sys

from extract_table import extract_ruled
from table_gate import ReviewNeeded, compare, index_table


def limits():
    try:
        import resource
    except ImportError:
        return
    for kind, ceiling in ((resource.RLIMIT_CPU, 7), (resource.RLIMIT_AS, 512 * 1024 * 1024)):
        _, maximum = resource.getrlimit(kind)
        effective = ceiling if maximum == resource.RLIM_INFINITY else min(ceiling, maximum)
        resource.setrlimit(kind, (effective, effective))


def run(directory, numbers):
    tables = []
    for i, side in enumerate(("before", "after")):
        try:
            table = extract_ruled(directory / (side + ".pdf"), numbers[2 * i],
                                  numbers[2 * i + 1] or None)
            index_table(table)
        except ReviewNeeded as exc:
            return {"status": "review_needed", "reason": f"{side.capitalize()} PDF: {exc}",
                    "changes": []}
        except Exception:
            return {"status": "review_needed",
                    "reason": f"{side.capitalize()} PDF is unreadable or unsupported.", "changes": []}
        tables.append(table)
    result = compare(*tables)
    result["compared_cells"] = len(index_table(tables[0]).keys() | index_table(tables[1]).keys())
    result["extractor"] = "pdfplumber-ruled"
    return result


if __name__ == "__main__":
    limits()
    print(json.dumps(run(Path(sys.argv[1]), list(map(int, sys.argv[2:])))))
