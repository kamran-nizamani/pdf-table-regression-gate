# PDF Table Regression Gate

Compare numerical values in two versions of one selected table by row label and column heading. It preserves original cell text, page, bounding box, and half-open row/column offsets. Reorderings and equivalent amount formatting pass; changes are flagged. Ambiguous tables are sent to review rather than silently resolved.

## Vercel portfolio demo

`app.py` exports the Flask application at the repository root. The public demo runs
the actual ruled-table extractor against three fixed pairs of synthetic PDFs:
swapped values, harmless reformatting, and a merged-cell table requiring review.
It has no PDF upload endpoint and uses no environment variables.

For Vercel, use **Flask** (or auto-detect), repository root `.`, and the default
build settings. Select the commit that includes `app.py`; older CLI-only commits
do not have a web entrypoint. Verify a Preview deployment before promoting it.

To try it locally: `python -m pip install -r requirements.txt`, then
`python -m flask --app app run` and open http://127.0.0.1:5000.

## Private upload version

The public demo remains fixed-example only. Set a **sensitive**, high-entropy
ASCII `PDF_GATE_ACCESS_TOKEN` (at least 32 characters) in the selected Vercel
environment to enable `/private/`. On the login prompt use `pdfgate` as the
username and the access token as the password. Without the token, the route
returns 503 and cannot process uploads. Never commit or publish the token.
Start in Preview and verify access before enabling it on a production project.

The private version processes two owned, trusted digital PDFs (1.25 MiB each),
extracts one ruled numerical table per file, shows cell evidence and exports
JSON. PDFs are transferred to the service, not processed in the browser.
Temporary files are removed after a completed request. Extraction runs in
a time-limited child process with CPU and memory limits on Linux. These
controls do not make the parser safe for anonymous users or untrusted
documents. No user accounts, storage, OCR or cloud model calls are included.

## Quick start

Requires Python 3.10+. The structured comparison uses only the standard library. The optional experimental ruled-PDF adapter uses pdfplumber.

```sh
python -m pip install -r requirements.txt
python extract_table.py examples/synthetic-table.pdf --page 1 > before.json
python extract_table.py examples/changed-table-swapped.pdf --page 1 > after.json
python table_gate.py before.json after.json
python -m unittest -v
```

Compare exits **0 unchanged**, **1 changes**, or **2 review needed**. PDF extraction exits **0** and emits JSON for one suitable table, or exits **2** without emitting a table. Check each extraction's exit code before comparison. If a page contains multiple ruled tables, inspect the page and use `--table N` (one-based, top to bottom then left to right). Do not assume that table N identifies the same table in two documents.

### Structured input

You can also pass individual serialized Docling TableItem objects with `data.table_cells` directly to `table_gate.py`. Do not use `data.grid`: it can expand merged cells, fill missing positions with empty objects, and overwrite overlaps. There is no need to install a model for this step.

### What was verified

- Automatic ruled-table detection recovers all six text cells from the synthetic original without supplied rectangles.
- Separate altered PDF: the Cost and Revenue amounts are physically swapped in the PDF; both changes are detected. A separately rendered reordering/reformatting produces no changes.
- Merged and unruled synthetic tables, a missing page, and multiple unselected tables require review.
- **16 automated tests pass**, covering both CLI entry points and the structured gate.
- The older `before.json`, `after-swap.json`, and `ambiguous-overlap.json` are hand-controlled raw-schema fixtures, not model results. The older PDFium rectangle control uses known regions, not detection. The `ruled-*.json` files are actual pdfplumber outputs and comparison reports.

### Scope

This is a local MVP for a **single-page, digitally generated, explicitly ruled financial table**, not a production PDF parser or OCR tool. The first column must hold unique row labels. The first row must contain a single level of unique column headings. Body cells use plain or common US-style decimal amounts, or are explicitly blank. Unsupported amounts, merged grid/headers, and ambiguous row/header mappings need review. No claims about outside PDFs, OCR, recall, or extraction error rates. Do not treat an unchanged result as proof that values in the source are correct. Use trusted local PDFs for this engineering demo; a file size limit does not sandbox a PDF parser.

Use `python generate_ruled_examples.py` to regenerate the five synthetic variants. `examples/synthetic-table.pdf` is the original controlled fixture bundled with the baseline.

## Native Docling verification

On Linux x86-64 with Python 3.12.16, Docling **2.158.0** (Docling Core 2.110.0, Docling Parse 7.29.1, IBM Models 4.0.5) and CPU PyTorch **2.7.1+cpu** completed three actual offline conversions with Heron layout and FAST TableFormer, OCR disabled. The known original was extracted correctly, the two swaps were flagged, and the moved/reformatted/reordered table was unchanged. Unmodified raw table cells with provenance and the resulting comparison are in `evidence/native/`. This is a synthetic smoke check, not a corpus accuracy estimate.

For the same tested Python/Linux configuration, use a fresh environment and the CPU index:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple torch==2.7.1+cpu torchvision==0.22.1+cpu
python -m pip install -r requirements-native-tested.txt
HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_XET=1 python fetch_native_models.py models
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python verify_native_docling.py --artifacts models --out local-native-run
```

The fetch retrieves two public pinned model snapshots (about 303 MiB total), limited to the required files, verifying both weight hashes. No model or dependencies are bundled. The native verifier expects a **new** output directory. See [Docling's PDF pipeline options](https://docling-project.github.io/docling/reference/pipeline_options/) for the underlying model architecture and configuration. The unruled and malformed cases above test the lightweight adapter, not native Docling coverage.
