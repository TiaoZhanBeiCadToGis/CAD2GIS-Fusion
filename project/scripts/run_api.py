"""Start the optional local API from the project virtual environment."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "src"))


def main() -> int:
    import uvicorn

    uvicorn.run("cad2gis.services.api:create_default_app", factory=True, host="127.0.0.1", port=8000, reload=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
