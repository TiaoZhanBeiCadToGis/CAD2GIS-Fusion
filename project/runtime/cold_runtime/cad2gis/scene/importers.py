"""Read a materialized, verified copy of each registered static GIS input."""

import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from cad2gis.commands.adapters.survey import _sha, reject_hidden_assignment


def _reject_hidden_gpkg_fields(path, layers, cancelled):
    """The whole declared GPKG is copied, including unselected public layers."""
    from .service import SceneError, check_cancelled

    def quoted(value):
        return '"' + value.replace('"', '""') + '"'

    try:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as db:
            for layer in layers:
                check_cancelled(cancelled)
                fields = [
                    x[1] for x in db.execute("PRAGMA table_info(" + quoted(layer) + ")")
                ]
                for field in fields:
                    if field.strip().upper() != "BPE_CODE":
                        continue
                    column = quoted(field)
                    rows = db.execute(
                        "SELECT "
                        + column
                        + " FROM "
                        + quoted(layer)
                        + " WHERE "
                        + column
                        + " IS NOT NULL AND TRIM(CAST("
                        + column
                        + " AS TEXT)) <> ''"
                    )
                    while batch := rows.fetchmany(1024):
                        check_cancelled(cancelled)
                        for row in batch:
                            reject_hidden_assignment("IMB", {field: row[0]})
    except sqlite3.Error as exc:
        raise SceneError(
            "IMPORT_FAILED", reason="CONTEXT_PUBLIC_DATABASE_INVALID"
        ) from exc


def require_static_database(path):
    from .service import SceneError

    path = Path(path)
    if path.suffix.casefold() == ".gpkg" and any(
        Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise SceneError("IMPORT_FAILED", reason="SOURCE_DATABASE_ACTIVE")


def read_verified_frame(
    resource, path, files, hashes, *, max_features, cancelled=None, scratch_root=None
):
    import pyogrio

    from .service import SceneError, check_cancelled

    require_static_database(path)
    with tempfile.TemporaryDirectory(
        prefix="fiberweave-context-", dir=scratch_root
    ) as temporary:
        copied = Path(temporary) / path.name
        for original in files:
            check_cancelled(cancelled)
            target = Path(temporary) / original.name
            shutil.copy2(original, target)
            if _sha(target) != hashes[original.name]:
                raise SceneError(
                    "VERSION_CONFLICT", reason="SOURCE_CHANGED_DURING_COPY"
                )
        if path.suffix.casefold() == ".gpkg":
            layers = [str(x[0]) for x in pyogrio.list_layers(copied)]
            if any(
                "hidden_truth" in x.casefold() or "ground_truth" in x.casefold()
                for x in layers
            ):
                raise SceneError("INVALID_REQUEST", reason="PUBLIC_TRUTH_LEAKAGE")
            layer = resource.layer or (layers[0] if len(layers) == 1 else None)
            if layer is None or layer not in layers:
                raise SceneError("INVALID_REQUEST", reason="SOURCE_LAYER_REQUIRED")
            _reject_hidden_gpkg_fields(copied, layers, cancelled)
        else:
            layer = None
        check_cancelled(cancelled)
        frame = pyogrio.read_dataframe(
            copied, layer=layer, max_features=max_features + 1
        )
        require_static_database(path)
        if hashes != {p.name: _sha(p) for p in files}:
            raise SceneError("VERSION_CONFLICT", reason="SOURCE_CHANGED_DURING_PREVIEW")
        return frame, layer
