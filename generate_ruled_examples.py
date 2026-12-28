"""Regenerate reproducible ruled PDFs to exercise the actual extraction path."""
from pathlib import Path

from reportlab.pdfgen import canvas

NORMAL = (("Metric", "FY2025 (USD)"), ("Revenue", "1,200"), ("Cost", "(400)"))
SWAPPED = (NORMAL[0], ("Revenue", "(400)"), ("Cost", "1,200"))
REORDERED = (NORMAL[0], ("Cost", "-400"), ("Revenue", "$1200"))


def draw_table(c, rows, *, x0=40, top=220, merged_header=False, ruled=True):
    xs = [x0 + i * 160 for i in range(len(rows[0]) + 1)]
    ys = [top - i * 36 for i in range(len(rows) + 1)]
    c.setFont("Helvetica", 12)
    if ruled:
        for i, x in enumerate(xs):
            c.line(x, ys[-1], x, ys[1 if merged_header and i == 1 else 0])
        for y in ys:
            c.line(xs[0], y, xs[-1], y)
    for r, row in enumerate(rows):
        for col, word in enumerate(row):
            c.drawString(xs[col] + 9, ys[r] - 24, word)


def generate(target):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    for name, rows, kwargs in (
        ("same-table-reformatted.pdf", REORDERED, {"x0": 60, "top": 211}),
        ("changed-table-swapped.pdf", SWAPPED, {}),
        ("unsupported-unruled.pdf", NORMAL, {"ruled": False}),
        ("unsupported-merged.pdf", NORMAL, {"merged_header": True}),
        ("multiple-tables.pdf", NORMAL, {}),
    ):
        c = canvas.Canvas(str(target / name), pagesize=(420, 460), invariant=1)
        draw_table(c, rows, **kwargs)
        if name == "multiple-tables.pdf":
            draw_table(c, SWAPPED, top=405)
        c.showPage()
        c.save()


if __name__ == "__main__":
    generate(Path(__file__).parent / "examples")
