"""Bounded, explicitly typed JSON for executable EJA02 stage checkpoints."""

import json
import math
import stat
import hashlib
from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import fields, is_dataclass
from datetime import datetime
from enum import Enum
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from threading import RLock
from types import MappingProxyType

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj.exceptions import CRSError
from shapely import from_wkb
from shapely.errors import GEOSException
from shapely.geometry.base import BaseGeometry

from cad2gis.scene.models import fingerprint

from .staged_generation import StagedCheckpoint
from .stages import StageContractError

MAX_CHECKPOINT_BYTES = 64 * 1024 * 1024
_MAX_ITEMS = 2_000_000
_MAX_DEPTH = 128
_READ_CHECKPOINTS = OrderedDict()
_CHECKPOINT_CACHE_LOCK = RLock()
_CHECKPOINT_CACHE_LIMIT = 2
_NAMES = {
    "access_planning": "AccessPlanningResult CarrierRoutingResult",
    "aggregation": "AggregationObjective AggregationPlanResult",
    "cable_planning": "CableCapacityResult CableRequirement",
    "eja02_planner": (
        "DemandNormalizationResult Eja02AssistedDesignResult Eja02DesignOption "
        "Eja02PlannerInput InputAuditResult NormalizedDemand"
    ),
    "final_review": "FinalReviewResult",
    "logical_tree": "LogicalTreeResult",
    "models": "CandidateKind CandidateObject CandidateRelation ConstraintResult ConstraintStatus DesignStatus",
    "option_scoring": "Eja02OptionScore",
    "pbo_planning": "PboPlanningResult ServiceDomainResult",
    "pbo_overrides": "PboLocationOverride",
    "rule_authority": "RuleExecutionMode",
    "stage_review": "StageFinding StageFindingSeverity",
    "staged_generation": "StagedCheckpoint",
    "stages": "AssistedDesignStage RecomputePlan StageDecision StageDecisionKind StageReviewReport StageRun",
    "unified_pipeline": (
        "UnifiedAssistedDesignResult UnifiedCapabilityStatus UnifiedDesignRequest "
        "UnifiedDetailLevel UnifiedStageSummary"
    ),
}
_FRAME_DTYPES = {
    "object", "str", "string", "bool", "boolean", "int64", "int32", "Int64",
    "Int32", "float64", "float32", "Float64", "Float32", "geometry",
}


@lru_cache(maxsize=1)
def _types():
    result = {}
    modules = {"cad2gis.design." + key: names for key, names in _NAMES.items()}
    modules["cad2gis.survey_scenarios.models"] = (
        "EvidenceRecord FactStatus ProjectedSurveyScenario TransformationRecord"
    )
    for module_name, names in modules.items():
        module = import_module(module_name)
        for name in names.split():
            cls = getattr(module, name)
            result[module_name + ":" + name] = cls
    return result


def _encode(value):
    if isinstance(value, Enum):
        return {"kind": "enum", "type": type(value).__module__ + ":" + type(value).__name__,
                "value": value.value}
    if isinstance(value, gpd.GeoDataFrame):
        rows = []
        for row in value.itertuples(index=False, name=None):
            rows.append([
                _encode(None if item is pd.NA or (
                    isinstance(item, (float, np.floating)) and math.isnan(item)
                ) else item) for item in row
            ])
        return {
            "kind": "frame", "columns": list(value.columns), "rows": rows,
            "crs": str(value.crs) if value.crs is not None else None,
            "geometry": value.geometry.name, "index": [_encode(x) for x in value.index],
            "index_name": value.index.name, "dtypes": [str(x) for x in value.dtypes],
        }
    if isinstance(value, BaseGeometry):
        return {"kind": "geometry", "wkb": value.wkb_hex}
    if isinstance(value, datetime):
        return {"kind": "datetime", "value": value.isoformat()}
    if isinstance(value, Path):
        return {"kind": "path", "value": str(value)}
    if is_dataclass(value) and not isinstance(value, type):
        name = type(value).__module__ + ":" + type(value).__name__
        if name not in _types():
            raise StageContractError("STAGED_CHECKPOINT_TYPE_UNSUPPORTED")
        return {"kind": "dataclass", "type": name,
                "fields": {field.name: _encode(getattr(value, field.name)) for field in fields(value)}}
    if isinstance(value, Mapping):
        return {"kind": "mapping", "items": [[_encode(k), _encode(v)] for k, v in value.items()]}
    if isinstance(value, tuple):
        return {"kind": "tuple", "items": [_encode(x) for x in value]}
    if isinstance(value, list):
        return [_encode(x) for x in value]
    if isinstance(value, np.generic):
        return _encode(value.item())
    if value is None or type(value) in {str, int, bool}:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise StageContractError("STAGED_CHECKPOINT_TYPE_UNSUPPORTED")


