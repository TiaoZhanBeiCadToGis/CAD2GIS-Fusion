"""Private network-analysis worker; never receives caller filesystem paths."""

import json
import sys
import traceback
from pathlib import Path

from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .assembly import build_network_snapshot
from .issues import analyze_network_issues
from .preview import NetworkPolicy


def main():
    root = Path(sys.argv[1]).resolve(strict=True)
    try:
        snapshot = ReadSnapshot.model_validate(_read_json(root / "input_snapshot.json"))
        policy = NetworkPolicy.model_validate(_read_json(root / "policy.json"))
        network = build_network_snapshot(snapshot.package, policy.assembly_rules)
        inventory = analyze_network_issues(network, policy.issue_rules)
        for name, record in (("network", network), ("inventory", inventory)):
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
    except Exception as exc:  # noqa: BLE001 — child boundary; diagnostic remains private
        traceback.print_exc()
        status, code = (
            {
                "status": "FAILED",
                "code": "IMPORT_FAILED",
                "reason": "NETWORK_WORKER_FAILED",
                "exception_type": type(exc).__name__,
            },
            1,
        )
    (root / "worker_status.json").write_text(json.dumps(status), encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
