"""Bind template variables from this drawing's explicit block attributes.

No filename, nearby free text, numeric resemblance or previous-run value is
an identity declaration. Conflicting declarations fail closed with provenance.
"""
from collections import defaultdict
import re


def extract_source_variables(primitives):
    scalars = defaultdict(list)
    bindings = defaultdict(list)
    invalid = []
    token = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
    for item in primitives:
        # Only explicit attribute declarations; a similar title is insufficient.
        if item.entity_type != "INSERT":
            continue
        # input_parser preserves CAD attribute tags under the att_ namespace.
        attrs = {str(k).upper().removeprefix("ATT_"): str(v).strip()
                 for k, v in (item.block_attrs or {}).items()}
        scope = attrs.get("EVIDENCE_SCOPE", "").upper()
        if scope not in {"PROJECT", "ROOT_BINDING"}:
            continue
        ref = {"handle": str(item.handle), "layer": str(item.layer), "source": "CAD_BLOCK_ATTRIBUTE"}
        if scope == "PROJECT":
            for key in ("PROJECT_CODE", "REGION_CODE"):
                if key in attrs:
                    row = {**ref, "tag": key, "value": attrs[key]}
                    if token.fullmatch(attrs[key]):
                        scalars[key.lower()].append(row)
                    else:
                        invalid.append(row)
                        scalars[key.lower()].append({**row, "invalid": True})
        if scope == "ROOT_BINDING" and attrs.get("TREE_ROOT") and attrs.get("ROOT_CODE"):
            root, code = attrs["TREE_ROOT"], attrs["ROOT_CODE"]
            row = {**ref, "tag": "TREE_ROOT+ROOT_CODE", "value": code, "tree_root": root}
            if token.fullmatch(root) and token.fullmatch(code):
                bindings[root].append(row)
            else:
                invalid.append(row)
                bindings[root].append({**row, "invalid": True})
    def resolve(rows):
        values = sorted({row["value"] for row in rows})
        accepted = len(values) == 1 and not any(row.get("invalid") for row in rows)
        return {"status": "ACCEPTED" if accepted else "CONFLICT",
                "value": values[0] if accepted else None,
                "evidence": sorted(rows, key=lambda r: (r["handle"], r["value"]))}
    variables = {key: resolve(rows) for key, rows in sorted(scalars.items())}
    roots = {key: resolve(rows) for key, rows in sorted(bindings.items())}
    # One explicit device cannot silently become two unrelated tree roots.
    owners = defaultdict(list)
    for key, record in roots.items():
        if record["status"] == "ACCEPTED":
            owners[record["value"]].append(key)
    for keys in owners.values():
        if len(keys) > 1:
            for key in keys:
                roots[key].update(status="CONFLICT", value=None)
    return {"variables": variables, "root_bindings": roots, "invalid": invalid}


def bind_source_variables(raw, selected_family, trace):
    """Apply source-owned values last; conflicts block the corresponding facts."""
    if not selected_family:
        return
    delivery = raw.setdefault("telecom_delivery", {})
    records = trace["variables"]
    targets = {
        "project_code": ("cable_delivery", "infrastructure_delivery") if selected_family == "homepass_fat" else ("rooted_delivery",),
    }
    for key, record in records.items():
        value = record["value"]
        if key == "region_code":
            delivery[key] = value or ""
        else:
            for section in targets.get(key, ()):
                delivery.setdefault(section, {})[key] = value or ""
        if selected_family == "homepass_fat" and key == "project_code":
            delivery["homepass_code_prefix"] = f"{value}-BAT" if value else ""
    if trace["root_bindings"] and selected_family == "homepass_fat":
        bindings = delivery.setdefault("cable_delivery", {}).setdefault("root_bindings", {})
        for key, record in trace["root_bindings"].items():
            bindings.pop(key, None)
            if record["status"] == "ACCEPTED":
                bindings[key] = record["value"]
