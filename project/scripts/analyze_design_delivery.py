"""Run the post-conversion assisted-design analysis on one completed delivery."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.design import DesignWorkspace, DesignWorkspaceError  # noqa: E402


class CliError(Exception):
    def __init__(self, code: str, message: str, **context: object) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.context = context


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliError("INVALID_ARGUMENT", message)


def _parser() -> JsonArgumentParser:
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("job_dir", type=Path, help="completed conversion directory")
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="freeze the conversion evidence and scan engineering gaps",
    )
    parser.add_argument(
        "--profile",
        type=Path,
        help="optional drawing-scoped assisted-design profile",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        help="also atomically write the JSON summary to this path",
    )
    return parser


def _json_text(payload: dict[str, Any]) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ) + "\n"


def _write_json(path: Path, text: str) -> None:
    destination = path.absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(text)
            temporary_name = temporary.name
        os.replace(temporary_name, destination)
    finally:
        if temporary_name and Path(temporary_name).exists():
            Path(temporary_name).unlink()


def _validate_output_path(job_dir: Path, output_path: Path) -> None:
    job_root = job_dir.resolve(strict=False)
    destination = output_path.resolve(strict=False)
    try:
        destination.relative_to(job_root)
    except ValueError:
        return
    raise CliError(
        "OUTPUT_PATH_INSIDE_JOB",
        "--json-out must be outside the completed conversion directory",
        job_dir=str(job_root),
        output_path=str(destination),
    )


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        if not args.analyze:
            raise CliError("INVALID_ARGUMENT", "one action is required: --analyze")
        workspace = DesignWorkspace.open(args.job_dir, profile_path=args.profile)
        if args.json_out:
            _validate_output_path(args.job_dir, args.json_out)
        workspace.analyze()
        summary = workspace.summary()
        text = _json_text(summary)
        if args.json_out:
            _write_json(args.json_out, text)
        sys.stdout.write(text)
        return 0
    except CliError as exc:
        error = {
            "error": {
                "code": exc.code,
                "message": exc.message,
                "context": exc.context,
            }
        }
    except DesignWorkspaceError as exc:
        error = {
            "error": {
                "code": exc.code,
                "message": exc.message,
                "context": exc.context,
            }
        }
    except Exception as exc:
        error = {
            "error": {
                "code": "DESIGN_ANALYSIS_FAILED",
                "message": str(exc),
                "context": {"exception_type": type(exc).__name__},
            }
        }
    sys.stderr.write(_json_text(error))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
