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
from .delivery_overrides import profile_source_conflict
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
TEMPLATE_FIELDS = {"PREFIX", "PROJECT_CODE", "PROJECT_SEGMENT", "SEQ"}
# Operator asset identifiers are source evidence, not filenames.  Indonesia
# uses dotted identifiers such as ``EXT.MR.MF.LBB.S02.P057`` and
# ``DMPH-2.011.B03``; rejecting ``.`` here silently erased valid labels in the
# final project-profile stage.  Keep the alphabet deliberately narrow while
# accepting the four separators observed in confirmed source documents.
CODE_VALUE_RE = re.compile(r"^[A-Za-z0-9]+(?:[-_/.][A-Za-z0-9]+)*$")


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


@dataclass
class ProjectProfile:
    source_path: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    code_rules: List[CodeRule] = field(default_factory=list)
    constants: List[ConstantRule] = field(default_factory=list)
    overrides: List[OverrideRule] = field(default_factory=list)
    value_maps: List[ValueMap] = field(default_factory=list)
    ignored_rows: List[Dict[str, Any]] = field(default_factory=list)

    def resolved_dict(self) -> Dict[str, Any]:
        return {
            "source_path": self.source_path,
            "parameters": self.parameters,
            "code_rules": [asdict(item) for item in self.code_rules],
            "constants": [asdict(item) for item in self.constants],
            "overrides": [asdict(item) for item in self.overrides],
            "value_maps": [asdict(item) for item in self.value_maps],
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
    """Load and validate the five-sheet project profile workbook."""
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
    codes: set[str] = set()
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"stable_key", "source_file", "layer", "source_handle", "code", "rule_id", "sequence", "status"}
        if not required.issubset(reader.fieldnames or []):
            raise ProjectProfileError("CODE 清单字段不完整")
        for row in reader:
            key, code = _text(row["stable_key"]), _text(row["code"])
            if not key or not code or key in result or code in codes:
                raise ProjectProfileError(f"CODE 清单存在空值或重复: {key}/{code}")
            sequence = int(row["sequence"]) if _text(row["sequence"]) else None
            result[key] = ManifestRecord(
                key, row["source_file"], row["layer"], row["source_handle"],
                code, row["rule_id"], sequence, row.get("status") or "FROZEN",
            )
            codes.add(code)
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
    rooted_delivery_config: Optional[Dict[str, Any]] = None,
    cable_delivery_config: Optional[Dict[str, Any]] = None,
    infrastructure_delivery_config: Optional[Dict[str, Any]] = None,
    status_inference_config: Optional[Dict[str, Any]] = None,
    review_features: Optional[List[GISFeature]] = None,
    measurement_epsg: Optional[int] = None,
) -> Tuple[List[ManifestRecord], Dict[str, Any]]:
    """Apply safe fills and return manifest plus a field-level audit report."""
    previous_manifest = previous_manifest or {}
    profile = profile or ProjectProfile(source_path="")
    events: List[Dict[str, Any]] = []
    manifest: List[ManifestRecord] = []
    used_codes: Dict[Tuple[str, str], str] = {}
    override_map = {(item.source_handle, item.layer, item.field_name): item for item in profile.overrides}

    # 1 SOURCE / 2 value-domain normalization.
    for feature in features:
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        feature.fixed_props = props
        layer = feature_layer(feature)
        for mapping in profile.value_maps:
            if mapping.layer == layer and _text(props.get(mapping.field_name)).casefold() == mapping.raw_value.casefold():
                old = props.get(mapping.field_name)
                conflict = profile_source_conflict(
                    feature, mapping.field_name, old, mapping.standard_value, "VALUE_MAP",
                )
                if conflict:
                    events.append({**_event(feature, mapping.field_name, "SOURCE", "SOURCE_EVIDENCE_CONFLICT", old, old),
                                   "decision_status": "CONFLICT", "proposed_value": mapping.standard_value})
                    continue
                props[mapping.field_name] = mapping.standard_value
                events.append(_event(feature, mapping.field_name, "SOURCE", "VALUE_MAP", old, mapping.standard_value))

    rooted_report = None
    rooted_delivery_config = rooted_delivery_config or {}
    rooted_project_code = _text(rooted_delivery_config.get("project_code"))
    if rooted_project_code and any(
        feature_layer(item) == "SITE"
        and _text((item.fixed_props or {}).get("ROOT_PROMOTION_RULE_ID"))
        for item in features
    ):
        from .rooted_network_delivery import finalize_rooted_network_delivery
        rooted_report = finalize_rooted_network_delivery(
            features, rooted_project_code, geometry_epsg=geometry_epsg,
            measurement_epsg=measurement_epsg,
        )

    multi_root_report = None
    cable_delivery_config = cable_delivery_config or {}
    if cable_delivery_config.get("strategy") == "multi_root_downstream_code":
        from .multi_root_cable_delivery import finalize_multi_root_cable_fields
        multi_root_report = finalize_multi_root_cable_fields(
            features, cable_delivery_config,
            review_features=review_features,
        )

    infrastructure_report = None
    infrastructure_delivery_config = infrastructure_delivery_config or {}
    if infrastructure_delivery_config.get("enabled"):
        from .infrastructure_delivery import prepare_infrastructure_delivery
        infrastructure_report = prepare_infrastructure_delivery(
            features, infrastructure_delivery_config, previous_manifest,
            review_features,
        )

    # 3 GEOMETRY. X/Y are always WGS84; length is metric only when provable.
    _fill_geometry(features, geometry_epsg, profile, events)

    from .service_zone_identity import is_service_range
    # 4 CODE precedence: source > manual override > frozen manifest > template.
    sequences: Dict[str, int] = {}
    for old in previous_manifest.values():
        if old.sequence is not None:
            sequences[old.rule_id] = max(sequences.get(old.rule_id, -1), old.sequence)

    ordered = sorted(features, key=lambda item: (feature_layer(item), stable_feature_key(item)))
    handles_by_key = {stable_feature_key(item): _text((item.fixed_props or {}).get("SOURCE_HANDLE") or item.handle)
                      for item in ordered}
    reserved_codes: Dict[Tuple[str, str], str] = {}
    for feature in ordered:
        key = stable_feature_key(feature)
        source_handle = _text((feature.fixed_props or {}).get("SOURCE_HANDLE") or feature.handle)
        layer = feature_layer(feature)
        reserved = _existing_code(feature)
        manual = override_map.get((source_handle, layer, "CODE"))
        if not reserved and manual:
            reserved = _text(manual.value)
        if not reserved and key in previous_manifest and not is_service_range(feature):
            reserved = previous_manifest[key].code
        if reserved:
            scoped_code = (layer, reserved)
            if scoped_code in reserved_codes and reserved_codes[scoped_code] != key:
                raise ProjectProfileError(f"正式成果 CODE 重复: {reserved}；图层 {layer}，"
                    f"源 HANDLE {handles_by_key[reserved_codes[scoped_code]]} / {source_handle}。请复核对象归属与版面证据。")
            reserved_codes[scoped_code] = key
    for feature in ordered:
        layer, props = feature_layer(feature), feature.fixed_props
        source_handle = _text(props.get("SOURCE_HANDLE") or feature.handle)
        stable_key = stable_feature_key(feature)
        code = _existing_code(feature)
        rule_id = _text(props.get("CODE_RULE_ID") or props.get("CODE_SOURCE")) or "SOURCE"
        sequence = props.get("INF_CODE_SEQUENCE")
        source_kind = (
            "TOPOLOGY"
            if _text(props.get("CODE_SOURCE")) == "TOPOLOGY_PROJECT_DERIVED"
            else "SOURCE"
        )
        manual = override_map.get((source_handle, layer, "CODE"))
        if not code and manual:
            code, rule_id, source_kind = _text(manual.value), "MANUAL_OVERRIDE", "MANUAL"
        frozen = previous_manifest.get(stable_key)
        if not code and frozen and not is_service_range(feature):
            code, rule_id, sequence, source_kind = frozen.code, frozen.rule_id, frozen.sequence, "MANIFEST"
        if not code:
            rule = None if is_service_range(feature) else _rule_for(feature, profile.code_rules)
            if rule:
                sequence = max(sequences.get(rule.rule_id, rule.start_number - 1) + 1, rule.start_number)
                code = _format_code(rule, profile, sequence)
                while (layer, code) in reserved_codes or (layer, code) in used_codes:
                    sequence += 1
                    code = _format_code(rule, profile, sequence)
                sequences[rule.rule_id] = sequence
                rule_id, source_kind = rule.rule_id, "PROJECT"
        if code:
            if not CODE_VALUE_RE.fullmatch(code):
                raise ProjectProfileError(f"对象 {source_handle} 的 CODE 非法: {code}")
            scoped_code = (layer, code)
            if scoped_code in used_codes and used_codes[scoped_code] != stable_key:
                raise ProjectProfileError(f"正式成果 CODE 重复: {code}；图层 {layer}，"
                    f"源 HANDLE {handles_by_key[used_codes[scoped_code]]} / {source_handle}。请复核对象归属与版面证据。")
            used_codes[scoped_code] = stable_key
            if props.get("CODE") != code:
                events.append(_event(feature, "CODE", source_kind, rule_id, props.get("CODE"), code))
            props["CODE"] = code
            props.pop("CODE_CANDIDATE", None)
            props.setdefault("CODE_SOURCE", source_kind)
            props.setdefault("CODE_STATUS", "CONFIRMED")
            feature.instance_id = code
            manifest.append(ManifestRecord(
                stable_key, Path(feature.source_file).name, layer, source_handle,
                code, rule_id, sequence,
            ))
        else:
            props.pop("CODE", None)
            feature.instance_id = None
            prefix = {
                "BOITE": "BOI", "CABLE": "CAB", "INFRASTRUCTURE": "INF",
                "PTECH": "PTE", "SITE": "SIT", "IMB": "IMB",
                "ZPM": "ZPM", "ZNRO": "ZNR",
            }.get(layer, "OBJ")
            candidate = f"{prefix}-CAND-{stable_key[:12].upper()}"
            props["CODE_CANDIDATE"] = candidate
            props["CODE_SOURCE"] = "ASSISTED_STABLE_KEY"
            props["CODE_STATUS"] = "UNCONFIRMED_CANDIDATE"
            props["CODE_RULE_VERSION"] = "STABLE_SOURCE_GEOMETRY_KEY_V1"
            events.append(_event(
                feature, "CODE_CANDIDATE", "UNAVAILABLE",
                "STABLE_SOURCE_GEOMETRY_KEY_V1", None, candidate,
            ))
            events.append(_event(feature, "CODE", "UNAVAILABLE", "NO_CONFIRMED_RULE", None, None))

    # 5 PROJECT constants; only explicit confirmed rules run.
    for feature in features:
        layer, props = feature_layer(feature), feature.fixed_props
        for rule in profile.constants:
            if is_service_range(feature) and rule.field_name in {'REF_PM', 'REF_SRO', 'REF_NRO', 'REF_PLAQUE'}:
                continue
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

    # 6b ASSISTED values are deliberately separate from formal business
    # fields.  They make the GIS team's next review actionable without
    # laundering an internal stable key or provisional zone into operator data.
    _fill_assisted_candidates(features, events)

    # 7 MANUAL object-level fields are last and auditable.
    for feature in features:
        layer, props = feature_layer(feature), feature.fixed_props
        source_handle = _text(props.get("SOURCE_HANDLE") or feature.handle)
        for (handle, target_layer, field_name), rule in override_map.items():
            if handle != source_handle or target_layer != layer or field_name == "CODE":
                continue
            old = props.get(field_name)
            conflict = profile_source_conflict(
                feature, field_name, old, rule.value, "MANUAL_OVERRIDE",
            )
            if conflict:
                events.append({**_event(feature, field_name, "SOURCE", "SOURCE_EVIDENCE_CONFLICT", old, old),
                               "decision_status": "CONFLICT", "proposed_value": rule.value})
                continue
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

    if rooted_report is not None:
        # Rooted topology overrides stale manual role rows, while source IDs
        # and all field provenance remain intact.
        from .rooted_network_delivery import finalize_rooted_network_delivery
        rooted_report = finalize_rooted_network_delivery(
            features, rooted_project_code, geometry_epsg=geometry_epsg,
            measurement_epsg=measurement_epsg,
        )

    # Strict topology/source finalizers run before scoped status defaults and
    # dependent material values.  The final gate validates the accepted ledger.
    from .deployment_status import apply_deployment_status
    from .field_dependencies import reconcile_cable_material_fields
    from .field_evidence import validate_field_evidence

    status_report = apply_deployment_status(
        features, status_inference_config or {},
    )
    dependency_report = reconcile_cable_material_fields(features)
    evidence_report = validate_field_evidence(features)

    nulls = _collect_null_reasons(features)
    # Preserve source event order while avoiding a full event scan (and a
    # repeated source-key hash) for every delivered feature.
    events_by_key: Dict[str, List[Dict[str, Any]]] = {}
    for event in events:
        events_by_key.setdefault(event["stable_key"], []).append(event)
    for feature in features:
        feature.fixed_props["FIELD_PROVENANCE"] = json.dumps(
            events_by_key.get(stable_feature_key(feature), []),
            ensure_ascii=False, default=str,
        )
    report = {
        "profile": profile.source_path or None,
        "formal_feature_count": len(features),
        "assigned_code_count": len(manifest),
        "unassigned_code_count": sum(not _existing_code(feature) for feature in features),
        "events": events,
        "null_summary": nulls,
        "field_null_summary": _collect_field_null_summary(features),
        "rooted_delivery_finalization": rooted_report,
        "multi_root_cable_finalization": multi_root_report,
        "infrastructure_finalization": (
            asdict(infrastructure_report) if infrastructure_report is not None else None
        ),
        "deployment_status_inference": asdict(status_report),
        "field_dependency_reconciliation": asdict(dependency_report),
        "field_evidence_validation": evidence_report,
    }
    return manifest, report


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
    source_crs = CRS.from_epsg(epsg) if epsg else None
    is_projected = bool(source_crs and source_crs.is_projected)
    geod = source_crs.get_geod() if source_crs and source_crs.is_geographic else None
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
                length_source = f"PROJECTED_EPSG_{length_epsg}"
                value = round(float(metric_geometry.length), 3)
            elif geod is not None:
                length_source = "GEODESIC_WGS84" if int(epsg or 0) == 4326 else "GEODESIC_SOURCE_CRS"
                value = round(abs(float(geod.geometry_length(geometry))), 3)
            elif not is_projected:
                continue
            else:
                length_source = f"PROJECTED_EPSG_{epsg}"
                value = round(float(metric_geometry.length), 3)
            if props.get("LONGUEUR") != value:
                events.append(_event(feature, "LONGUEUR", "GEOMETRY", "METRIC_LENGTH", props.get("LONGUEUR"), value))
                props["LONGUEUR"] = value
            props["LENGTH_SOURCE"] = length_source


