"""Fail on machine-fixed drive paths in shipped source/config and entry docs."""
import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = ("project/cad2gis", "project/services", "project/scripts", "project/config", "project/qgis_plugin", "web/src")
ENTRY_DOCS = ("README.md", "web/README.md", "web/start-web.ps1", "project/docs/progress/RUNBOOK.md", "project/qgis_plugin/tracenet_cad2gis/README.md")


def audit(root=ROOT):
    pattern = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]")
    files = [p for folder in FOLDERS for p in (root / folder).rglob("*")
             if p.is_file() and p.suffix in {".py", ".ps1", ".yaml", ".json", ".jsx", ".js"} and "__pycache__" not in p.parts]
    files += [root / name for name in ENTRY_DOCS if (root / name).is_file()]
    hits = []
    for path in files:
        for line, text in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if pattern.search(text):
                hits.append({"file": path.relative_to(root).as_posix(), "line": line, "text": text})
    return {"checked_files": len(files), "hits": hits,
            "scope": "shipped implementation/configuration and current entry documentation; excludes vendor dependencies, historical audit records and generated machine-local logs"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = audit()
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)
    raise SystemExit(bool(result["hits"]))
