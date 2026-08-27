# -*- coding: utf-8 -*-
"""Auditable project parameters, stable CODE assignment and safe field fill.

The official field workbook defines the schema.  A project profile only
supplies confirmed project-specific values; it cannot create business objects
or turn Golden observations into universal defaults.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from pyproj import CRS, Transformer
from shapely.ops import transform

from .exceptions import ProjectProfileError
from .models import GISFeature
from .network_postprocessor import BUSINESS_LAYER_BY_CODE, BUSINESS_LAYERS


ALLOWED_STATUSES = {"CONFIRMED", "CONDITIONAL", "PENDING", "REJECTED"}
ALLOWED_SOURCES = {
    "SOURCE", "GEOMETRY", "TOPOLOGY", "PROJECT", "MANUAL",
    "EXTERNAL", "UNAVAILABLE",
}
PROFILE_SHEETS = {
    "01_项目参数": ("PARAMETER", "VALUE", "REQUIRED", "SOURCE", "STATUS", "NOTES"),
    "02_CODE规则": (
        "RULE_ID", "LAYER", "CONDITION_FIELD", "CONDITION_VALUE", "PREFIX",
        "PROJECT_SEGMENT", "SEQUENCE_WIDTH", "START_NUMBER", "TEMPLATE",
        "ENABLED", "STATUS", "SOURCE",
    ),
    "03_字段常量": (
        "RULE_ID", "LAYER", "FIELD", "VALUE", "CONDITION_FIELD",
        "CONDITION_VALUE", "STATUS", "SOURCE", "NOTES",
    ),
    "04_对象覆盖": (
        "SOURCE_HANDLE", "LAYER", "FIELD", "VALUE", "STATUS", "SOURCE", "NOTES",
    ),
    "05_值域映射": (
        "LAYER", "FIELD", "RAW_VALUE", "STANDARD_VALUE", "STATUS", "SOURCE", "NOTES",
    ),
}
OPTIONAL_PROFILE_SHEETS = {
    "13_对象分类覆盖": (
        "SOURCE_HANDLE", "CURRENT_LAYER", "TARGET_LAYER", "TARGET_TYPE",
        "STATUS", "SOURCE", "NOTES",
    ),
}
TEMPLATE_FIELDS = {"PREFIX", "PROJECT_CODE", "PROJECT_SEGMENT", "SEQ"}
CODE_VALUE_RE = re.compile(r"^[A-Za-z0-9]+(?:[-_/][A-Za-z0-9]+)*$")
STANDARD_CODE_BY_LAYER = {
    "IMB": "4101011",
    "SITE": "4102011",
    "BOITE": "4103011",
    "PTECH": "4104011",
    "CABLE": "4203011",
    "INFRASTRUCTURE": "4204011",
    "ZPM": "4304011",
    "ZNRO": "4305011",
}
GEOMETRY_FAMILIES_BY_LAYER = {
    "IMB": {"Point", "MultiPoint", "Polygon", "MultiPolygon"},
    "SITE": {"Point", "MultiPoint", "Polygon", "MultiPolygon"},
    "BOITE": {"Point", "MultiPoint", "Polygon", "MultiPolygon"},
    "PTECH": {"Point", "MultiPoint", "Polygon", "MultiPolygon"},
    "CABLE": {"LineString", "MultiLineString"},
    "INFRASTRUCTURE": {"LineString", "MultiLineString"},
    "ZPM": {"Polygon", "MultiPolygon"},
    "ZNRO": {"Polygon", "MultiPolygon"},
}


def _field_registry() -> Dict[str, Dict[str, List[str]]]:
    path = Path(__file__).resolve().parents[1] / "config" / "field_source_registry.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as ex:
        raise ProjectProfileError(f"字段来源规则不可用: {ex}") from ex
    return {key: value for key, value in data.items() if not key.startswith("_")}


def _ensure_field_source(layer: str, field_name: str, source: str) -> None:
    allowed = (_field_registry().get(layer) or {}).get(field_name)
    if not allowed:
        raise ProjectProfileError(f"{layer}.{field_name} 不在赛方字段模型中")
    if source not in allowed:
        raise ProjectProfileError(
            f"{layer}.{field_name} 不允许来源 {source}；允许值: {', '.join(allowed)}"
        )


@dataclass(frozen=True)
class CodeRule:
    rule_id: str
    layer: str
    condition_field: str
    condition_value: str
    prefix: str
    project_segment: str
    sequence_width: int
    start_number: int
    template: str


@dataclass(frozen=True)
class ConstantRule:
    rule_id: str
    layer: str
    field_name: str
    value: Any
    condition_field: str = ""
    condition_value: str = ""


@dataclass(frozen=True)
class OverrideRule:
    source_handle: str
    layer: str
    field_name: str
    value: Any


@dataclass(frozen=True)
class ValueMap:
    layer: str
    field_name: str
    raw_value: str
    standard_value: Any


@dataclass(frozen=True)
class ClassificationOverride:
    source_handle: str
    current_layer: str
    target_layer: str
    target_type: str
    source: str
    notes: str


@dataclass
class ProjectProfile:
    source_path: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    code_rules: List[CodeRule] = field(default_factory=list)
    constants: List[ConstantRule] = field(default_factory=list)
    overrides: List[OverrideRule] = field(default_factory=list)
    value_maps: List[ValueMap] = field(default_factory=list)
    classification_overrides: List[ClassificationOverride] = field(default_factory=list)
    ignored_rows: List[Dict[str, Any]] = field(default_factory=list)

    def resolved_dict(self) -> Dict[str, Any]:
        return {
            "source_path": self.source_path,
            "parameters": self.parameters,
            "code_rules": [asdict(item) for item in self.code_rules],
            "constants": [asdict(item) for item in self.constants],
            "overrides": [asdict(item) for item in self.overrides],
            "value_maps": [asdict(item) for item in self.value_maps],
            "classification_overrides": [asdict(item) for item in self.classification_overrides],
            "ignored_rows": self.ignored_rows,
        }


@dataclass(frozen=True)
class ManifestRecord:
    stable_key: str
    source_file: str
    layer: str
    source_handle: str
    code: str
    rule_id: str
    sequence: Optional[int]
    status: str = "FROZEN"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def resolve_delivery_basename(profile: ProjectProfile, input_path: str) -> str:
    """Choose a stable delivery filename from confirmed project evidence."""
    project_code = _text((profile.parameters or {}).get("PROJECT_CODE"))
    if not project_code:
        return Path(input_path).stem
    if re.search(r'[<>:"/\\|?*]', project_code) or project_code in {".", ".."}:
        raise ProjectProfileError(
            f"PROJECT_CODE={project_code!r} 不能安全用作交付文件名"
        )
    return project_code


def _truthy(value: Any) -> bool:
    return _text(value).upper() in {"1", "TRUE", "YES", "Y", "是", "启用"}


def _sheet_rows(ws, expected: Sequence[str]) -> List[Dict[str, Any]]:
    values = list(ws.iter_rows(values_only=True))
    if not values:
        raise ProjectProfileError(f"工作表 {ws.title} 为空")
    header = tuple(_text(value).upper() for value in values[0])
    expected_upper = tuple(value.upper() for value in expected)
    if header[:len(expected_upper)] != expected_upper:
        raise ProjectProfileError(
            f"工作表 {ws.title} 表头不匹配：应为 {', '.join(expected)}"
        )
    rows: List[Dict[str, Any]] = []
    for number, raw in enumerate(values[1:], start=2):
        row = {expected[index]: raw[index] if index < len(raw) else None
               for index in range(len(expected))}
        if any(_text(value) for value in row.values()):
            row["_row"] = number
            rows.append(row)
    return rows


def _status(row: Dict[str, Any], sheet: str) -> str:
    status = _text(row.get("STATUS")).upper()
    if status not in ALLOWED_STATUSES:
        raise ProjectProfileError(
            f"{sheet} 第 {row['_row']} 行 STATUS={status or '<空>'} 非法"
        )
    return status


def load_project_profile(path: str) -> ProjectProfile:
    """Load and validate the project profile workbook and optional extensions."""
    try:
        from openpyxl import load_workbook
    except ImportError as ex:  # pragma: no cover - dependency is explicit
        raise ProjectProfileError(f"读取项目模板需要 openpyxl: {ex}") from ex

    source = Path(path).resolve()
    if not source.is_file():
        raise ProjectProfileError(f"项目字段回填模板不存在: {source}")
    try:
        wb = load_workbook(source, read_only=True, data_only=True)
    except Exception as ex:
        raise ProjectProfileError(f"无法读取项目字段回填模板: {ex}") from ex
    missing = [name for name in PROFILE_SHEETS if name not in wb.sheetnames]
    if missing:
        raise ProjectProfileError(f"项目模板缺少工作表: {', '.join(missing)}")

    profile = ProjectProfile(source_path=str(source))
    seen_rule_ids: set[str] = set()

    rows = _sheet_rows(wb["01_项目参数"], PROFILE_SHEETS["01_项目参数"])
    for row in rows:
        status = _status(row, "01_项目参数")
        key = _text(row["PARAMETER"]).upper()
        if not key:
            raise ProjectProfileError(f"01_项目参数 第 {row['_row']} 行参数名为空")
        if status == "CONFIRMED":
            if key in profile.parameters:
                raise ProjectProfileError(f"项目参数重复: {key}")
            value = row["VALUE"]
            if _truthy(row["REQUIRED"]) and not _text(value):
                raise ProjectProfileError(f"必需项目参数 {key} 未填写")
            profile.parameters[key] = value
        else:
            profile.ignored_rows.append({"sheet": "01_项目参数", "row": row["_row"], "status": status})

    rows = _sheet_rows(wb["02_CODE规则"], PROFILE_SHEETS["02_CODE规则"])
    for row in rows:
        status = _status(row, "02_CODE规则")
        if status != "CONFIRMED" or not _truthy(row["ENABLED"]):
            profile.ignored_rows.append({"sheet": "02_CODE规则", "row": row["_row"], "status": status})
            continue
        rule_id = _text(row["RULE_ID"])
        layer = _text(row["LAYER"]).upper()
        if not rule_id or rule_id in seen_rule_ids:
            raise ProjectProfileError(f"CODE 规则编号为空或重复: {rule_id or '<空>'}")
        if layer not in BUSINESS_LAYERS:
            raise ProjectProfileError(f"CODE 规则 {rule_id} 图层非法: {layer}")
        template = _text(row["TEMPLATE"]) or "{PREFIX}-{PROJECT_SEGMENT}-{SEQ}"
        fields = set(re.findall(r"\{([A-Z_]+)\}", template))
        if fields - TEMPLATE_FIELDS:
            raise ProjectProfileError(f"CODE 规则 {rule_id} 含非法模板变量: {sorted(fields - TEMPLATE_FIELDS)}")
        width = int(row["SEQUENCE_WIDTH"] or 4)
        start = int(row["START_NUMBER"] or 1)
        if width < 1 or width > 12 or start < 0:
            raise ProjectProfileError(f"CODE 规则 {rule_id} 流水号设置非法")
        profile.code_rules.append(CodeRule(
            rule_id, layer, _text(row["CONDITION_FIELD"]).upper(),
            _text(row["CONDITION_VALUE"]), _text(row["PREFIX"]),
            _text(row["PROJECT_SEGMENT"]), width, start, template,
        ))
        seen_rule_ids.add(rule_id)

    rows = _sheet_rows(wb["03_字段常量"], PROFILE_SHEETS["03_字段常量"])
    for row in rows:
        status = _status(row, "03_字段常量")
        if status != "CONFIRMED":
            profile.ignored_rows.append({"sheet": "03_字段常量", "row": row["_row"], "status": status})
            continue
        rule_id = _text(row["RULE_ID"])
        layer = _text(row["LAYER"]).upper()
        field_name = _text(row["FIELD"]).upper()
        if not rule_id or rule_id in seen_rule_ids:
            raise ProjectProfileError(f"字段常量规则编号为空或重复: {rule_id or '<空>'}")
        if layer not in BUSINESS_LAYERS or not field_name:
            raise ProjectProfileError(f"字段常量规则 {rule_id} 图层或字段非法")
        _ensure_field_source(layer, field_name, "PROJECT")
        profile.constants.append(ConstantRule(
            rule_id, layer, field_name, row["VALUE"],
            _text(row["CONDITION_FIELD"]).upper(), _text(row["CONDITION_VALUE"]),
        ))
        seen_rule_ids.add(rule_id)

    rows = _sheet_rows(wb["04_对象覆盖"], PROFILE_SHEETS["04_对象覆盖"])
    seen_overrides: set[Tuple[str, str, str]] = set()
    for row in rows:
        status = _status(row, "04_对象覆盖")
        if status != "CONFIRMED":
            profile.ignored_rows.append({"sheet": "04_对象覆盖", "row": row["_row"], "status": status})
            continue
        key = (_text(row["SOURCE_HANDLE"]), _text(row["LAYER"]).upper(), _text(row["FIELD"]).upper())
        if not all(key) or key in seen_overrides:
            raise ProjectProfileError(f"对象覆盖定位为空或重复: {key}")
        if key[1] not in BUSINESS_LAYERS:
            raise ProjectProfileError(f"对象覆盖图层非法: {key[1]}")
        _ensure_field_source(key[1], key[2], "MANUAL")
        profile.overrides.append(OverrideRule(*key, row["VALUE"]))
        seen_overrides.add(key)

    rows = _sheet_rows(wb["05_值域映射"], PROFILE_SHEETS["05_值域映射"])
    seen_maps: set[Tuple[str, str, str]] = set()
    for row in rows:
        status = _status(row, "05_值域映射")
        if status != "CONFIRMED":
            profile.ignored_rows.append({"sheet": "05_值域映射", "row": row["_row"], "status": status})
            continue
        key = (_text(row["LAYER"]).upper(), _text(row["FIELD"]).upper(), _text(row["RAW_VALUE"]).casefold())
        if not all(key) or key in seen_maps:
            raise ProjectProfileError(f"值域映射定位为空或重复: {key}")
        if key[0] not in BUSINESS_LAYERS:
            raise ProjectProfileError(f"值域映射图层非法: {key[0]}")
        _ensure_field_source(key[0], key[1], "SOURCE")
        profile.value_maps.append(ValueMap(key[0], key[1], _text(row["RAW_VALUE"]), row["STANDARD_VALUE"]))
        seen_maps.add(key)

    sheet_name = "13_对象分类覆盖"
    if sheet_name in wb.sheetnames:
        rows = _sheet_rows(wb[sheet_name], OPTIONAL_PROFILE_SHEETS[sheet_name])
        seen_classifications: set[str] = set()
        for row in rows:
            status = _status(row, sheet_name)
            if status != "CONFIRMED":
                profile.ignored_rows.append({"sheet": sheet_name, "row": row["_row"], "status": status})
                continue
            source_handle = _text(row["SOURCE_HANDLE"])
            current_layer = _text(row["CURRENT_LAYER"]).upper()
            target_layer = _text(row["TARGET_LAYER"]).upper()
            if not source_handle or source_handle in seen_classifications:
                raise ProjectProfileError(f"对象分类覆盖 HANDLE 为空或重复: {source_handle or '<空>'}")
            if current_layer not in BUSINESS_LAYERS or target_layer not in BUSINESS_LAYERS:
                raise ProjectProfileError(
                    f"对象分类覆盖 {source_handle} 图层非法: {current_layer}->{target_layer}"
                )
            if current_layer == target_layer:
                raise ProjectProfileError(f"对象分类覆盖 {source_handle} 未改变图层: {current_layer}")
            profile.classification_overrides.append(ClassificationOverride(
                source_handle, current_layer, target_layer,
                _text(row["TARGET_TYPE"]).upper(), _text(row["SOURCE"]), _text(row["NOTES"]),
            ))
            seen_classifications.add(source_handle)

    _validate_rule_parameter_references(profile)
    return profile


def _validate_rule_parameter_references(profile: ProjectProfile) -> None:
    for rule in profile.code_rules:
        segment = rule.project_segment
        if segment.startswith("$"):
            key = segment[1:].upper()
            if not _text(profile.parameters.get(key)):
                raise ProjectProfileError(f"CODE 规则 {rule.rule_id} 缺少项目参数 {key}")
    for rule in profile.constants:
        if isinstance(rule.value, str) and rule.value.startswith("$"):
            key = rule.value[1:].upper()
            if key == "CODE":
                continue
            if not _text(profile.parameters.get(key)):
                raise ProjectProfileError(f"字段常量规则 {rule.rule_id} 缺少项目参数 {key}")


def load_code_manifest(path: Optional[str]) -> Dict[str, ManifestRecord]:
    if not path:
        return {}
    source = Path(path).resolve()
    if not source.is_file():
        raise ProjectProfileError(f"上一版本 CODE 清单不存在: {source}")
    result: Dict[str, ManifestRecord] = {}
    codes: Dict[str, str] = {}
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"stable_key", "source_file", "layer", "source_handle", "code", "rule_id", "sequence", "status"}
        if not required.issubset(reader.fieldnames or []):
            raise ProjectProfileError("CODE 清单字段不完整")
        for row in reader:
            key, code = _text(row["stable_key"]), _text(row["code"])
            layer = _text(row["layer"]).upper()
            shared_site_zone_key = code in codes and {codes[code], layer} == {"SITE", "ZPM"}
            if not key or not code or key in result or (code in codes and not shared_site_zone_key):
                raise ProjectProfileError(f"CODE 清单存在空值或重复: {key}/{code}")
            sequence = int(row["sequence"]) if _text(row["sequence"]) else None
            result[key] = ManifestRecord(
                key, row["source_file"], row["layer"], row["source_handle"],
                code, row["rule_id"], sequence, row.get("status") or "FROZEN",
            )
            codes[code] = layer
    return result


def feature_layer(feature: GISFeature) -> str:
    return BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code), feature.feature_type or feature.layer).upper()


def stable_feature_key(feature: GISFeature) -> str:
    layer = feature_layer(feature)
    source_handle = _text((feature.fixed_props or {}).get("SOURCE_HANDLE") or feature.handle)
    if source_handle:
        raw = f"{Path(feature.source_file).name}|{layer}|{source_handle}"
    else:
        geometry = feature.geometry.wkb_hex if feature.geometry is not None else ""
        raw = f"{Path(feature.source_file).name}|{layer}|{geometry}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _matches(props: Dict[str, Any], field_name: str, expected: str) -> bool:
    return not field_name or _text(props.get(field_name)).casefold() == expected.casefold()


def _existing_code(feature: GISFeature) -> str:
    props = feature.fixed_props or {}
    for value in (props.get("CODE"), feature.instance_id):
        code = _text(value)
        if code and CODE_VALUE_RE.fullmatch(code):
            return code
    return ""


def _rule_for(feature: GISFeature, rules: Sequence[CodeRule]) -> Optional[CodeRule]:
    layer, props = feature_layer(feature), feature.fixed_props or {}
    matches = [rule for rule in rules if rule.layer == layer and _matches(props, rule.condition_field, rule.condition_value)]
    if len(matches) > 1:
        raise ProjectProfileError(f"对象 {feature.handle} 同时命中多个 CODE 规则: {[r.rule_id for r in matches]}")
    return matches[0] if matches else None


def _format_code(rule: CodeRule, profile: ProjectProfile, sequence: int) -> str:
    segment = rule.project_segment
    if segment.startswith("$"):
        segment = _text(profile.parameters.get(segment[1:].upper()))
    values = {
        "PREFIX": rule.prefix,
        "PROJECT_CODE": _text(profile.parameters.get("PROJECT_CODE")),
        "PROJECT_SEGMENT": segment,
        "SEQ": str(sequence).zfill(rule.sequence_width),
    }
    code = rule.template
    for key, value in values.items():
        code = code.replace("{" + key + "}", value)
    code = re.sub(r"[-_/]{2,}", "-", code).strip("-_/ ")
    if not code or not CODE_VALUE_RE.fullmatch(code):
        raise ProjectProfileError(f"CODE 规则 {rule.rule_id} 生成非法编号: {code}")
    return code


def apply_project_profile(
    features: List[GISFeature],
    profile: Optional[ProjectProfile],
    previous_manifest: Optional[Dict[str, ManifestRecord]],
    geometry_epsg: Optional[int],
) -> Tuple[List[ManifestRecord], Dict[str, Any]]:
    """Apply safe fills and return manifest plus a field-level audit report."""
    previous_manifest = previous_manifest or {}
    profile = profile or ProjectProfile(source_path="")
    events: List[Dict[str, Any]] = []
    manifest: List[ManifestRecord] = []
    used_codes: Dict[str, Tuple[str, str]] = {}

    _apply_classification_overrides(features, profile, events)
    override_map = {(item.source_handle, item.layer, item.field_name): item for item in profile.overrides}

    # 1 SOURCE / 2 value-domain normalization.
    for feature in features:
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        feature.fixed_props = props
        layer = feature_layer(feature)
        for mapping in profile.value_maps:
            if mapping.layer == layer and _text(props.get(mapping.field_name)).casefold() == mapping.raw_value.casefold():
                old = props.get(mapping.field_name)
                props[mapping.field_name] = mapping.standard_value
                events.append(_event(feature, mapping.field_name, "SOURCE", "VALUE_MAP", old, mapping.standard_value))

    aga_report = None
    if _text(profile.parameters.get("PROJECT_CODE")) == "AGA-ALB-TR2":
        from .aga_delivery import finalize_aga_delivery
        aga_report = finalize_aga_delivery(features, "AGA-ALB-TR2")

    # 3 GEOMETRY. X/Y are always WGS84; length is metric only when provable.
    _fill_geometry(features, geometry_epsg, profile, events)

    # 4 CODE precedence: source > manual override > frozen manifest > template.
    sequences: Dict[str, int] = {}
    for old in previous_manifest.values():
        if old.sequence is not None:
            sequences[old.rule_id] = max(sequences.get(old.rule_id, -1), old.sequence)

    ordered = sorted(features, key=lambda item: (feature_layer(item), stable_feature_key(item)))
    reserved_codes: Dict[str, Tuple[str, str]] = {}
    for feature in ordered:
        key = stable_feature_key(feature)
        source_handle = _text((feature.fixed_props or {}).get("SOURCE_HANDLE") or feature.handle)
        layer = feature_layer(feature)
        reserved = _existing_code(feature)
        manual = override_map.get((source_handle, layer, "CODE"))
        if not reserved and manual:
            reserved = _text(manual.value)
        if not reserved and key in previous_manifest:
            reserved = previous_manifest[key].code
        if reserved:
            previous = reserved_codes.get(reserved)
            shared_site_zone_key = previous and {previous[1], layer} == {"SITE", "ZPM"}
            if previous and previous[0] != key and not shared_site_zone_key:
                raise ProjectProfileError(f"正式成果 CODE 重复: {reserved}")
            reserved_codes[reserved] = (key, layer)
    for feature in ordered:
        layer, props = feature_layer(feature), feature.fixed_props
        source_handle = _text(props.get("SOURCE_HANDLE") or feature.handle)
        stable_key = stable_feature_key(feature)
        code = _existing_code(feature)
        rule_id, sequence, source_kind = "SOURCE", None, "SOURCE"
        manual = override_map.get((source_handle, layer, "CODE"))
        if not code and manual:
            code, rule_id, source_kind = _text(manual.value), "MANUAL_OVERRIDE", "MANUAL"
        frozen = previous_manifest.get(stable_key)
        if not code and frozen:
            code, rule_id, sequence, source_kind = frozen.code, frozen.rule_id, frozen.sequence, "MANIFEST"
        if not code:
            rule = _rule_for(feature, profile.code_rules)
            if rule:
                sequence = max(sequences.get(rule.rule_id, rule.start_number - 1) + 1, rule.start_number)
                code = _format_code(rule, profile, sequence)
                while code in reserved_codes or code in used_codes:
                    sequence += 1
                    code = _format_code(rule, profile, sequence)
                sequences[rule.rule_id] = sequence
                rule_id, source_kind = rule.rule_id, "PROJECT"
        if code:
            if not CODE_VALUE_RE.fullmatch(code):
                raise ProjectProfileError(f"对象 {source_handle} 的 CODE 非法: {code}")
            previous = used_codes.get(code)
            shared_site_zone_key = previous and {previous[1], layer} == {"SITE", "ZPM"}
            if previous and previous[0] != stable_key and not shared_site_zone_key:
                raise ProjectProfileError(f"正式成果 CODE 重复: {code}")
            used_codes[code] = (stable_key, layer)
            if props.get("CODE") != code:
                events.append(_event(feature, "CODE", source_kind, rule_id, props.get("CODE"), code))
            props["CODE"] = code
            feature.instance_id = code
            manifest.append(ManifestRecord(
                stable_key, Path(feature.source_file).name, layer, source_handle,
                code, rule_id, sequence,
            ))
        else:
            props.pop("CODE", None)
            feature.instance_id = None
            events.append(_event(feature, "CODE", "UNAVAILABLE", "NO_CONFIRMED_RULE", None, None))

    # 5 PROJECT constants; only explicit confirmed rules run.
    for feature in features:
        layer, props = feature_layer(feature), feature.fixed_props
        for rule in profile.constants:
            if rule.layer != layer or not _matches(props, rule.condition_field, rule.condition_value):
                continue
            if _text(props.get(rule.field_name)):
                continue
            value = rule.value
            if isinstance(value, str) and value.startswith("$"):
                reference = value[1:].upper()
                value = props.get("CODE") if reference == "CODE" else profile.parameters.get(reference)
            props[rule.field_name] = value
            events.append(_event(feature, rule.field_name, "PROJECT", rule.rule_id, None, value))

    # 6 TOPOLOGY references become legal only after final CODE assignment.
    _fill_topology(features, events)

    # 7 MANUAL object-level fields are last and auditable.
    for feature in features:
        layer, props = feature_layer(feature), feature.fixed_props
        source_handle = _text(props.get("SOURCE_HANDLE") or feature.handle)
        for (handle, target_layer, field_name), rule in override_map.items():
            if handle != source_handle or target_layer != layer or field_name == "CODE":
                continue
            old = props.get(field_name)
            props[field_name] = rule.value
            events.append(_event(feature, field_name, "MANUAL", "MANUAL_OVERRIDE", old, rule.value))

    # The official workbook is internally inconsistent for ZPM: validation
    # rule 4.11 names REF_PM, while the ZPM field-detail sheet names REF_SRO.
    # Keep the detailed-sheet field and the validation alias synchronized.
    for feature in features:
        if feature_layer(feature) != "ZPM":
            continue
        props = feature.fixed_props
        ref_sro, ref_pm = _text(props.get("REF_SRO")), _text(props.get("REF_PM"))
        if ref_sro and ref_pm and ref_sro != ref_pm:
            raise ProjectProfileError(
                f"ZPM 对象 {feature.handle} 的 REF_SRO={ref_sro} 与 REF_PM={ref_pm} 冲突"
            )
        value = ref_sro or ref_pm
        if value:
            for field_name in ("REF_SRO", "REF_PM"):
                if _text(props.get(field_name)) != value:
                    old = props.get(field_name)
                    props[field_name] = value
                    events.append(_event(
                        feature, field_name, "PROJECT", "ZPM_REF_ALIAS", old, value,
                    ))

    if aga_report is not None:
        # Manual rows were prepared before rooted cable roles were available.
        # Run the AGA-only finalizer last so an old DISTRIBUTION override cannot
        # overwrite a geometrically proven RACCORDEMENT edge.
        from .aga_delivery import finalize_aga_delivery
        aga_report = finalize_aga_delivery(features, "AGA-ALB-TR2")

    nulls = _collect_null_reasons(features)
    for feature in features:
        feature.fixed_props["FIELD_PROVENANCE"] = json.dumps(
            [event for event in events if event["stable_key"] == stable_feature_key(feature)],
            ensure_ascii=False, default=str,
        )
    report = {
        "profile": profile.source_path or None,
        "formal_feature_count": len(features),
        "assigned_code_count": len(manifest),
        "unassigned_code_count": sum(not _existing_code(feature) for feature in features),
        "events": events,
        "null_summary": nulls,
        "aga_delivery_finalization": aga_report,
    }
    return manifest, report


def _apply_classification_overrides(
    features: List[GISFeature], profile: ProjectProfile, events: List[Dict[str, Any]],
) -> None:
    """Apply confirmed HANDLE-level layer changes without altering source geometry."""
    if not profile.classification_overrides:
        return
    by_handle: Dict[str, List[GISFeature]] = {}
    for feature in features:
        handle = _text((feature.fixed_props or {}).get("SOURCE_HANDLE") or feature.handle)
        by_handle.setdefault(handle, []).append(feature)
    for rule in profile.classification_overrides:
        candidates = [
            item for item in by_handle.get(rule.source_handle, [])
            if feature_layer(item) == rule.current_layer
        ]
        if len(candidates) != 1:
            raise ProjectProfileError(
                f"对象分类覆盖 {rule.source_handle} 应唯一命中 {rule.current_layer}，实际 {len(candidates)} 个"
            )
        feature = candidates[0]
        geometry_type = feature.geometry.geom_type if feature.geometry is not None else ""
        if geometry_type not in GEOMETRY_FAMILIES_BY_LAYER[rule.target_layer]:
            raise ProjectProfileError(
                f"对象分类覆盖 {rule.source_handle} 几何类型不兼容: {geometry_type}->{rule.target_layer}"
            )
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        feature.fixed_props = props
        original_code = _existing_code(feature)
        original_type = _text(props.get("TYPE"))
        props.setdefault("ORIGINAL_STANDARD_CODE", str(feature.standard_code))
        props.setdefault("ORIGINAL_BUSINESS_LAYER", rule.current_layer)
        if original_code:
            props.setdefault("ORIGINAL_ID", original_code)
            props.pop("CODE", None)
            feature.instance_id = None
        if original_type:
            props.setdefault("ORIGINAL_TYPE", original_type)
            props.setdefault("EQUIPMENT_TYPE", original_type)
        if rule.target_type:
            props["TYPE"] = rule.target_type
        else:
            props.pop("TYPE", None)
        props["CLASSIFICATION_SOURCE"] = rule.source
        props["CLASSIFICATION_NOTES"] = rule.notes
        feature.standard_code = STANDARD_CODE_BY_LAYER[rule.target_layer]
        feature.feature_type = rule.target_layer
        feature.layer = rule.target_layer
        events.append(_event(
            feature, "BUSINESS_LAYER", "MANUAL", "CLASSIFICATION_OVERRIDE",
            rule.current_layer, rule.target_layer,
        ))


def _event(feature: GISFeature, field_name: str, source: str, rule_id: str, old: Any, new: Any) -> Dict[str, Any]:
    return {
        "stable_key": stable_feature_key(feature), "layer": feature_layer(feature),
        "handle": _text((feature.fixed_props or {}).get("SOURCE_HANDLE") or feature.handle),
        "field": field_name, "source": source, "rule_id": rule_id,
        "old_value": old, "new_value": new,
    }


def _fill_geometry(features: Iterable[GISFeature], epsg: Optional[int], profile: ProjectProfile, events: List[Dict[str, Any]]) -> None:
    wgs84 = None
    if epsg:
        try:
            wgs84 = Transformer.from_crs(epsg, 4326, always_xy=True)
        except Exception:
            wgs84 = None
    length_epsg = _text(profile.parameters.get("LENGTH_EPSG"))
    length_transformer = None
    if epsg and length_epsg:
        try:
            length_transformer = Transformer.from_crs(epsg, int(length_epsg), always_xy=True)
        except Exception as ex:
            raise ProjectProfileError(f"LENGTH_EPSG 非法: {length_epsg}: {ex}") from ex
    is_projected = bool(epsg and CRS.from_epsg(epsg).is_projected)
    for feature in features:
        geometry, props = feature.geometry, feature.fixed_props
        if geometry is None or geometry.is_empty:
            continue
        if feature_layer(feature) in {"SITE", "BOITE", "PTECH", "IMB"} and wgs84:
            point = geometry if geometry.geom_type == "Point" else geometry.representative_point()
            x, y = wgs84.transform(point.x, point.y)
            for field_name, value in (("X", x), ("Y", y)):
                if props.get(field_name) != value:
                    events.append(_event(feature, field_name, "GEOMETRY", "WGS84_XY", props.get(field_name), value))
                    props[field_name] = value
        if feature_layer(feature) in {"CABLE", "INFRASTRUCTURE"}:
            metric_geometry = geometry
            if length_transformer:
                metric_geometry = transform(length_transformer.transform, geometry)
            elif not is_projected:
                continue
            value = round(float(metric_geometry.length), 3)
            if props.get("LONGUEUR") != value:
                events.append(_event(feature, "LONGUEUR", "GEOMETRY", "METRIC_LENGTH", props.get("LONGUEUR"), value))
                props["LONGUEUR"] = value


def _fill_topology(features: List[GISFeature], events: List[Dict[str, Any]]) -> None:
    by_code = {_existing_code(item): item for item in features if _existing_code(item)}
    by_handle = {_text((item.fixed_props or {}).get("SOURCE_HANDLE") or item.handle): item for item in features}

    def resolve(value: Any, allowed: set[str]) -> str:
        raw = _text(value)
        target = by_code.get(raw) or by_handle.get(raw)
        return _existing_code(target) if target and feature_layer(target) in allowed else ""

    infra = [item for item in features if feature_layer(item) == "INFRASTRUCTURE" and _existing_code(item)]
    cables = [item for item in features if feature_layer(item) == "CABLE"]
    ptech = [item for item in features if feature_layer(item) == "PTECH" and _existing_code(item)]
    for cable in cables:
        props = cable.fixed_props
        candidates = [item for item in infra if item.geometry is not None and cable.geometry is not None and item.geometry.hausdorff_distance(cable.geometry) <= 1e-6]
        if len(candidates) == 1:
            value = _existing_code(candidates[0])
            if props.get("CODE_INFRA") != value:
                events.append(_event(cable, "CODE_INFRA", "TOPOLOGY", "UNIQUE_CARRIER", props.get("CODE_INFRA"), value))
                props["CODE_INFRA"] = value
        for field_name in ("ORIGINE", "EXTREMITE"):
            value = resolve(props.get(field_name), {"BOITE", "SITE", "IMB"})
            if value:
                props[field_name] = value
            else:
                props.pop(field_name, None)

    for feature in features:
        layer, props = feature_layer(feature), feature.fixed_props
        if layer == "BOITE":
            for field_name, allowed in (("CABLE_AMONT", {"CABLE"}), ("CODE_PTC", {"PTECH"})):
                value = resolve(props.get(field_name) or props.get("CONNECTED_CABLE") if field_name == "CABLE_AMONT" else props.get(field_name), allowed)
                if value:
                    props[field_name] = value
                else:
                    props.pop(field_name, None)
        elif layer == "INFRASTRUCTURE":
            for field_name in ("ORIGINE", "EXTREMITE"):
                value = resolve(props.get(field_name), {"PTECH"})
                if value:
                    props[field_name] = value
                else:
                    props.pop(field_name, None)
        elif layer == "IMB":
            value = resolve(props.get("BPE_CODE"), {"BOITE"})
            if value:
                props["BPE_CODE"] = value
            else:
                props.pop("BPE_CODE", None)
    for pole in ptech:
        count = sum(resolve((box.fixed_props or {}).get("CODE_PTC"), {"PTECH"}) == _existing_code(pole)
                    for box in features if feature_layer(box) == "BOITE")
        pole.fixed_props["NB_BOITIERS"] = count


def _collect_null_reasons(features: Iterable[GISFeature]) -> Dict[str, int]:
    result: Dict[str, int] = {}
    for feature in features:
        reason = "NO_CONFIRMED_SOURCE" if not _existing_code(feature) else "OTHER_FIELDS_REQUIRE_SOURCE_OR_EXTERNAL_DATA"
        result[reason] = result.get(reason, 0) + 1
    return result


def write_profile_artifacts(
    out_dir: str,
    profile: Optional[Any],
    manifest: Sequence[ManifestRecord],
    report: Dict[str, Any],
) -> Dict[str, str]:
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    resolved = root / "resolved_project_profile.json"
    manifest_path = root / "code_assignment_manifest.csv"
    report_json = root / "field_fill_report.json"
    report_html = root / "field_fill_report.html"
    profile_data = profile if isinstance(profile, dict) else (profile or ProjectProfile("")).resolved_dict()
    resolved.write_text(json.dumps(profile_data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    with manifest_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(asdict(ManifestRecord("", "", "", "", "", "", None)).keys()))
        writer.writeheader()
        writer.writerows(asdict(item) for item in manifest)
    report_json.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    rows = "".join(
        f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>"
        for k, v in report.get("null_summary", {}).items()
    )
    report_html.write_text(
        "<!doctype html><meta charset='utf-8'><title>字段回填报告</title>"
        "<style>body{font-family:system-ui;margin:2rem;max-width:980px}table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:.45rem}</style>"
        f"<h1>字段回填报告</h1><p>正式要素：{report.get('formal_feature_count', 0)}；已分配 CODE：{report.get('assigned_code_count', 0)}；未分配：{report.get('unassigned_code_count', 0)}</p>"
        f"<h2>NULL 原因汇总</h2><table><tr><th>原因</th><th>数量</th></tr>{rows}</table>",
        encoding="utf-8",
    )
    return {"resolved_profile": str(resolved), "code_manifest": str(manifest_path), "field_fill_json": str(report_json), "field_fill_html": str(report_html)}