def _decode(value, budget, depth=0):
    budget[0] += 1
    if depth > _MAX_DEPTH or budget[0] > _MAX_ITEMS:
        raise StageContractError("STAGED_CHECKPOINT_SIZE_LIMIT")
    if value is None or type(value) in {str, int, bool}:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    child = lambda item: _decode(item, budget, depth + 1)
    if isinstance(value, list):
        return [child(x) for x in value]
    if not isinstance(value, dict):
        raise StageContractError("STAGED_CHECKPOINT_INVALID")
    kind = value.get("kind")
    if kind in {"enum", "dataclass"}:
        cls = _types().get(value.get("type"))
        if cls is None:
            raise StageContractError("STAGED_CHECKPOINT_TYPE_UNSUPPORTED")
        if kind == "enum":
            if set(value) != {"kind", "type", "value"} or not issubclass(cls, Enum):
                raise StageContractError("STAGED_CHECKPOINT_INVALID")
            return cls(value["value"])
        if set(value) != {"kind", "type", "fields"} or not is_dataclass(cls):
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        model_fields = fields(cls)
        if not isinstance(value["fields"], dict):
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        expected = {x.name for x in model_fields}
        missing = expected - set(value["fields"])
        legacy_defaults = cls is StagedCheckpoint and missing <= {"rejected_proposals", "pbo_overrides"}
        if set(value["fields"]) - expected or missing and not legacy_defaults:
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        data = {key: child(item) for key, item in value["fields"].items()}
        if legacy_defaults:
            if 'rejected_proposals' in missing:
                data['rejected_proposals'] = {}
            if 'pbo_overrides' in missing:
                data['pbo_overrides'] = ()
        result = cls(**{field.name: data[field.name] for field in model_fields if field.init})
        for field in model_fields:
            if not field.init and _encode(getattr(result, field.name)) != _encode(data[field.name]):
                raise StageContractError("STAGED_CHECKPOINT_DIGEST_MISMATCH")
        return result
    if kind in {"datetime", "path", "geometry"}:
        key = "wkb" if kind == "geometry" else "value"
        if set(value) != {"kind", key} or not isinstance(value[key], str):
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        if kind == "path":
            return Path(value[key])
        if kind == "geometry":
            return from_wkb(bytes.fromhex(value[key]))
        result = datetime.fromisoformat(value[key])
        if result.tzinfo is None or result.utcoffset() is None:
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        return result
    if kind in {"tuple", "mapping"}:
        if set(value) != {"kind", "items"} or not isinstance(value["items"], list):
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        items = child(value["items"])
        if kind == "tuple":
            return tuple(items)
        result = {}
        for pair in items:
            if not isinstance(pair, list) or len(pair) != 2 or pair[0] in result:
                raise StageContractError("STAGED_CHECKPOINT_INVALID")
            result[pair[0]] = pair[1]
        return result
    if kind == "frame":
        required = {"kind", "columns", "rows", "crs", "geometry", "index", "index_name", "dtypes"}
        if set(value) != required:
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        columns, rows, index = child(value["columns"]), child(value["rows"]), child(value["index"])
        if (
            not isinstance(columns, list) or len(columns) != len(set(columns))
            or value["geometry"] not in columns or len(rows) != len(index)
            or not isinstance(value["dtypes"], list) or len(value["dtypes"]) != len(columns)
            or any(dtype not in _FRAME_DTYPES for dtype in value["dtypes"])
            or any(not isinstance(row, list) or len(row) != len(columns) for row in rows)
        ):
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        frame = gpd.GeoDataFrame(rows, columns=columns, geometry=value["geometry"], crs=value["crs"])
        for column, dtype in zip(columns, value["dtypes"]):
            if dtype != "geometry":
                frame[column] = frame[column].astype(dtype)
        frame.index = pd.Index(index, name=value["index_name"])
        return frame
    raise StageContractError("STAGED_CHECKPOINT_TYPE_UNSUPPORTED")


def checkpoint_to_record(checkpoint):
    if not isinstance(checkpoint, StagedCheckpoint):
        raise StageContractError("STAGED_CHECKPOINT_INVALID")
    checkpoint.verify()
    payload = _encode(checkpoint)
    return {"schema_version": "1.0", "content_digest": checkpoint.content_digest,
            "payload_digest": fingerprint(payload), "payload": payload}


