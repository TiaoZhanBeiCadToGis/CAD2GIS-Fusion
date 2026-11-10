"""Registered CAD -> isolated, expiring conversion preview; no engineering writes."""

import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictBool, StrictInt

from cad2gis.commands.adapters.survey import _sha
from cad2gis.commands.models import WireModel
from cad2gis.commands.real import ReadSnapshot

from .conversion_artifacts import freeze_artifacts, relative_file, verify_artifacts
from .models import EIGHT_LAYERS, Digest, Text, fingerprint
from .package import _read_json
from .service import SceneError, check_cancelled


class CADResource(WireModel):
    kind: Literal["CAD"] = "CAD"
    source_ref: Text
    source_id: UUID
    dataset_id: Text
    path: Text
    input_role: Literal["EXISTING_NETWORK_REVIEW"] = "EXISTING_NETWORK_REVIEW"
    license: Text = "NOT_RECORDED"
    captured_at: Text = "NOT_RECORDED"
    source_epsg: StrictInt | None = Field(default=None, gt=0)
    crs_confirmed: StrictBool = False
    semantic_profile_ref: Text | None = None


class TableResource(CADResource):
    kind: Literal["CSV", "XLSX"] = "CSV"
    object_type: Literal["SITE", "BOITE", "PTECH", "IMB"]
    identity_field: Text
    x_field: Text
    y_field: Text
    mapping: dict[Text, Text]
    delimiter: Literal[",", ";", "\t"] = ","
    encoding: Literal["utf-8", "utf-8-sig"] = "utf-8-sig"
    sheet_name: Text | None = None


class ConversionJob(WireModel):
    project_uuid: UUID
    scene_uuid: UUID
    actor_id: Text
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"]
    resource: CADResource | TableResource = Field(discriminator="kind")
    source_sha256: Digest
    config_digest: Digest
    engine_digest: Digest
    source_epsg: StrictInt = Field(gt=0)
    target_epsg: StrictInt = Field(gt=0)


@dataclass(frozen=True)
class ConversionPreview:
    preview_id: UUID
    business_digest: str
    snapshot: ReadSnapshot
    layer_counts: dict
    expires_at: datetime


