"""Fetch only the five tested files from pinned, public Docling model revisions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest
from pathlib import Path

ARTIFACTS = {
    "docling-project/docling-layout-heron": (
        "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8",
        ("config.json", "preprocessor_config.json", "model.safetensors"),
        "00333a43451945aaf89db8ca9c0a17e75d1537c17db60fdb91aa95f4c7929e0c",
    ),
    "docling-project/docling-models": (
        "fc0f2d45e2218ea24bce5045f58a389aed16dc23",
        ("model_artifacts/tableformer/fast/tm_config.json",
         "model_artifacts/tableformer/fast/tableformer_fast.safetensors"),
        "3119563aab5a7c96fda4d621119b63fd8806272b86c30936d15507616422f718",
    ),
}


def fetch(dest, repo, local_only=False):
    from huggingface_hub import snapshot_download

    rev, paths, expected_hash = ARTIFACTS[repo]
    local = dest / repo.replace("/", "--")
    snapshot_download(repo_id=repo, revision=rev, allow_patterns=list(paths),
                      local_dir=local, max_workers=2, token=False, local_files_only=local_only)
    for file_name in paths:
        if not (local / file_name).is_file():
            raise FileNotFoundError(local / file_name)
    with (local / paths[-1]).open("rb") as stream:
        actual = file_digest(stream, "sha256").hexdigest()
    if actual != expected_hash:
        raise ValueError(f"Invalid weight hash for {repo}@{rev}")
    print(f"Verified fetched weights: {repo}@{rev}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--local-only", action="store_true", help="verify existing offline cache only")
    args = parser.parse_args()
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda name: fetch(args.destination.resolve(), name, args.local_only), ARTIFACTS))
