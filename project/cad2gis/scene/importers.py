"""Read a materialized, verified copy of each registered static GIS input."""

import shutil
import tempfile
from pathlib import Path

from cad2gis.commands.adapters.survey import _sha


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
