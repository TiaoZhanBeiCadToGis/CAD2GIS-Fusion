"""Resolve reviewed drawing overlays by immutable content, never filename/country."""
from pathlib import Path
import copy
import hashlib
import json

from .config import CONFIG_DIR, _deep_merge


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
    # Revoke old facts even when a caller passes a previously effective config.
    effective = config.profile_base()
    baseline = copy.deepcopy(effective._raw)
    match = None
    if not effective.get("semantic_profile_source") and effective.get("reviewed_drawing_autoload", True):
        match = drawing_profile(input_path, getattr(effective, "_config_dir", None))
        if match:
            effective.apply_semantic_profile(match["path"])
            effective._raw["reviewed_drawing_match"] = {k: v for k, v in match.items() if k != "path"}
    if effective.get("semantic_profile_source") and not effective.get("semantic_profile_recipe"):
        match = match or drawing_profile(input_path, getattr(effective, "_config_dir", None))
        if not match or Path(match["path"]).resolve() != Path(effective.get("semantic_profile_source")).resolve():
            raise ValueError("Project facts require an exact source SHA256 binding; use a composition recipe")
        if effective.get("reviewed_drawing_autoload", True):
            effective._raw = _deep_merge(effective._raw, effective.get("semantic_profile_pending") or {})
    effective._profile_base_raw = baseline
    return effective
