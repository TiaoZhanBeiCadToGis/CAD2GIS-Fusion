"""Content-pinned, append-only persistence for assisted-design reviews."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any

from .models import DesignStatus, Scenario
from .qgis_adapter import QgisReviewRequest
from .review import ReviewError, ReviewService
from .writers import CandidatePackage, load_candidate_package


SESSION_SCHEMA_VERSION = "1.0"

_LOCAL_LOCKS: dict[str, threading.Lock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


def _lock_key(path: Path) -> str:
    normalized = os.path.normcase(str(path.resolve(strict=False)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@contextmanager
def _operating_system_lock(stream, *, timeout_seconds: float = 10.0):
    deadline = time.monotonic() + timeout_seconds
    stream.seek(0, os.SEEK_END)
    if stream.tell() == 0:
        stream.write(b"\0")
        stream.flush()
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        while True:
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise ReviewError(
                        "Timed out acquiring review journal lock"
                    ) from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    while True:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError as exc:
            if time.monotonic() >= deadline:
                raise ReviewError("Timed out acquiring review journal lock") from exc
            time.sleep(0.05)
    try:
        yield
    finally:
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def _journal_lock(path: Path):
    key = _lock_key(path)
    with _LOCAL_LOCKS_GUARD:
        local_lock = _LOCAL_LOCKS.setdefault(key, threading.Lock())
    lock_root = Path(tempfile.gettempdir()) / "cad2gis-review-locks"
    lock_root.mkdir(parents=True, exist_ok=True)
    lock_path = lock_root / f"{key}.lock"
    with local_lock, lock_path.open("a+b") as stream:
        with _operating_system_lock(stream):
            yield


def _json_text(payload: Mapping[str, Any]) -> str:
    return (
        json.dumps(
            dict(payload), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
        )
        + "\n"
    )


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> Path:
    destination = Path(path).absolute()
    if destination.is_symlink():
        raise ReviewError("Review journal must not be a symlink")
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
            temporary.write(_json_text(payload))
            temporary_name = temporary.name
        os.replace(temporary_name, destination)
    finally:
        if temporary_name and Path(temporary_name).exists():
            Path(temporary_name).unlink()
    return destination


def _strict_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ReviewError("Review journal must be a regular file")

    def reject_constant(value: str) -> None:
        raise ReviewError(f"Invalid non-finite journal value: {value}")

    def unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ReviewError(f"Duplicate review journal key: {key}")
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=reject_constant,
            object_pairs_hook=unique_keys,
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReviewError(f"Invalid review journal: {exc}") from exc
    if not isinstance(value, dict):
        raise ReviewError("Review journal root must be an object")
    return value


def _package_identity(package: CandidatePackage) -> str:
    encoded = json.dumps(
        package.manifest,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _journal_digest(path: Path) -> str | None:
    if path.is_symlink():
        raise ReviewError("Review journal must not be a symlink")
    if not path.exists():
        return None
    if not path.is_file():
        raise ReviewError("Review journal must be a regular file")
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest().upper()
    except OSError as exc:
        raise ReviewError(f"Review journal cannot be read: {exc}") from exc


def _scenario_versions(scenarios: list[Scenario]) -> list[dict[str, str]]:
    return [
        {
            "scenario_id": item.scenario_id,
            "input_version": item.input_version,
            "rule_version": item.rule_version,
        }
        for item in scenarios
    ]


@dataclass
class PersistentReviewSession:
    """Review service whose complete transactions are durably replayable."""

    candidate_package_path: Path
    journal_path: Path
    package_identity: str
    _base_scenarios: list[Scenario]
    _alternatives: dict[str, dict[str, list[str]]]
    _transactions: list[dict[str, Any]]
    _service: ReviewService
    _journal_digest_value: str | None

    @classmethod
    def open(
        cls,
        candidate_package: str | Path,
        journal_path: str | Path,
    ) -> PersistentReviewSession:
        try:
            unresolved_package_path = Path(candidate_package).absolute()
            package = load_candidate_package(unresolved_package_path)
            package_path = unresolved_package_path.resolve(strict=True)
        except (OSError, TypeError, ValueError) as exc:
            raise ReviewError(f"Invalid candidate package: {exc}") from exc
        journal = Path(journal_path).absolute()
        identity = _package_identity(package)
        versions = _scenario_versions(package.scenarios)
        transactions: list[dict[str, Any]] = []
        service = ReviewService(package.scenarios, alternatives=package.alternatives)
        with _journal_lock(journal):
            if journal.exists() or journal.is_symlink():
                payload = _strict_json(journal)
                if set(payload) != {
                    "schema_version",
                    "candidate_package_identity",
                    "scenario_versions",
                    "transactions",
                }:
                    raise ReviewError(
                        "Review journal has an unknown or incomplete structure"
                    )
                if payload["schema_version"] != SESSION_SCHEMA_VERSION:
                    raise ReviewError("Unsupported review journal schema version")
                if payload["candidate_package_identity"] != identity:
                    raise ReviewError(
                        "Review journal candidate package/version mismatch"
                    )
                if payload["scenario_versions"] != versions:
                    raise ReviewError("Review journal scenario version mismatch")
                records = payload["transactions"]
                if not isinstance(records, list):
                    raise ReviewError("Review journal transactions must be a list")
                for record in records:
                    transactions.append(service.restore(record))
            journal_digest = _journal_digest(journal)
        return cls(
            candidate_package_path=package_path,
            journal_path=journal,
            package_identity=identity,
            _base_scenarios=[
                Scenario.from_record(item.to_record()) for item in package.scenarios
            ],
            _alternatives=json.loads(json.dumps(package.alternatives)),
            _transactions=transactions,
            _service=service,
            _journal_digest_value=journal_digest,
        )

    def _assert_candidate_package_unchanged(self) -> None:
        try:
            package = load_candidate_package(self.candidate_package_path)
        except (OSError, TypeError, ValueError) as exc:
            raise ReviewError(
                f"Candidate package changed or is invalid: {exc}"
            ) from exc
        if _package_identity(package) != self.package_identity or _scenario_versions(
            package.scenarios
        ) != _scenario_versions(self._base_scenarios):
            raise ReviewError("Candidate package changed; reload the review session")

    def _fresh_service(self) -> ReviewService:
        service = ReviewService(self._base_scenarios, alternatives=self._alternatives)
        for transaction in self._transactions:
            service.restore(transaction)
        return service

    def _journal_payload(self, transactions: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "schema_version": SESSION_SCHEMA_VERSION,
            "candidate_package_identity": self.package_identity,
            "scenario_versions": _scenario_versions(self._base_scenarios),
            "transactions": transactions,
        }

    def preview(self, request: QgisReviewRequest) -> dict[str, Any]:
        return self._service.preview(request)

    def scenarios(self) -> list[Scenario]:
        """Return detached current scenario snapshots after journal replay."""

        return [
            self._service.scenario(scenario.scenario_id)
            for scenario in self._base_scenarios
        ]

    def history(self, scenario_id: str) -> list[dict[str, Any]]:
        """Return the validated audit history for one scenario."""

        return self._service.history(scenario_id)

    def apply(
        self,
        request: QgisReviewRequest,
        *,
        expected_revision: int,
    ) -> dict[str, Any]:
        with _journal_lock(self.journal_path):
            self._assert_candidate_package_unchanged()
            if _journal_digest(self.journal_path) != self._journal_digest_value:
                raise ReviewError("Review journal changed; reload the review session")
            candidate_service = self._fresh_service()
            transaction = candidate_service.apply(
                request, expected_revision=expected_revision
            )
            transactions = [*self._transactions, transaction]
            _atomic_json(self.journal_path, self._journal_payload(transactions))
            committed_digest = _journal_digest(self.journal_path)
            self._service = candidate_service
            self._transactions = transactions
            self._journal_digest_value = committed_digest
        return json.loads(json.dumps(transaction))

    def summary(self) -> dict[str, Any]:
        counts: Counter[str] = Counter()
        revisions: dict[str, int] = {}
        for scenario in self._base_scenarios:
            current = self._service.scenario(scenario.scenario_id)
            revisions[scenario.scenario_id] = self._service.revision(
                scenario.scenario_id
            )
            for candidate in [*current.candidate_objects, *current.candidate_relations]:
                counts[candidate.design_status.value.lower()] += 1
        status_counts = {
            status.value.lower(): counts[status.value.lower()]
            for status in DesignStatus
        }
        return {
            "schema_version": SESSION_SCHEMA_VERSION,
            "candidate_package_identity": self.package_identity,
            "scenario_count": len(self._base_scenarios),
            "journal_transaction_count": len(self._transactions),
            "revisions": revisions,
            **status_counts,
        }


__all__ = ["SESSION_SCHEMA_VERSION", "PersistentReviewSession"]