class ConversionService:
    def __init__(
        self,
        *,
        project_uuid,
        scene_uuid,
        resource_root,
        resources,
        scratch_root,
        actor_id,
        sample_kind,
        config_root=None,
        runtime_temp_root=None,
        python_executable=None,
    ):
        self.project_uuid, self.scene_uuid = (
            UUID(str(project_uuid)),
            UUID(str(scene_uuid)),
        )
        if not actor_id.strip() or sample_kind not in {"REAL", "SYNTHETIC_TEST"}:
            raise ValueError("trusted actor and sample classification required")
        self.actor_id, self.sample_kind = actor_id, sample_kind
        if python_executable is None and not Path(
            sys.executable
        ).stem.casefold().startswith(("python", "pypy")):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="PYTHON_RUNTIME_REQUIRED")
        self.python_executable = Path(python_executable or sys.executable).resolve(
            strict=True
        )
        if not self.python_executable.is_file():
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="PYTHON_RUNTIME_REQUIRED")
        self.resource_root = Path(resource_root).resolve(strict=True)
        scratch = Path(scratch_root)
        if scratch.is_symlink():
            raise ValueError("scratch symlink refused")
        self.scratch_root = scratch.resolve()
        if self.scratch_root.is_relative_to(self.resource_root):
            raise ValueError("scratch must be outside source resources")
        self.config_root = Path(
            config_root or Path(__file__).resolve().parents[2] / "config"
        ).resolve(strict=True)
        self.runtime_temp_root = None
        if runtime_temp_root is not None:
            runtime_root = Path(runtime_temp_root)
            if runtime_root.is_symlink() or runtime_root.resolve().is_relative_to(
                self.resource_root
            ):
                raise ValueError("runtime temp must be outside registered sources")
            self.runtime_temp_root = runtime_root.resolve()
        values = [
            (
                TableResource
                if (x.kind if isinstance(x, CADResource) else x.get("kind"))
                in {"CSV", "XLSX"}
                else CADResource
            ).model_validate(x.to_record() if isinstance(x, CADResource) else x)
            for x in resources
        ]
        self.resources = {x.source_ref: x for x in values}
        if len(self.resources) != len(values) or len(
            {x.source_id for x in values}
        ) != len(values):
            raise ValueError("unique registered sources required")
        for name in ("staging", "previews"):
            target = self.scratch_root / name
            if target.is_symlink():
                raise ValueError("scratch symlink refused")
            target.mkdir(parents=True, exist_ok=True)

    def _source(self, source_ref):
        if source_ref not in self.resources:
            raise SceneError("INVALID_REQUEST", reason="UNKNOWN_SOURCE_REFERENCE")
        resource = self.resources[source_ref]
        path = relative_file(self.resource_root, resource.path)
        if path.suffix.casefold() not in (
            {".csv"}
            if resource.kind == "CSV"
            else {".xlsx"}
            if resource.kind == "XLSX"
            else {".dwg", ".dxf"}
        ):
            raise SceneError("INVALID_REQUEST", reason="CAD_SOURCE_REQUIRED")
        if path.stat().st_size > (128 if resource.kind == "CAD" else 16) * 1024 * 1024:
            raise SceneError("IMPORT_FAILED", reason="CAD_SOURCE_LIMIT")
        return resource, path

    def _configuration(self):
        paths = sorted(
            x
            for x in self.config_root.rglob("*")
            if x.is_file() and x.suffix.casefold() in {".yaml", ".yml", ".json", ".csv"}
        )
        if (
            not paths
            or len(paths) > 2000
            or sum(x.stat().st_size for x in paths) > 64 * 1024 * 1024
        ):
            raise SceneError("IMPORT_FAILED", reason="CONFIGURATION_LIMIT")
        pins = {
            x.relative_to(self.config_root).as_posix(): _sha(
                relative_file(
                    self.config_root, x.relative_to(self.config_root).as_posix()
                )
            )
            for x in paths
        }
        return paths, pins, fingerprint(pins)

    def input_binding(self, source_ref):
        resource, path = self._source(source_ref)
        return {
            "resource": resource.to_record(),
            "source_sha256": _sha(path),
            "config_digest": self._configuration()[2],
            "engine_digest": self._engine_digest(),
        }

    def _engine_digest(self):
        from cad2gis.engine_identity import engine_identity

        installed = Path(__file__).resolve().parents[2] / "config"
        return fingerprint(
            {
                "engine": engine_identity(),
                "worker_python_sha256": _sha(self.python_executable),
                "installed_csv": {
                    p.relative_to(installed).as_posix(): _sha(p)
                    for p in sorted(installed.rglob("*.csv"))
                },
            }
        )

    def prepare(
        self,
        source_ref,
        *,
        source_epsg,
        target_epsg,
        crs_confirmed,
        timeout_seconds=120,
        cancelled=None,
        ttl_seconds=900,
    ):
        check_cancelled(cancelled)
        if (
            not crs_confirmed
            or type(source_epsg) is not int
            or type(target_epsg) is not int
        ):
            raise SceneError("CRS_REQUIRED")
        if (
            isinstance(timeout_seconds, bool)
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 1800
        ):
            raise SceneError("INVALID_REQUEST", reason="CONVERSION_TIMEOUT_INVALID")
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
            raise SceneError("INVALID_REQUEST", reason="CONVERSION_TTL_INVALID")
        from pyproj import CRS

        try:
            CRS.from_epsg(source_epsg)
            CRS.from_epsg(target_epsg)
        except ValueError as exc:
            raise SceneError("CRS_REQUIRED") from exc
        resource, source = self._source(source_ref)
        config_paths, config_pins, config_digest = self._configuration()
        if resource.semantic_profile_ref is not None:
            if resource.kind != "CAD":
                raise SceneError("INVALID_REQUEST", reason="CAD_PROFILE_NOT_APPLICABLE")
            profile = relative_file(self.config_root, resource.semantic_profile_ref)
            if profile.suffix.casefold() not in {".yaml", ".yml"}:
                raise SceneError("INVALID_REQUEST", reason="SEMANTIC_PROFILE_REQUIRED")
        source_hash = _sha(source)
        engine_digest = self._engine_digest()
        job = ConversionJob(
            project_uuid=self.project_uuid,
            scene_uuid=self.scene_uuid,
            actor_id=self.actor_id,
            sample_kind=self.sample_kind,
            resource=resource,
            source_sha256=source_hash,
            config_digest=config_digest,
            engine_digest=engine_digest,
            source_epsg=source_epsg,
            target_epsg=target_epsg,
        )
        preview_id = uuid4()
        staging = self.scratch_root / "staging" / str(preview_id)
        staging.mkdir()
        process = None
        runtime_stack = ExitStack()
        try:
            copied = staging / "input" / resource.path
            copied.parent.mkdir(parents=True)
            shutil.copy2(source, copied)
            if _sha(copied) != source_hash:
                raise SceneError(
                    "VERSION_CONFLICT", reason="SOURCE_CHANGED_DURING_COPY"
                )
            for original in config_paths:
                check_cancelled(cancelled)
                relative = original.relative_to(self.config_root)
                target = staging / "config" / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, target)
                if _sha(target) != config_pins[relative.as_posix()]:
                    raise SceneError(
                        "VERSION_CONFLICT", reason="CONFIG_CHANGED_DURING_COPY"
                    )
            (staging / "job.json").write_text(
                json.dumps(job.to_record()), encoding="utf-8"
            )
            if source.suffix.casefold() == ".dwg":
                from .conversion_runtime import runtime_directory

                temporary = runtime_stack.enter_context(
                    runtime_directory(
                        self.runtime_temp_root or Path(tempfile.gettempdir()),
                        require_ascii=True,
                    )
                )
            else:
                temporary = staging / "worker_temp"
                temporary.mkdir()
            environment = os.environ.copy()
            environment.update(
                PYTHONUTF8="1",
                PYTHONPATH=str(Path(__file__).resolve().parents[2]),
                TEMP=str(temporary),
                TMP=str(temporary),
            )
            started = time.monotonic()
            with (staging / "worker.log").open("wb") as log:
                process = subprocess.Popen(
                    [
                        str(self.python_executable),
                        "-m",
                        "cad2gis.scene.conversion_worker",
                        str(staging),
                    ],
                    cwd=staging,
                    env=environment,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    start_new_session=os.name != "nt",
                )
                while process.poll() is None:
                    check_cancelled(cancelled)
                    if time.monotonic() - started >= timeout_seconds:
                        raise SceneError("TIMEOUT", reason="CONVERSION_TIMEOUT")
                    time.sleep(0.025)
            status = _read_json(staging / "worker_status.json")
            if process.returncode != 0 or status.get("status") != "SUCCEEDED":
                raise SceneError(
                    "IMPORT_FAILED",
                    reason=status.get("reason", "CONVERSION_WORKER_FAILED"),
                )
            check_cancelled(cancelled)
            if self.input_binding(source_ref) != {
                "resource": resource.to_record(),
                "source_sha256": source_hash,
                "config_digest": config_digest,
                "engine_digest": engine_digest,
            }:
                raise SceneError("VERSION_CONFLICT", reason="CONVERSION_INPUT_CHANGED")
            expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
            snapshot = ReadSnapshot.model_validate(
                _read_json(staging / "snapshot.json")
            )
            freeze_artifacts(
                staging,
                {
                    "preview_id": str(preview_id),
                    "job": job.to_record(),
                    "business_digest": fingerprint(snapshot),
                    "expires_at": expires.isoformat(),
                },
            )
            result = self._open(staging, preview_id)
            check_cancelled(cancelled)
            staging.rename(self.scratch_root / "previews" / str(preview_id))
            return result
        except SceneError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_FAILED") from exc
        finally:
            if process is not None and process.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        [
                            str(
                                Path(os.environ.get("SystemRoot", "C:/Windows"))
                                / "System32"
                                / "taskkill.exe"
                            ),
                            "/PID",
                            str(process.pid),
                            "/T",
                            "/F",
                        ],
                        capture_output=True,
                        timeout=5,
                        check=False,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            runtime_stack.close()
            if staging.exists() and staging.resolve().is_relative_to(
                self.scratch_root / "staging"
            ):
                shutil.rmtree(staging)

    def _open(self, root, preview_id):
        from .conversion_projection import (
            validate_preview_scope,
            verify_cad_derivation,
            verify_native_projection,
            verify_projection,
        )

        pins = verify_artifacts(root)
        meta = pins["metadata"]
        job = ConversionJob.model_validate(meta["job"])
        if (job.project_uuid, job.scene_uuid, job.actor_id, job.sample_kind) != (
            self.project_uuid,
            self.scene_uuid,
            self.actor_id,
            self.sample_kind,
        ) or meta["preview_id"] != str(preview_id):
            raise SceneError("CONTEXT_MISMATCH")
        if self.input_binding(job.resource.source_ref) != {
            "resource": job.resource.to_record(),
            "source_sha256": job.source_sha256,
            "config_digest": job.config_digest,
            "engine_digest": job.engine_digest,
        }:
            raise SceneError("VERSION_CONFLICT", reason="CONVERSION_INPUT_CHANGED")
        expires = datetime.fromisoformat(meta["expires_at"])
        if expires.tzinfo is None or expires <= datetime.now(timezone.utc):
            raise SceneError("PREVIEW_EXPIRED")
        snapshot = ReadSnapshot.model_validate(
            _read_json(relative_file(root, "snapshot.json"))
        )
        if (
            _read_json(relative_file(root, "job.json")) != job.to_record()
            or _sha(relative_file(root, "input/" + job.resource.path))
            != job.source_sha256
        ):
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_SOURCE_MISMATCH")
        validate_preview_scope(snapshot, job)
        if fingerprint(snapshot) != meta["business_digest"]:
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_DIGEST_MISMATCH")
        verify_projection(snapshot, relative_file(root, "engineering.gpkg"))
        if job.resource.kind == "CAD":
            verify_native_projection(snapshot, root, job)
            verify_cad_derivation(snapshot, root, job)
        else:
            from .table_conversion import project_table

            if fingerprint(project_table(root, job, write=False)) != fingerprint(
                snapshot
            ):
                raise SceneError(
                    "IMPORT_FAILED", reason="CONVERSION_TABLE_DERIVATION_MISMATCH"
                )
        if verify_artifacts(root) != pins:
            raise SceneError("VERSION_CONFLICT", reason="CONVERSION_BUNDLE_CHANGED")
        if self.input_binding(job.resource.source_ref) != {
            "resource": job.resource.to_record(),
            "source_sha256": job.source_sha256,
            "config_digest": job.config_digest,
            "engine_digest": job.engine_digest,
        }:
            raise SceneError("VERSION_CONFLICT", reason="CONVERSION_INPUT_CHANGED")
        return ConversionPreview(
            preview_id,
            meta["business_digest"],
            snapshot,
            {
                x: sum(o.object_type == x for o in snapshot.package.objects)
                for x in EIGHT_LAYERS
            },
            expires,
        )

    def open(self, preview_id):
        try:
            return self._open(
                self.scratch_root / "previews" / str(UUID(str(preview_id))), preview_id
            )
        except SceneError:
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise SceneError(
                "IMPORT_FAILED", reason="CONVERSION_PREVIEW_INVALID"
            ) from exc

    def discard(self, preview_id):
        path = self.scratch_root / "previews" / str(UUID(str(preview_id)))
        if path.is_symlink() or not path.resolve().is_relative_to(
            self.scratch_root / "previews"
        ):
            raise SceneError("INVALID_REQUEST")
        if path.exists():
            job = ConversionJob.model_validate(
                _read_json(relative_file(path, "conversion_bundle.json"))["metadata"][
                    "job"
                ]
            )
            if (job.project_uuid, job.scene_uuid, job.actor_id, job.sample_kind) != (
                self.project_uuid,
                self.scene_uuid,
                self.actor_id,
                self.sample_kind,
            ):
                raise SceneError("CONTEXT_MISMATCH")
            shutil.rmtree(path)
