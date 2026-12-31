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

## Quick start

Requires Python 3.10+. The structured comparison uses only the standard library. The optional experimental ruled-PDF adapter uses pdfplumber.

```sh
python -m pip install -r requirements.txt
python extract_table.py examples/synthetic-table.pdf --page 1 > before.json
python extract_table.py examples/changed-table-swapped.pdf --page 1 > after.json
python table_gate.py before.json after.json
python -m unittest -v
```

Compare exits **0 unchanged**, **1 changes**, or **2 review needed**. Duplicate JSON field names, non-finite JSON numbers and unpaired Unicode surrogate strings or keys are rejected before comparison, including in evidence metadata. Valid supplementary Unicode characters, including correctly paired JSON escapes, remain supported. PDF extraction exits **0** and emits JSON for one suitable table, or exits **2** without emitting a table. Check each extraction's exit code before comparison. If a page contains multiple ruled tables, inspect the page and use `--table N` (one-based, top to bottom then left to right). Do not assume that table N identifies the same table in two documents. The selected ruled grid must fit inside both the PDF media and crop boxes; extraction rejects grids clipped by either visible page boundary instead of comparing hidden values. The extractor also rejects glyphs with exactly coincident bounding boxes whose midpoint is inside the selected grid, whether their text is identical or different; overprinting can visually show one glyph or superimposed distinct glyphs while extraction concatenates them. It also rejects strongly overlapping non-whitespace glyph boxes in the same cell when each box contains the other's center, including offset or differently sized overprints. Ordinary small overlaps from tight spacing are not alone a rejection; an explicit pair-check budget fails closed for dense overlapping text. It does not deduplicate by guessing or reject unrelated page text. A non-whitespace glyph box that overlaps the selected grid and crosses an internal cell line or outside grid edge also requires review, even if its midpoint falls outside the table. Boxes merely touching a line and wholly unrelated text are accepted. These conservative checks use extractor text-object geometry, not actual glyph outlines; they do not prove that every glyph is visible or correctly rendered. An added or removed row label or column heading with no observed value cells requires review: otherwise a numeric-only comparison would miss the changed axis. A real extracted blank remains distinct from an uncovered position. If a shared row/column position is uncovered in both inputs, the gate requires review even when all observed values match: two missing observations are not evidence of equality. When the comparison otherwise has sufficient coverage, a one-sided gap still appears as an added or removed observation. A change to the normalized first-column heading also requires review: it may change the metric, units or scale even when all observed numbers match. Equivalent casing, whitespace, canonical Unicode forms and fullwidth ASCII are accepted. Superscript and circled digits in labels remain distinct from ordinary digits (for example, `FY2025¹` is not `FY20251`); the gate does not infer their meaning.

### Structured input

You can also pass individual serialized Docling TableItem objects with `data.table_cells` directly to `table_gate.py`. Do not use `data.grid`: it can expand merged cells, fill missing positions with empty objects, and overwrite overlaps. If a raw cell includes `row_span` or `col_span`, it must be an integer matching its half-open offsets; contradictory metadata requires review (compact fixtures may omit those fields). Optional `column_header`, `row_header` and `row_section` flags must be actual JSON booleans when supplied; a row-section title requires review because the gate compares a flat, single-level row index. Missing flags retain their previous defaults. This follows the [Docling TableCell representation](https://docling-project.github.io/docling/reference/docling_document/) and guards against the ambiguity described in [docling-core #1180](https://github.com/docling-project/docling-core/issues/1180). It does not patch upstream Docling or establish that the native extractor produced inconsistent cells. There is no need to install a model for this step.

### What was verified

- Automatic ruled-table detection recovers all six text cells from the synthetic original without supplied rectangles.
- Separate altered PDF: the Cost and Revenue amounts are physically swapped in the PDF; both changes are detected. A separately rendered reordering/reformatting produces no changes.
- Three-column synthetic budget PDFs preserve the same bag of numbers while moving two amounts and an explicit blank across Minimum/Typical/Maximum headings. The real ruled extraction and comparison CLIs flag three changed associations; reordering and equivalent formatting pass, as does comparing the same shifted PDF with itself. The latter establishes agreement between extracts, not correctness against the original.
- Merged and unruled synthetic tables, a missing page, and multiple unselected tables require review. Synthetic media/crop-clipped grids also need review; grids exactly on the visible box boundary remain supported.
- Synthetic overprinted text rendered as `123` but formerly extracted as `112233`, falsely comparing unchanged with a visibly different plain value. Exact duplicate glyphs in the selected table now require review. Distinct coincident digit glyphs (e.g., a superimposed 1 and 2 incorrectly extracted as the ordinary amount 12) also require review. Near-overprinted digits with mutual center containment (including different sizes) also require review. Separate repeated digits, ordinary tight spacing, and unrelated overprints remain supported; other partial overlaps and actual glyph visibility are outside the check.
- **51 automated tests**, covering both CLI entry points, the structured gate and the fixed Flask demo. The CI workflow runs this suite on Python 3.10 and 3.12.
- The older `before.json`, `after-swap.json`, and `ambiguous-overlap.json` are hand-controlled raw-schema fixtures, not model results. The older PDFium rectangle control uses known regions, not detection. The `ruled-*.json` files are actual pdfplumber outputs and comparison reports.

### Scope

This is a local MVP for a **single-page, digitally generated, explicitly ruled financial table**, not a production PDF parser or OCR tool. The first column must hold unique row labels. The first row must contain a single level of unique column headings. Body cells use plain or common US-style decimal amounts, or are explicitly blank. Unsupported amounts, merged grid/headers, header-marked numeric body cells, and ambiguous row/header mappings need review. ASCII and equivalent fullwidth amount characters and the Unicode minus sign are accepted; superscript and circled digits are rejected for review rather than treated as amount digits (they may be footnote markers). No claims about outside PDFs, OCR, recall, or extraction error rates. Do not treat an unchanged result as proof that values in the source are correct. Use trusted local PDFs for this engineering demo; a file size limit does not sandbox a PDF parser.

A motivating real-world example is [MinerU #5952](https://github.com/opendatalab/MinerU/issues/5952), which reports correct recognized values allocated to incorrect column headings. That reported datasheet has merged cells and grouped rows beyond this gate’s flat-table scope. The synthetic budget regression is not a reproduction of MinerU, does not validate its output format, and provides no upstream fix or native-model result.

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
