"""Carry product settings forward after a staged, reversible plugin install."""
import json
import re
from pathlib import Path


def migrate_settings(settings=None):
    receipt = Path(__file__).with_name("installation.json")
    if not receipt.is_file():
        return False
    try:
        data = json.loads(receipt.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return False
    digest = data.get("package_sha256", "")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        return False
    if settings is None:
        from qgis.core import QgsSettings
        settings = QgsSettings()
    marker = "FiberWeave/migrations/" + digest
    if settings.value(marker, False, type=bool):
        return False
    for prefix in data.get("previous_settings_prefixes", []):
        if not isinstance(prefix, str) or not prefix.endswith("/CAD2GIS"):
            continue
        for key in settings.allKeys():
            if key.startswith(prefix + "/"):
                target = "FiberWeave/CAD2GIS/" + key[len(prefix) + 1:]
                if not settings.contains(target):
                    settings.setValue(target, settings.value(key))
    for name in data.get("previous_modules", []):
        if isinstance(name, str) and name != "fiberweave" and re.fullmatch(r"[A-Za-z_]\w*", name):
            settings.setValue("PythonPlugins/" + name, False)
    settings.setValue(marker, True)
    settings.sync()
    return True