def _fill_topology(features: List[GISFeature], events: List[Dict[str, Any]]) -> None:
    by_code = {_existing_code(item): item for item in features if _existing_code(item)}
    by_handle = {_text((item.fixed_props or {}).get("SOURCE_HANDLE") or item.handle): item for item in features}

    def update(feature: GISFeature, field: str, value: Any, rule: str) -> bool:
        props = feature.fixed_props
        if profile_source_conflict(feature, field, props.get(field), value, rule):
            return False
        if value is None:
            props.pop(field, None)
        else:
            props[field] = value
        return True

    def resolve(value: Any, allowed: set[str]) -> str:
        raw = _text(value)
        handle_ref = raw[7:] if raw.upper().startswith("HANDLE:") else ""
        target = by_code.get(raw) or by_handle.get(handle_ref or raw)
        if not target or feature_layer(target) not in allowed:
            return ""
        business_code = _existing_code(target)
        if business_code:
            return business_code
        # An uncoded source object may still participate in a verified physical
        # topology.  Preserve the explicit source-handle reference rather than
        # manufacturing a business CODE or silently deleting the connection.
        return f"HANDLE:{handle_ref}" if handle_ref else ""

    all_infra = [item for item in features if feature_layer(item) == "INFRASTRUCTURE"]
    infra = [item for item in all_infra if _existing_code(item)]
    cables = [item for item in features if feature_layer(item) == "CABLE"]
    ptech = [item for item in features if feature_layer(item) == "PTECH" and _existing_code(item)]
    for cable in cables:
        props = cable.fixed_props
        carrier_candidates = [
            item for item in all_infra
            if item.geometry is not None and cable.geometry is not None
            and item.geometry.hausdorff_distance(cable.geometry) <= 1e-6
        ]
        if len(carrier_candidates) == 1 and not _text(props.get("MODE_POSE")):
            carrier_type = _text((carrier_candidates[0].fixed_props or {}).get("TYPE")).upper()
            if carrier_type in {"SOUTERRAIN", "AERIEN", "FACADE", "IMMEUBLE"}:
                if update(cable, "MODE_POSE", carrier_type, "UNIQUE_CARRIER_TYPE"):
                    events.append(_event(
                        cable, "MODE_POSE", "TOPOLOGY", "UNIQUE_CARRIER_TYPE", None, carrier_type,
                    ))
        candidates = [item for item in infra if item.geometry is not None and cable.geometry is not None and item.geometry.hausdorff_distance(cable.geometry) <= 1e-6]
        if len(candidates) == 1:
            value = _existing_code(candidates[0])
            if props.get("CODE_INFRA") != value:
                previous = props.get("CODE_INFRA")
                if update(cable, "CODE_INFRA", value, "UNIQUE_CARRIER"):
                    events.append(_event(cable, "CODE_INFRA", "TOPOLOGY", "UNIQUE_CARRIER", previous, value))
        for field_name in ("ORIGINE", "EXTREMITE"):
            value = resolve(props.get(field_name), {"BOITE", "SITE", "IMB"})
            update(cable, field_name, value or None, "TOPOLOGY_REFERENCE_RECONCILE")

    for feature in features:
        layer, props = feature_layer(feature), feature.fixed_props
        if layer == "BOITE":
            for field_name, allowed in (("CABLE_AMONT", {"CABLE"}), ("CODE_PTC", {"PTECH"})):
                if field_name == "CABLE_AMONT" and _text(props.get(field_name)):
                    # Final BOITE enrichment reconciles its own generated values.
                    # An unresolved source/manual reference must survive this pass.
                    continue
                value = resolve(props.get(field_name) or props.get("CONNECTED_CABLE") if field_name == "CABLE_AMONT" else props.get(field_name), allowed)
                update(feature, field_name, value or None, "TOPOLOGY_REFERENCE_RECONCILE")
        elif layer == "INFRASTRUCTURE":
            for field_name in ("ORIGINE", "EXTREMITE"):
                value = resolve(props.get(field_name), {"PTECH"})
                update(feature, field_name, value or None, "TOPOLOGY_REFERENCE_RECONCILE")
        elif layer == "IMB":
            value = resolve(props.get("BPE_CODE"), {"BOITE"})
            update(feature, "BPE_CODE", value or None, "TOPOLOGY_REFERENCE_RECONCILE")
    for pole in ptech:
        count = sum(resolve((box.fixed_props or {}).get("CODE_PTC"), {"PTECH"}) == _existing_code(pole)
                    for box in features if feature_layer(box) == "BOITE")
        update(pole, "NB_BOITIERS", count, "TOPOLOGY_CONNECTED_BOX_COUNT")


