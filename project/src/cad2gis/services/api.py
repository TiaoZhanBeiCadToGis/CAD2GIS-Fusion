"""Optional FastAPI factory. Install requirements-api.txt before using it."""

from __future__ import annotations

from pathlib import Path

from cad2gis.pipeline import CAD2GISPipeline
from cad2gis.settings import AppSettings


def create_app(config_path: Path):
    try:
        from fastapi import FastAPI, HTTPException
        from pydantic import BaseModel
    except ImportError as error:
        raise RuntimeError("请先安装 requirements-api.txt 后再启动 API。") from error

    app = FastAPI(title="CAD2GIS-Fusion", version="0.1.0")

    class ConvertRequest(BaseModel):
        input_file: str
        output_dir: str | None = None
        crs: str | None = None

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "profile": "ftth_v1"}

    @app.post("/convert")
    def convert(request: ConvertRequest) -> dict[str, object]:
        try:
            run_settings = AppSettings.load(config_path, crs=request.crs)
            result = CAD2GISPipeline(run_settings).run(Path(request.input_file), Path(request.output_dir) if request.output_dir else None)
            return result.as_dict()
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    return app


def create_default_app():
    """Uvicorn-friendly factory using the repository default configuration."""
    project_dir = Path(__file__).resolve().parents[3]
    return create_app(project_dir / "config" / "default_config.yaml")
