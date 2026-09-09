"""Check staged release files without importing the GIS runtime."""
from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def is_forbidden_generated_path(name: str) -> bool:
    generated_roots = (
        "project/data/temp/",
        "project/data/archive/",
        "web/dist/",
        "web/node_modules/",
        "project/dist/",
    )
    if name.startswith(generated_roots):
        return True
    output_root = "project/data/output/"
    if not name.startswith(output_root):
        return False
    if name == output_root + ".gitkeep":
        return False
    if name.startswith(output_root + "design_inputs/"):
        return False
    final_root = output_root + "final/"
    if name.startswith(final_root):
        relative = "/" + name[len(final_root) :].strip("/") + "/"
        return "/design/" in relative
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
    package = ROOT / "releases/FiberWeave-QGIS.zip"
    if not package.exists():
        errors.append("Current installable plugin ZIP is missing")
    else:
        with zipfile.ZipFile(package) as archive:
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
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        checksum = ROOT / "releases/SHA256SUMS.txt"
        if not checksum.exists() or checksum.read_text().split()[0] != digest:
            errors.append("Release checksum mismatch")
    print(json.dumps({"branch": git("branch", "--show-current").decode().strip(),
                      "files": len(paths), "tree_mb": round(total / 1024**2, 2),
                      "largest": [{"file": n, "mb": round(s / 1024**2, 2)} for s, n in sorted(largest, reverse=True)[:5]],
                      "errors": errors}, ensure_ascii=False, indent=2))
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
