"""Check staged release files without importing the GIS runtime."""
from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_release import web_members

ROOT = Path(__file__).resolve().parents[2]

PLUGIN_TOPOLOGY_MEMBERS = {
    "tracenet_cad2gis/engine/qgis_plugin/cad2gis_design/fibre_dock.py": "fibre_dock.py",
    "tracenet_cad2gis/engine/qgis_plugin/cad2gis_design/fibre_adapter.py": "fibre_adapter.py",
    "tracenet_cad2gis/engine/cad2gis/fibre_topology/__init__.py": "shared topology package",
}


def release_capability_errors(plugin_package: Path, web_package: Path) -> list[str]:
    """Return stable release-gate errors for the topology review capability."""
    errors: list[str] = []
    try:
        with zipfile.ZipFile(plugin_package) as archive:
            names = set(archive.namelist())
            for member, label in PLUGIN_TOPOLOGY_MEMBERS.items():
                if member not in names:
                    errors.append(f"Plugin topology capability missing: {label}")
    except (FileNotFoundError, zipfile.BadZipFile):
        errors.append("Plugin topology capability cannot be inspected")

    try:
        with zipfile.ZipFile(web_package) as archive:
            javascript = b"\n".join(
                archive.read(name)
                for name in archive.namelist()
                if name.startswith("FiberWeave/web/dist/") and name.endswith(".js")
            )
            if b"/topology/" not in javascript:
                errors.append("Website topology route is missing from the production build")
            if b"topology-project-wizard" not in javascript:
                errors.append("Website topology project wizard is missing from the production build")
    except (FileNotFoundError, zipfile.BadZipFile):
        errors.append("Website topology capability cannot be inspected")
    return errors


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def is_forbidden_generated_path(name: str) -> bool:
    generated_roots = (
        "project/data/temp/",
        "project/data/archive/",
        "web/dist/",
        "web/node_modules/",
        "project/dist/",
        "deliverables/",
        ".wpp_backup/",
        "skills/",
    )
    if name.startswith(generated_roots):
        return True
    output_root = "project/data/output/"
    if not name.startswith(output_root):
        return False
    if name == output_root + ".gitkeep":
        return False
    final_root = output_root + "final/"
    if name.startswith(final_root):
        relative = "/" + name[len(final_root) :].strip("/") + "/"
        return "/design/" in relative or "/review/runs/" in relative or relative.endswith("/review/current.json/")
    return True


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    paths = [p for p in git("ls-files", "-z").decode().split("\0") if p]
    errors = []
    total = 0
    largest = []
    secret = os.environ.get("OPENAI_API_KEY", "").encode()
    text_ext = {".py", ".js", ".jsx", ".json", ".yaml", ".yml", ".md", ".ps1", ".html", ".css", ".txt", ".jsonl"}
    for name in paths:
        data = git("show", ":" + name)
        total += len(data)
        largest.append((len(data), name))
        p = Path(name)
        if is_forbidden_generated_path(name) or (
            p.name.startswith(".env") and p.name != ".env.example"
        ):
            errors.append(f"Generated content or credentials: {name}")
        if len(data) >= 100 * 1024 * 1024:
            errors.append(f"GitHub file size limit: {name}")
        if p.suffix in text_ext or p.name.startswith(".env"):
            if secret and len(secret) >= 12 and secret in data:
                errors.append(f"Configured API secret found: {name}")
            if re.search(rb"sk-[A-Za-z0-9_-]{24,}", data):
                errors.append(f"Possible API secret: {name}")
            if re.search(rb"^(?:<<<<<<< |=======\r?$|>>>>>>> )", data, re.M):
                errors.append(f"Unresolved conflict marker: {name}")
    check = subprocess.run(["git", "diff", "--cached", "--check"], cwd=ROOT, capture_output=True)
    if check.returncode:
        errors.append("Staged whitespace/conflict check failed; run git diff --cached --check")
    staged = set(paths)
    # Newly integrated modules must actually be present in the pending commit.
    for folder in ("project/cad2gis", "project/config", "project/services", "project/qgis_plugin", "web/src"):
        for source in (ROOT / folder).rglob("*"):
            if source.is_file() and "__pycache__" not in source.parts and source.suffix not in {".pyc", ".pyo"}:
                name = source.relative_to(ROOT).as_posix()
                if name not in staged:
                    errors.append(f"Source missing from Git index: {name}")
    package = ROOT / "releases/FiberWeave-QGIS.zip"
    if not package.exists():
        errors.append("Current installable plugin ZIP is missing")
    else:
        with zipfile.ZipFile(package) as archive:
            for source in (ROOT / "project/qgis_plugin/tracenet_cad2gis").rglob("*"):
                if source.is_file() and "__pycache__" not in source.parts and source.suffix not in {".pyc", ".pyo"}:
                    member = "tracenet_cad2gis/" + source.relative_to(ROOT / "project/qgis_plugin/tracenet_cad2gis").as_posix()
                    # The packager includes the upstream redistribution notice
                    # in place of the source-tree license pointer.
                    expected_source = ROOT / "project/lib/cad_to_gis_convert/LICENSE" if source.name == "LICENSE" else source
                    if member not in archive.namelist() or archive.read(member).replace(b"\r\n", b"\n") != expected_source.read_bytes().replace(b"\r\n", b"\n"):
                        errors.append(f"Plugin host mismatch: {source.relative_to(ROOT)}")
            for folder in ("cad2gis", "config", "services"):
                for source in (ROOT / "project" / folder).rglob("*"):
                    if source.is_file() and "__pycache__" not in source.parts and source.suffix not in {".pyc", ".pyo"}:
                        member = "tracenet_cad2gis/engine/" + source.relative_to(ROOT / "project").as_posix()
                        expected = source.read_bytes()
                        actual = archive.read(member) if member in archive.namelist() else None
                        if actual is not None and source.suffix in text_ext:
                            actual = actual.replace(b"\r\n", b"\n")
                            expected = expected.replace(b"\r\n", b"\n")
                        if actual != expected:
                            errors.append(f"Plugin core mismatch: {source.relative_to(ROOT)}")
    web_package = ROOT / "releases/FiberWeave-Web.zip"
    if not web_package.is_file():
        errors.append("Current website ZIP is missing")
    else:
        with zipfile.ZipFile(web_package) as archive:
            names = set(archive.namelist())
            for source, relative in web_members(ROOT):
                name = "FiberWeave/" + relative
                if name not in names or archive.read(name) != source.read_bytes():
                    errors.append(f"Website package mismatch: {relative}")
    if package.is_file() and web_package.is_file():
        errors.extend(release_capability_errors(package, web_package))
    checksum = ROOT / "releases/SHA256SUMS.txt"
    checksums = dict(line.split(None, 1)[::-1] for line in checksum.read_text().splitlines() if line.strip()) if checksum.is_file() else {}
    for name in ("FiberWeave-QGIS.zip", "FiberWeave-Web.zip"):
        path = ROOT / "releases" / name
        if not path.is_file() or checksums.get(name) != hashlib.sha256(path.read_bytes()).hexdigest():
            errors.append(f"Release checksum mismatch: {name}")
    print(json.dumps({"branch": git("branch", "--show-current").decode().strip(),
                      "files": len(paths), "tree_mb": round(total / 1024**2, 2),
                      "largest": [{"file": n, "mb": round(s / 1024**2, 2)} for s, n in sorted(largest, reverse=True)[:5]],
                      "errors": errors}, ensure_ascii=False, indent=2))
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
