"""Build the current website and QGIS distribution packages."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
WEB_FOLDERS = (
    "web/dist", "project/cad2gis", "project/config", "project/services",
    "project/scripts", "project/data/cad_input", "project/data/reference", "project/docs/evidence",
)
WEB_FILES = (
    "Start-FiberWeave.cmd", "Start-FiberWeave.ps1", "web/open-fiberweave.ps1",
    "web/start-web.ps1", "web/package.json", "project/requirements.txt", "project/requirements-mcp.txt",
    "project/.env.example", "project/docs/MCP_LOCAL_GUIDE.md",
    "project/docs/RELEASE.md",
    "project/docs/EVIDENCE_WORKFLOW.md",
    "project/docs/WORKFLOW.md",
    "project/docs/ONLINE_AGENT.md",
    "project/docs/USER_GUIDE.md", "project/docs/PROFILE_RULES.md",
)


def web_members(root: Path = ROOT):
    catalog = json.loads((root / 'project/config/deliverable_gallery.json').read_text(encoding='utf-8'))
    current_ids = {item['id'] for item in catalog['items']}
    paths = [root / name for name in WEB_FILES]
    paths += [p for name in WEB_FOLDERS for p in (root / name).rglob("*") if p.is_file()]
    for path in sorted(set(paths)):
        relative = path.relative_to(root).as_posix()
        if relative.startswith('project/data/gallery/') and path.relative_to(root/'project/data/gallery').parts[0] not in current_ids:
            continue
        if relative.startswith('web/dist/media/gallery/') and path.name != 'catalog.json' and path.stem not in current_ids:
            continue
        if relative.startswith('project/data/cad_input/'):
            sample_path = path.relative_to(root/'project/data/cad_input')
            if path.suffix.lower() == '.dwg':
                continue  # The complete original is already in each View delivery ZIP.
            if sample_path.parts[0] in {'runs','deliveries','inspection','references','splits'}:
                continue
            if sample_path.name in {'current.json','index.html'}:
                continue
        if "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo", ".log"}:
            continue
        if not path.is_file():
            raise FileNotFoundError(path)
        yield path, path.relative_to(root).as_posix()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-web-build", action="store_true", help="Package an already verified web/dist")
    parser.add_argument("--web-only", action="store_true", help="Reuse the current QGIS archive")
    args = parser.parse_args()
    if not args.skip_web_build:
        if (ROOT / 'project/data/cad_input/current.json').is_file():
            subprocess.run([sys.executable, str(ROOT / 'project/scripts/build_deliverable_gallery.py')], check=True)
        pnpm = shutil.which("pnpm.cmd") or shutil.which("pnpm")
        if not pnpm:
            raise RuntimeError("Install Node.js and pnpm to build releases")
        subprocess.run([pnpm, "--dir", str(ROOT / "web"), "build"], check=True)
    if not (ROOT / "web/dist/index.html").is_file():
        raise RuntimeError("Build web/dist before packaging")
    release = ROOT / "releases"
    release.mkdir(exist_ok=True)
    plugin_archive = release / "FiberWeave-QGIS.zip"
    if args.web_only:
        if not plugin_archive.is_file():
            raise FileNotFoundError(plugin_archive)
    else:
        env = dict(os.environ, PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""))
        subprocess.run([
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            str(ROOT / "project/scripts/build_qgis_plugin.ps1"),
            "-PythonExecutable", sys.executable,
        ], env=env, check=True)
        plugin_temporary = release / "FiberWeave-QGIS.tmp"
        shutil.copyfile(ROOT / "project/dist/qgis-plugin/FiberWeave-QGIS.zip", plugin_temporary)
        plugin_temporary.replace(plugin_archive)
    web_version = json.loads((ROOT / "web/package.json").read_text(encoding="utf-8"))["version"]
    archive_path = release / "FiberWeave-Web.zip"
    temporary = archive_path.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, name in web_members():
            archive.write(path, "FiberWeave/" + name)
        archive.writestr("FiberWeave/README.md", (
            f"# FiberWeave 网站 {web_version}\n\n"
            "Windows x64 完整解压到可写目录，双击 Start-FiberWeave.cmd。\n"
            "首次启动会按需下载校验 Python、创建 .venv 并联网安装依赖；之后双击打开。无需 Node.js。\n"
            "DWG 需 ODA，完整 QGIS 工程需 QGIS。Agent 由部署方连接在线服务，使用者无需安装模型。\n"
            "网页右上角 Agent settings 可填写 API、选择模型并测试连接，也提供部署配置说明。\n"
            "操作步骤见 project/docs/USER_GUIDE.md。\n"
        ).encode("utf-8"))
    temporary.replace(archive_path)
    sums = []
    for name in ("FiberWeave-QGIS.zip", "FiberWeave-Web.zip"):
        path = release / name
        sums.append(hashlib.sha256(path.read_bytes()).hexdigest() + "  " + name)
        print(f"{name}: {path.stat().st_size / 1024**2:.2f} MiB")
    (release / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