def checkpoint_from_record(value, *, config_root):
    try:
        if not isinstance(value, dict) or set(value) != {
            "schema_version", "content_digest", "payload_digest", "payload"
        } or value["schema_version"] != "1.0":
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        if fingerprint(value["payload"]) != value["payload_digest"]:
            raise StageContractError("STAGED_CHECKPOINT_DIGEST_MISMATCH")
        result = _decode(value["payload"], [0])
        if not isinstance(result, StagedCheckpoint):
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        result.verify()
        if result.content_digest != value["content_digest"]:
            raise StageContractError("STAGED_CHECKPOINT_DIGEST_MISMATCH")
        request = result.result.request
        if request.project_id != "EJA02-MRJ02" or request.detail_level.value != "BASE":
            raise StageContractError("STAGED_CHECKPOINT_SCOPE_UNSUPPORTED")
        if request.scenario.hidden_layers or request.scenario.correspondences:
            raise StageContractError("STAGED_CHECKPOINT_SCOPE_UNSUPPORTED")
        if request.config_root.resolve() != Path(config_root).resolve():
            raise StageContractError("STAGED_CHECKPOINT_CONFIG_SCOPE_CONFLICT")
        return result
    except StageContractError:
        raise
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError, CRSError, GEOSException) as exc:
        raise StageContractError("STAGED_CHECKPOINT_INVALID") from exc


def _safe_path(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or part.exists() and getattr(
            part.stat(), "st_file_attributes", 0
        ) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise StageContractError("STAGED_CHECKPOINT_PATH_UNSAFE")
    if not path.parent.is_dir():
        raise StageContractError("STAGED_CHECKPOINT_PATH_UNSAFE")
    return path


def write_checkpoint(path, checkpoint):
    path = _safe_path(path)
    value = checkpoint_to_record(checkpoint)
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    if len(raw) > MAX_CHECKPOINT_BYTES:
        raise StageContractError("STAGED_CHECKPOINT_SIZE_LIMIT")
    if path.exists():
        with path.open("rb") as stream:
            old = stream.read(MAX_CHECKPOINT_BYTES + 1)
        if old != raw:
            raise StageContractError("STAGED_CHECKPOINT_DESTINATION_CONFLICT")
        return value["content_digest"]
    with path.open("xb") as stream:
        stream.write(raw)
    return value["content_digest"]


def _clone_checkpoint(value):
    # Pandas deep copies do not detach Python containers in object cells.
    # Prepopulate deepcopy's memo with genuinely detached frame contents.
    memo = {}
    seen = set()
    def visit(item):
        if id(item) in seen:
            return
        seen.add(id(item))
        if isinstance(item, gpd.GeoDataFrame):
            frame = item.copy(deep=True)
            memo[id(item)] = frame
            for column in item.columns:
                if item[column].dtype == object:
                    for child in item[column]:
                        visit(child)
                    frame[column] = pd.Series([deepcopy(x, memo) for x in item[column]],
                                               index=item.index, dtype=object)
            visit(item.attrs)
            frame.attrs = deepcopy(item.attrs, memo)
        elif is_dataclass(item) and not isinstance(item, type):
            for field in fields(item):
                visit(getattr(item, field.name))
        elif isinstance(item, Mapping):
            for child in item.values():
                visit(child)
            if isinstance(item, MappingProxyType):
                memo[id(item)] = MappingProxyType(deepcopy(dict(item), memo))
        elif isinstance(item, (tuple, list)):
            for child in item:
                visit(child)
    visit(value)
    return deepcopy(value, memo)


def read_checkpoint(path, *, expected_digest, config_root):
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError("duplicate checkpoint field")
            result[key] = item
        return result

    def nonfinite(_):
        raise ValueError("nonfinite checkpoint number")

    path = _safe_path(path)
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_CHECKPOINT_BYTES + 1)
        if len(raw) > MAX_CHECKPOINT_BYTES:
            raise StageContractError("STAGED_CHECKPOINT_SIZE_LIMIT")
        key = (hashlib.sha256(raw).digest(), expected_digest, str(Path(config_root).resolve()),
               _MAX_ITEMS, _MAX_DEPTH, checkpoint_from_record)
        with _CHECKPOINT_CACHE_LOCK:
            cached = _READ_CHECKPOINTS.get(key)
            if cached is not None:
                _READ_CHECKPOINTS.move_to_end(key)
        if cached is not None:
            # Relative paths and directory aliases may resolve differently even
            # when the checkpoint bytes and registered caller scope are stable.
            if cached.result.request.config_root.resolve() != Path(config_root).resolve():
                raise StageContractError("STAGED_CHECKPOINT_CONFIG_SCOPE_CONFLICT")
            return _clone_checkpoint(cached)
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=nonfinite)
        result = checkpoint_from_record(value, config_root=config_root)
        if result.content_digest != expected_digest:
            raise StageContractError("STAGED_CHECKPOINT_DIGEST_MISMATCH")
        entry = _clone_checkpoint(result)
        with _CHECKPOINT_CACHE_LOCK:
            _READ_CHECKPOINTS[key] = entry
            _READ_CHECKPOINTS.move_to_end(key)
            while len(_READ_CHECKPOINTS) > _CHECKPOINT_CACHE_LIMIT:
                _READ_CHECKPOINTS.popitem(last=False)
        return result
    except StageContractError:
        raise
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError) as exc:
        raise StageContractError("STAGED_CHECKPOINT_INVALID") from exc
