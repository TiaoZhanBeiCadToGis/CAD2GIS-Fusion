# -*- coding: utf-8 -*-
"""Evidence-gated multidimensional classification for eight telecom layers.

Classification never changes object identity, geometry or CODE.  Formal fields
are populated only by contract-listed evidence; weaker interpretations remain
candidates or explicit null reasons.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List

import yaml

from .models import GISFeature


def _text(value: Any) -> str:
    return str(value or "").strip()


def _layer(feature: GISFeature) -> str:
    return _text(feature.layer or feature.feature_type).upper()


def load_classification_contract(path: Path) -> Dict[str, Any]:
    """Load and minimally validate the versioned classification contract."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not _text(data.get("version")):
        raise ValueError("classification contract requires a version")
    layers = data.get("layers") or {}
    expected_layers = {
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    }
    if set(layers) != expected_layers:
        missing = sorted(expected_layers - set(layers))
        extra = sorted(set(layers) - expected_layers)
        raise ValueError(f"classification contract layer mismatch: missing={missing}, extra={extra}")
    boite = layers.get("BOITE") or {}
    domains = boite.get("formal_domains") or {}
    if not isinstance(domains, dict) or "TYPE" not in domains:
        raise ValueError("classification contract requires BOITE.TYPE domain")
    for field, values in domains.items():
        if not isinstance(values, list) or not all(_text(value) for value in values):
            raise ValueError(f"invalid BOITE domain: {field}")
    return data


def _props(feature: GISFeature) -> Dict[str, Any]:
    props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
    feature.fixed_props = props
    return props


def _layer_features(features: Iterable[GISFeature], layer: str) -> List[GISFeature]:
    return [feature for feature in features if _layer(feature) == layer]


def _set_classification(
    props: Dict[str, Any], *, field: str, value: Any, status_field: str,
    status: str, evidence_type: str, rule_version: str, evidence_ref: str = "",
) -> None:
    props[field] = value
    props[status_field] = status
    props["CLASSIFICATION_RULE_VERSION"] = rule_version
    evidence = {
        "field": field, "value": value, "evidence_type": evidence_type,
        "rule_version": rule_version,
    }
    if evidence_ref:
        evidence["evidence_ref"] = evidence_ref
    _append_evidence(props, evidence)


def _classify_site(features: List[GISFeature], rules: Dict[str, Any], version: str) -> Dict[str, int]:
    sites = _layer_features(features, "SITE")
    report = {"objects": len(sites), "classified_root_sites": 0}
    gate = rules.get("root_site_evidence") or {}
    for site in sites:
        props = _props(site)
        try:
            port_count = int(props.get("SITE_SOURCE_PORT_COUNT") or 0)
        except (TypeError, ValueError):
            port_count = 0
        proven = all((
            _text(props.get("EQUIPMENT_TYPE")).upper() == _text(gate.get("equipment_type")).upper(),
            _text(props.get("SEMANTIC_STATUS")).upper() == _text(gate.get("semantic_status")).upper(),
            _text(props.get("TOPOLOGY_EVIDENCE")).upper() == _text(gate.get("topology_evidence")).upper(),
            port_count >= int(gate.get("minimum_source_ports") or 2),
            bool(_text(props.get("SITE_SOURCE_FOOTPRINT_WKT"))),
        ))
        if proven:
            _set_classification(
                props, field="SITE_ROLE", value="ROOT", status_field="SITE_ROLE_STATUS",
                status="DERIVED", evidence_type="SOURCE_FOOTPRINT_MULTI_PORT_ROOT",
                evidence_ref=_text(props.get("ORIGINAL_ID")) or _text(props.get("CODE")),
                rule_version=version,
            )
            props["PORT_SOURCE_COUNT"] = port_count
            report["classified_root_sites"] += 1
        else:
            props.setdefault("SITE_ROLE_NULL_REASON", "NO_UNIQUE_ROOT_EVIDENCE")
    return report


