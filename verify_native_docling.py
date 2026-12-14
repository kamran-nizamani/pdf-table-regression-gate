"""Optional separate CPU-only Docling integration check, with preloaded weights."""
from argparse import ArgumentParser
from importlib.metadata import version
import json
from pathlib import Path

from table_gate import compare, index_table


def run(artifacts_path, output):
    import torch
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import ConversionStatus, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    torch.set_num_threads(2)
    opt = PdfPipelineOptions(
        artifacts_path=artifacts_path, do_ocr=False, do_table_structure=True,
        enable_remote_services=False,
        accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=2),
    )
    opt.table_structure_options.mode = TableFormerMode.FAST
    opt.table_structure_options.do_cell_matching = True
    converter = DocumentConverter(allowed_formats=[InputFormat.PDF], format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=opt),
    })
    examples = Path(__file__).resolve().parent / "examples"
    output.mkdir(parents=True, exist_ok=False)
    tables = {}
    for case in ("synthetic-table", "changed-table-swapped", "same-table-reformatted"):
        result = converter.convert(examples / (case + ".pdf"), max_num_pages=1,
                                   max_file_size=20_000_000)
        found = [table.model_dump(mode="json", exclude={"data": {"grid"}})
                 for table in result.document.tables]
        (output / (case + ".native-tables.json")).write_text(
            json.dumps({"conversion_status": str(result.status), "tables": found},
                       ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if result.status != ConversionStatus.SUCCESS or len(found) != 1:
            raise ValueError(f"{case}: {result.status=}, found {len(found)} tables, expected one")
        tables[case] = found[0]
    # Compare to an independently defined expected baseline before measuring changes.
    expected = json.loads((examples / "before.json").read_text(encoding="utf-8"))
    baseline = compare(expected, tables["synthetic-table"])
    if baseline["status"] != "unchanged" or len(index_table(tables["synthetic-table"])) != 2:
        raise ValueError(f"Native extraction did not match the known original: {baseline}")
    changed = compare(tables["synthetic-table"], tables["changed-table-swapped"])
    benign = compare(tables["synthetic-table"], tables["same-table-reformatted"])
    results = {"docling": version("docling"), "docling-core": version("docling-core"),
               "docling-ibm-models": version("docling-ibm-models"), "torch": torch.__version__,
               "mode": "CPU / FAST / OCR disabled", "changed": changed, "benign": benign}
    (output / "native-comparison.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    expected_swaps = [("cost", "(400)", "1,200"), ("revenue", "1,200", "(400)")]
    if (changed["status"] != "changed" or
            [(c["row"], c["before"]["text"], c["after"]["text"])
             for c in changed["changes"]] != expected_swaps):
        raise ValueError(f"Unexpected swap result: {changed}")
    if benign["status"] != "unchanged":
        raise ValueError(f"Unexpected difference in benign control: {benign}")
    print("Native Docling: correct baseline; detected exactly two value swaps; benign control unchanged.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True, help="local model directory")
    parser.add_argument("--out", type=Path, required=True, help="new evidence directory")
    args = parser.parse_args()
    if not args.artifacts.is_dir():
        parser.error("artifacts must be an existing local directory")
    run(args.artifacts.resolve(), args.out.resolve())
