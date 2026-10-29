"""Publish portable View snapshots from the validated current corpus."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project"))
from cad2gis import deliverable_gallery as gallery


def main():
    current = ROOT / "project/data/cad_input/current.json"
    if not current.is_file():
        raise RuntimeError("Publish a current corpus before refreshing View")
    catalog = gallery.current_catalog(current)
    data = ROOT / "project/data/gallery"
    media = ROOT / "web/public/media/gallery"
    data.mkdir(parents=True, exist_ok=True)
    media.mkdir(parents=True, exist_ok=True)
    public = []
    for live in catalog["items"]:
        source = gallery.project_path(live).parent
        shutil.copyfile(source / "qgis-preview.png", media / (live["id"] + ".png"))
        package = media / (live["id"] + ".zip")
        with zipfile.ZipFile(package.with_suffix(".tmp"), "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    if not path.resolve().is_relative_to(source.resolve()) or path.is_symlink():
                        raise ValueError("External delivery dependency")
                    archive.write(path, live["id"] + "/" + path.relative_to(source).as_posix())
        package.with_suffix(".tmp").replace(package)
        item = {key: value for key, value in live.items() if key != "corpus_id"}
        item.update(project_path=f"data/gallery/{live['id']}/{live['revision']}/FiberWeave.qgz",
                    drawing_id=live['corpus_id'],
                    package_bytes=package.stat().st_size,
                    package_sha256=hashlib.sha256(package.read_bytes()).hexdigest())
        public.append(gallery.public_item(item))
        live.clear()
        live.update(item)
    text = json.dumps(catalog, ensure_ascii=False, indent=2) + "\n"
    (ROOT / "project/config/deliverable_gallery.json").write_text(text, encoding="utf-8")
    (media / "catalog.json").write_text(json.dumps({**catalog, "items": public}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Published {len(public)} current View projects")


if __name__ == "__main__":
    main()