def _fill_assisted_candidates(features: List[GISFeature], events: List[Dict[str, Any]]) -> None:
    """Populate review helpers while keeping unconfirmed official fields NULL."""
    for feature in features:
        layer, props = feature_layer(feature), feature.fixed_props
        if layer in {"PTECH", "CABLE", "INFRASTRUCTURE"} and not _text(props.get("NOM")):
            code = _text(props.get("CODE"))
            if code:
                props["NOM"] = code
                props["NOM_STATUS"] = "CODE_FALLBACK"
                events.append(_event(
                    feature, "NOM", "FORMAL_CODE",
                    "GIS_TEAM_CODE_FALLBACK", None, code,
                ))
                continue
            candidate = _text(props.get("CODE_CANDIDATE"))
            if candidate:
                props["NOM_CANDIDATE"] = candidate
                props["NOM_STATUS"] = "ASSISTED_CODE_FALLBACK"
                events.append(_event(
                    feature, "NOM_CANDIDATE", "UNAVAILABLE",
                    "GIS_TEAM_CODE_FALLBACK_CANDIDATE", None, candidate,
                ))

    zones_by_layer = {
        layer: [
            feature for feature in features
            if feature_layer(feature) == layer
            and feature.geometry is not None and not feature.geometry.is_empty
            and _existing_code(feature)
        ]
        for layer in ("ZPM", "ZNRO")
    }
    for feature in features:
        layer, props = feature_layer(feature), feature.fixed_props
        if layer in {"ZPM", "ZNRO"} or feature.geometry is None or feature.geometry.is_empty:
            continue
        point = (
            feature.geometry if feature.geometry.geom_type == "Point"
            else feature.geometry.representative_point()
        )
        for zone_layer, field_name in (("ZPM", "REF_PM"), ("ZNRO", "REF_NRO")):
            matches = [zone for zone in zones_by_layer[zone_layer] if zone.geometry.covers(point)]
            if len(matches) != 1:
                continue
            zone = matches[0]
            zone_props = zone.fixed_props or {}
            zone_code = _existing_code(zone)
            if zone_props.get("CODE_STATUS") == "PENDING_BUSINESS_CONFIRMATION":
                candidate_field = f"{field_name}_CANDIDATE"
                props[candidate_field] = zone_code
                props["ZONE_MEMBERSHIP_STATUS"] = "PROVISIONAL_GEOMETRY_COVERAGE"
                events.append(_event(
                    feature, candidate_field, "UNAVAILABLE",
                    "PROVISIONAL_SERVICE_ZONE_MEMBERSHIP", None, zone_code,
                ))


