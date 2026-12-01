from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.dependencies import configure_platform_services
from app.api.endpoints import cnc, legacy, platform, printing


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


def register_application(app: FastAPI, db_path: str | Path | None = None) -> None:
    """Register platform services, API routers, legacy routes, and frontend assets."""

    configure_platform_services(app, db_path=db_path)

    app.include_router(legacy.router)
    app.include_router(printing.router)
    app.include_router(cnc.router)
    app.include_router(platform.router)

    if FRONTEND_DIR.exists():
        app.mount(
            "/ui/static",
            StaticFiles(directory=str(FRONTEND_DIR)),
            name="pragma_ui_static",
        )

        @app.get("/ui", include_in_schema=False)
        def serve_platform_ui():
            return FileResponse(str(FRONTEND_DIR / "index.html"))