def _classify_imb(features: List[GISFeature], rules: Dict[str, Any], version: str) -> Dict[str, int]:
    imbs = _layer_features(features, "IMB")
    report = {"objects": len(imbs), "standardized_building_types": 0}
    patterns = [re.compile(_text(pattern), re.IGNORECASE) for pattern in rules.get("source_building_label_patterns") or []]
    sources = {_text(value).upper() for value in rules.get("source_label_types") or []}
    face_evidence = {_text(value).upper() for value in rules.get("building_face_evidence") or []}
    for imb in imbs:
        props = _props(imb)
        original_id = _text(props.get("ORIGINAL_ID"))
        proven = all((
            any(pattern.fullmatch(original_id) for pattern in patterns),
            _text(props.get("LABEL_SOURCE")).upper() in sources,
            _text(props.get("BUILDING_FACE_EVIDENCE")).upper() in face_evidence,
            bool(_text(props.get("BUILDING_FOOTPRINT_WKT"))),
        ))
        if proven and not _text(props.get("TYPE_BATIMENT")):
            _set_classification(
                props, field="TYPE_BATIMENT", value="IMMEUBLE",
                status_field="BUILDING_TYPE_STATUS", status="STANDARDIZED",
                evidence_type="SOURCE_IMM_LABEL_WITH_UNIQUE_BUILDING_FACE",
                evidence_ref=original_id, rule_version=version,
            )
            report["standardized_building_types"] += 1
        elif not _text(props.get("TYPE_BATIMENT")):
            props.setdefault("BUILDING_TYPE_NULL_REASON", "NO_UNIQUE_SOURCE_BUILDING_TYPE")
    return report


def _classify_cable(features: List[GISFeature], rules: Dict[str, Any], version: str) -> Dict[str, int]:
    cables = _layer_features(features, "CABLE")
    report = {"objects": len(cables), "derived_roles": 0, "source_capacities": 0, "invalid_roles": 0}
    roles = {_text(value).upper() for value in (rules.get("formal_domains") or {}).get("TYPE_CABLE") or []}
    role_evidence = {_text(value).upper() for value in rules.get("topology_role_evidence") or []}
    capacity_evidence = {_text(value).upper() for value in rules.get("source_capacity_evidence") or []}
    for cable in cables:
        props = _props(cable)
        role = _text(props.get("TYPE_CABLE")).upper()
        if role and role not in roles:
            props["CABLE_ROLE_DOMAIN_STATUS"] = "UNRESOLVED_NONSTANDARD_VALUE"
            report["invalid_roles"] += 1
        elif all((role, _text(props.get("ORIGINE")), _text(props.get("EXTREMITE")),
                  _text(props.get("DIRECTION_EVIDENCE")).upper() in role_evidence)):
            _set_classification(
                props, field="TYPE_CABLE", value=role, status_field="CABLE_ROLE_STATUS",
                status="DERIVED", evidence_type="ROOTED_NETWORK_ENDPOINTS",
                evidence_ref=f"{_text(props.get('ORIGINE'))}->{_text(props.get('EXTREMITE'))}",
                rule_version=version,
            )
            report["derived_roles"] += 1
        capacity = props.get("CAPACITE")
        if capacity is not None and _text(props.get("CAPACITY_SOURCE")).upper() in capacity_evidence:
            props["CAPACITY_STATUS"] = "SOURCE"
            props["CLASSIFICATION_RULE_VERSION"] = version
            report["source_capacities"] += 1
        if not _text(props.get("MODE_POSE")):
            props.setdefault("MODE_POSE_NULL_REASON", "NO_INSTALLATION_EVIDENCE")
    return report


def _classify_infrastructure(features: List[GISFeature], rules: Dict[str, Any], version: str) -> Dict[str, int]:
    items = _layer_features(features, "INFRASTRUCTURE")
    report = {"objects": len(items), "confirmed_carriers": 0}
    for feature in items:
        props = _props(feature)
        proven = all((
            _text(props.get("ENCLOSURE_EVIDENCE")).upper() == _text(rules.get("carrier_evidence")).upper(),
            _text(props.get("SEMANTIC_STATUS")).upper() == _text(rules.get("carrier_semantic_status")).upper(),
            bool(_text(props.get("SOURCE_CABLE_HANDLES"))),
        ))
        if proven:
            _set_classification(
                props, field="FACILITY_ROLE", value="CARRIER",
                status_field="FACILITY_ROLE_STATUS", status="DERIVED",
                evidence_type="CONFIRMED_CABLE_ENCASEMENT",
                evidence_ref=_text(props.get("SOURCE_CABLE_HANDLES")), rule_version=version,
            )
            props["DERIVATION_TYPE"] = "CABLE_CENTERLINE_CARRIER"
            props.setdefault("TYPE_NULL_REASON", "CARRIER_CONFIRMED_INSTALLATION_MODE_UNPROVEN")
            props.setdefault("TYPE_LOG_NULL_REASON", "NO_UNIQUE_INFRA_NETWORK_ROLE_EVIDENCE")
            report["confirmed_carriers"] += 1
    return report


