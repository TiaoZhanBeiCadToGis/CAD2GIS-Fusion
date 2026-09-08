"""Resolve reviewed drawing overlays by immutable content, never filename/country."""
from pathlib import Path
import copy
import hashlib
import json

from .config import CONFIG_DIR


def drawing_profile(input_path, config_dir=None):
    root = Path(config_dir or CONFIG_DIR)
    registry = root / "reviewed_drawings.json"
    if not registry.is_file() or not Path(input_path).is_file():
        return None
    digest = hashlib.sha256(Path(input_path).read_bytes()).hexdigest().upper()
    for entry in json.loads(registry.read_text(encoding="utf-8"))["drawings"]:
        if entry["sha256"].upper() == digest:
            profile = (root / entry["profile"]).resolve()
            profile.relative_to(root.resolve())
            if not profile.is_file():
                raise ValueError(f"已审核图纸规则缺失: {entry['profile']}")
            return {**entry, "path": str(profile), "match": "exact_source_sha256"}
    return None


def resolve_config(config, input_path):
    # Clone before each drawing: a reusable/batch pipeline must not leak overlays.
    effective = copy.deepcopy(config)
    if config.get("semantic_profile_source") or not config.get("reviewed_drawing_autoload", True):
        return effective
    match = drawing_profile(input_path, getattr(config, "_config_dir", None))
    if match:
        effective.apply_semantic_profile(match["path"])
        effective._raw["reviewed_drawing_match"] = {k: v for k, v in match.items() if k != "path"}
    return effective