def _collect_field_null_summary(features: Iterable[GISFeature]) -> Dict[str, Dict[str, Any]]:
    """Report missing official workbook fields by layer and evidence reason."""
    grouped: Dict[str, List[GISFeature]] = {}
    for feature in features:
        grouped.setdefault(feature_layer(feature), []).append(feature)
    registry = _field_registry()
    summary: Dict[str, Dict[str, Any]] = {}
    for layer, layer_features in grouped.items():
        fields = registry.get(layer) or {}
        missing = {
            field_name: sum(not _text((feature.fixed_props or {}).get(field_name)) for feature in layer_features)
            for field_name in fields
        }
        summary[layer] = {
            "features": len(layer_features),
            "missing": {name: count for name, count in missing.items() if count},
            "reason": "NO_SOURCE_OR_CONFIRMED_PROJECT_DATA",
        }
    return summary


def _collect_null_reasons(features: Iterable[GISFeature]) -> Dict[str, int]:
    result: Dict[str, int] = {}
    for feature in features:
        reason = "NO_CONFIRMED_SOURCE" if not _existing_code(feature) else "OTHER_FIELDS_REQUIRE_SOURCE_OR_EXTERNAL_DATA"
        result[reason] = result.get(reason, 0) + 1
    return result


def refresh_field_fill_summary(
    features: Sequence[GISFeature], report: Dict[str, Any],
) -> Dict[str, Any]:
    """Refresh report snapshots after late deterministic field finalizers."""
    # Zone partitioning can add final objects after CODE assignment. Keep the
    # current snapshot distinct from the earlier assignment event ledger.
    report.setdefault("code_assignment_record_count", report.get("assigned_code_count", 0))
    report["formal_feature_count"] = len(features)
    report["assigned_code_count"] = sum(bool(_existing_code(feature)) for feature in features)
    report["unassigned_code_count"] = len(features) - report["assigned_code_count"]
    report["null_summary"] = _collect_null_reasons(features)
    report["field_null_summary"] = _collect_field_null_summary(features)
    return report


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
    field_rows = "".join(
        f"<tr><td>{html.escape(str(layer))}</td>"
        f"<td>{html.escape(str(data.get('features', 0)))}</td>"
        f"<td><code>{html.escape(json.dumps(data.get('missing', {}), ensure_ascii=False))}</code></td>"
        f"<td>{html.escape(str(data.get('reason', '')))}</td></tr>"
        for layer, data in report.get("field_null_summary", {}).items()
    )
    report_html.write_text(
        "<!doctype html><meta charset='utf-8'><title>字段回填报告</title>"
        "<style>body{font-family:system-ui;margin:2rem;max-width:980px}table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:.45rem}</style>"
        f"<h1>字段回填报告</h1><p>正式要素：{report.get('formal_feature_count', 0)}；已分配 CODE：{report.get('assigned_code_count', 0)}；未分配：{report.get('unassigned_code_count', 0)}</p>"
        f"<h2>NULL 原因汇总</h2><table><tr><th>原因</th><th>数量</th></tr>{rows}</table>"
        f"<h2>逐层字段缺失</h2><table><tr><th>图层</th><th>要素数</th><th>缺失字段及数量</th><th>原因</th></tr>{field_rows}</table>",
        encoding="utf-8",
    )
    return {"resolved_profile": str(resolved), "code_manifest": str(manifest_path), "field_fill_json": str(report_json), "field_fill_html": str(report_html)}