def _classify_zpm(features: List[GISFeature], rules: Dict[str, Any], version: str) -> Dict[str, int]:
    zpms = _layer_features(features, "ZPM")
    report = {"objects": len(zpms), "verified_boundaries": 0, "traceability_reviews": 0}
    gate = rules.get("source_boundary") or {}
    expected = {_text(value).upper() for value in gate.get("expected_handles") or []}
    for zpm in zpms:
        props = _props(zpm)
        proven = all((
            _text(props.get("TYPE")).upper() == "ZPM",
            bool(_text(props.get("REF_SRO") or props.get("REF_PM"))),
            _text(props.get("LABEL_SOURCE")).upper() == _text(gate.get("label_source")).upper(),
            _text(props.get("SEMANTIC_STATUS")).upper() == _text(gate.get("semantic_status")).upper(),
        ))
        if not proven:
            props.setdefault("BOUNDARY_STATUS", "UNRESOLVED")
            continue
        _set_classification(
            props, field="BOUNDARY_STATUS", value="GIS_VERIFIED",
            status_field="BOUNDARY_REVIEW_STATUS", status="VERIFIED",
            evidence_type="PROJECT_OWNER_GIS_BOUNDARY_DECISION",
            evidence_ref=_text(gate.get("verification_source")), rule_version=version,
        )
        props["BOUNDARY_EXPECTED_HANDLES"] = ",".join(sorted(expected))
        actual = {_text(value).upper() for value in _text(props.get("SOURCE_HANDLE")).split(",") if _text(value)}
        complete = all(any(value == item or value.startswith(item + "_") for value in actual) for item in expected)
        props["BOUNDARY_SOURCE_HANDLE_STATUS"] = "COMPLETE" if complete else "NEEDS_TRACEABILITY_REVIEW"
        report["verified_boundaries"] += 1
        if not complete:
            report["traceability_reviews"] += 1
    return report


def classify_multidimensional(
    features: List[GISFeature], contract: Dict[str, Any],
) -> Dict[str, object]:
    """Apply the versioned eight-layer contract without changing identity/geometry."""
    version = _text(contract.get("version"))
    layers = contract.get("layers") or {}
    report: Dict[str, object] = {"rule_version": version, "layers": {}}
    report["layers"]["SITE"] = _classify_site(features, layers["SITE"], version)
    report["layers"]["BOITE"] = classify_boites(features, contract)
    report["layers"]["PTECH"] = {"objects": len(_layer_features(features, "PTECH")), "policy": "PRESERVE_EMPTY_DO_NOT_INVENT"}
    report["layers"]["IMB"] = _classify_imb(features, layers["IMB"], version)
    report["layers"]["CABLE"] = _classify_cable(features, layers["CABLE"], version)
    report["layers"]["INFRASTRUCTURE"] = _classify_infrastructure(features, layers["INFRASTRUCTURE"], version)
    report["layers"]["ZPM"] = _classify_zpm(features, layers["ZPM"], version)
    report["layers"]["ZNRO"] = {"objects": len(_layer_features(features, "ZNRO")), "policy": "PRESERVE_EMPTY_DO_NOT_INVENT"}
    return report


def _append_evidence(props: Dict[str, Any], entry: Dict[str, Any]) -> None:
    try:
        current = json.loads(_text(props.get("CLASSIFICATION_EVIDENCE")) or "[]")
    except (TypeError, ValueError):
        current = []
    if not isinstance(current, list):
        current = []
    current.append(entry)
    props["CLASSIFICATION_EVIDENCE"] = json.dumps(current, ensure_ascii=False)


