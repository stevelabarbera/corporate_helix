#!/usr/bin/env python3
"""Export already-installed spaCy English model for an offline evaluation workspace.

Only exports the trained *model package*, never user corpora or secrets.
Example:
 python3 code/eval/export_spacy_model_bundle.py --out /tmp/helix_spacy_model.zip
"""
import argparse
import importlib.util
from pathlib import Path
import sys
import zipfile


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", default="en_core_web_sm")
    p.add_argument("--out", default="helix_spacy_model.zip")
    args = p.parse_args()
    spec = importlib.util.find_spec(args.model)
    if spec is None or not spec.submodule_search_locations:
        raise SystemExit(f"Model {args.model!r} is not installed")
    package = Path(next(iter(spec.submodule_search_locations)))
    dst = Path(args.out).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for file in package.rglob("*"):
            if file.is_file() and not file.is_symlink():
                archive.write(file, arcname=str(Path(args.model) / file.relative_to(package)))
                count += 1
    print(f"Saved {count} spaCy model files to {dst}")
    print("Model files only; no corpus files or user-specific data included.")


if __name__ == "__main__":
    main()
