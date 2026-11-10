"""Owned runtime directories for converters with ASCII script restrictions."""

import tempfile
from contextlib import contextmanager
from pathlib import Path

from .service import SceneError


@contextmanager
def runtime_directory(root, *, require_ascii):
    path = Path(root)
    if path.is_symlink():
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_RUNTIME_PATH_UNSAFE")
    path = path.resolve()
    if require_ascii and not str(path).isascii():
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_ASCII_TEMP_REQUIRED")
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="fiberweave-converter-", dir=path
        ) as temporary:
            yield Path(temporary)
    except OSError as exc:
        raise SceneError(
            "IMPORT_FAILED", reason="CONVERSION_RUNTIME_TEMP_UNAVAILABLE"
        ) from exc