def classify_boites(
    features: List[GISFeature], contract: Dict[str, Any],
) -> Dict[str, object]:
    """Split BOITE composite values and classify proven IMB service boxes."""
    version = _text(contract.get("version"))
    rules = ((contract.get("layers") or {}).get("BOITE") or {})
    formal_domains = {
        field: {_text(value).upper() for value in values}
        for field, values in (rules.get("formal_domains") or {}).items()
    }
    aliases = {
        _text(key).upper(): value
        for key, value in (rules.get("mixed_value_aliases") or {}).items()
    }
    verified_statuses = {
        _text(value).upper() for value in rules.get("verified_semantic_statuses") or []
    }
    service_evidence = {
        _text(value).upper() for value in rules.get("service_access_evidence") or []
    }
    coincident_confirmation = rules.get("coincident_imb_service_confirmation") or {}
    confirm_coincident = bool(coincident_confirmation.get("enabled", False))
    maximum_distance = float(coincident_confirmation.get("maximum_distance", 0.0))
    verification_source = _text(coincident_confirmation.get("verification_source"))
    boites = [feature for feature in features if _layer(feature) == "BOITE"]
    by_code: Dict[str, List[GISFeature]] = {}
    for boite in boites:
        props = boite.fixed_props if isinstance(boite.fixed_props, dict) else {}
        boite.fixed_props = props
        code = _text(props.get("CODE"))
        if code:
            by_code.setdefault(code, []).append(boite)

    report: Dict[str, object] = {
        "rule_version": version,
        "boites": len(boites),
        "normalized_mixed_values": 0,
        "invalid_domain_values": 0,
        "verified_building_access_boxes": 0,
        "confirmed_colocated_building_access_boxes": 0,
        "candidate_building_access_boxes": 0,
        "unresolved_service_references": 0,
    }
    for boite in boites:
        props = boite.fixed_props
        raw_type = _text(props.get("TYPE"))
        alias = aliases.get(raw_type.upper())
        if isinstance(alias, dict):
            props["RAW_TYPE"] = raw_type
            for field, value in alias.items():
                value = _text(value)
                if field == "TYPE" or not _text(props.get(field)):
                    props[field] = value
            props["CLASSIFICATION_RULE_VERSION"] = version
            _append_evidence(props, {
                "field": "TYPE",
                "raw_value": raw_type,
                "evidence_type": "EXPLICIT_SOURCE_VALUE",
                "rule_version": version,
            })
            report["normalized_mixed_values"] += 1
        type_value = _text(props.get("TYPE")).upper()
        if type_value and type_value not in formal_domains.get("TYPE", set()):
            props["TYPE_DOMAIN_STATUS"] = "UNRESOLVED_NONSTANDARD_VALUE"
            report["invalid_domain_values"] += 1

    for imb in (feature for feature in features if _layer(feature) == "IMB"):
        props = imb.fixed_props if isinstance(imb.fixed_props, dict) else {}
        service_code = _text(props.get("BPE_CODE"))
        if not service_code:
            continue
        matches = by_code.get(service_code, [])
        if len(matches) != 1:
            report["unresolved_service_references"] += 1
            continue
        boite_props = matches[0].fixed_props
        if _text(boite_props.get("TYPE")).upper() != "PBO":
            continue
        proven_face = _text(props.get("ACCESS_EVIDENCE")).upper() in service_evidence
        verified = _text(props.get("SEMANTIC_STATUS")).upper() in verified_statuses
        coincident = all((
            matches[0].geometry is not None,
            imb.geometry is not None,
            not matches[0].geometry.is_empty,
            not imb.geometry.is_empty,
            float(matches[0].geometry.distance(imb.geometry)) <= maximum_distance + 1e-12,
        ))
        if proven_face and confirm_coincident and coincident:
            _set_classification(
                boite_props, field="FUNCTION_ROLE", value="BUILDING_ACCESS_BOX",
                status_field="FUNCTION_ROLE_STATUS", status="PROJECT_OWNER_CONFIRMED",
                evidence_type="UNIQUE_COLOCATED_IMB_SERVICE_RELATION",
                evidence_ref=_text(props.get("CODE")), rule_version=version,
            )
            _set_classification(
                boite_props, field="MODE_POSE", value="IMMEUBLE",
                status_field="MODE_POSE_STATUS", status="PROJECT_OWNER_CONFIRMED",
                evidence_type="UNIQUE_COLOCATED_IMB_SERVICE_RELATION",
                evidence_ref=_text(props.get("CODE")), rule_version=version,
            )
            boite_props["MODE_POSE_SOURCE"] = verification_source
            boite_props.pop("MODE_POSE_NULL_REASON", None)
            report["confirmed_colocated_building_access_boxes"] += 1
        elif proven_face and verified:
            boite_props["FUNCTION_ROLE"] = "BUILDING_ACCESS_BOX"
            boite_props["FUNCTION_ROLE_STATUS"] = "VERIFIED"
            boite_props["CLASSIFICATION_RULE_VERSION"] = version
            _append_evidence(boite_props, {
                "field": "FUNCTION_ROLE",
                "value": "BUILDING_ACCESS_BOX",
                "evidence_type": "VERIFIED_IMB_SERVICE_RELATION",
                "evidence_ref": _text(props.get("CODE")),
                "rule_version": version,
            })
            report["verified_building_access_boxes"] += 1
        elif proven_face:
            boite_props.setdefault("FUNCTION_ROLE_CANDIDATE", "BUILDING_ACCESS_BOX")
            boite_props["FUNCTION_ROLE_STATUS"] = "PENDING_IMB_VERIFICATION"
            report["candidate_building_access_boxes"] += 1

    for boite in boites:
        props = boite.fixed_props
        if not _text(props.get("FUNCTION_ROLE")) and not _text(props.get("FUNCTION_ROLE_CANDIDATE")):
            props.setdefault("FUNCTION_NULL_REASON", "NO_UNIQUE_FUNCTION_EVIDENCE")
        if not _text(props.get("MODE_POSE")):
            props.setdefault(
                "MODE_POSE_NULL_REASON",
                "NO_EXPLICIT_SOURCE_INSTALLATION_EVIDENCE",
            )
    return report
