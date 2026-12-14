"""Vercel application for the fixed, read-only portfolio examples."""
from functools import lru_cache
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, send_from_directory

from extract_table import extract_ruled
from table_gate import ReviewNeeded, compare, index_table
from private_upload import private

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public" / "demo"
CASES = {
    "swapped": "changed-table-swapped.pdf",
    "reformatted": "same-table-reformatted.pdf",
    "merged": "unsupported-merged.pdf",
}
app = Flask(__name__, static_folder=None)
app.register_blueprint(private)


@lru_cache(maxsize=len(CASES))
def example_report(case):
    """A fixed allowlist is the only route to the PDF extractor."""
    tables = []
    for name in ("synthetic-table.pdf", CASES[case]):
        try:
            extracted = extract_ruled(ROOT / "examples" / name, 1, None)
            index_table(extracted)
        except ReviewNeeded as exc:
            return {"status": "review_needed", "reason": str(exc), "changes": []}
        tables.append(extracted)
    result = compare(*tables)
    result["compared_cells"] = len(index_table(tables[0]).keys() | index_table(tables[1]).keys())
    result["extractor"] = "pdfplumber-ruled"
    return result


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
    )
    return response


@app.get("/")
def home():
    # Vercel serves public/ assets separately from the Python function bundle.
    return redirect("/demo/index.html", code=302)


@app.get("/demo/index.html")
def index():
    return send_from_directory(PUBLIC, "index.html")


@app.get("/demo/style.css")
def styles():
    return send_from_directory(PUBLIC, "style.css")


@app.get("/demo/demo.js")
def code():
    return send_from_directory(PUBLIC, "demo.js", mimetype="text/javascript")


@app.get("/api/demo/<case>")
def report(case):
    if case not in CASES:
        return jsonify(error="Unknown example."), 404
    return jsonify(example_report(case))


@app.get("/api/health")
def health():
    return Response("ok\n", mimetype="text/plain")
