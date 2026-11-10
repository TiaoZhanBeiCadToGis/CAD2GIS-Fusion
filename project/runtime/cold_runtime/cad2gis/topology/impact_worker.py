"""Owned impact worker; input paths are fixed inside its private staging root."""

import json
import sys
import traceback
from pathlib import Path

from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .changeset import ChangePolicy, ChangeSet
from .impact_preview import evaluate
from .preview import NetworkPolicy


def main():
    root = Path(sys.argv[1]).resolve(strict=True)
    try:
        working, report = evaluate(
            ReadSnapshot.model_validate(_read_json(root / "input_snapshot.json")),
            NetworkPolicy.model_validate(_read_json(root / "policy.json")),
            ChangePolicy.model_validate(_read_json(root / "change_policy.json")),
            ChangeSet.model_validate(_read_json(root / "changeset.json")),
        )
        for name, record in (("working_snapshot", working), ("report", report)):
            (root / (name + ".json")).write_text(
                json.dumps(record.to_record(), ensure_ascii=False), encoding="utf-8"
            )
        status, code = {"status": "SUCCEEDED"}, 0
    except SceneError as exc:
        status, code = (
            {
                "status": "FAILED",
                "code": exc.code,
                "reason": exc.details.get("reason", exc.code),
            },
            1,
        )
    except Exception as exc:  # noqa: BLE001 — private process boundary
        traceback.print_exc()
        status, code = (
            {
                "status": "FAILED",
                "code": "IMPORT_FAILED",
                "reason": "IMPACT_WORKER_FAILED",
                "exception_type": type(exc).__name__,
            },
            1,
        )
    (root / "worker_status.json").write_text(json.dumps(status), encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
