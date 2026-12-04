import asyncio
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

SYNC_ANALYSIS_TIMEOUT_SEC = 120.0

from app.core.database import PlatformStorage
from app.manufacturing.orchestration.service import UnifiedAnalysisOrchestrator
from app.manufacturing.shared.file_validation import (
    PayloadTooLargeError,
    sanitize_error_message,
)


def get_storage(request: Request) -> PlatformStorage:
    """Resolve the active PlatformStorage instance from FastAPI app state."""

    storage = getattr(request.app.state, "platform_storage", None)
    if storage is None:
        storage = PlatformStorage()
        request.app.state.platform_storage = storage
    return storage


def get_orchestrator(request: Request) -> UnifiedAnalysisOrchestrator:
    """Resolve the active UnifiedAnalysisOrchestrator from FastAPI app state."""

    orch = getattr(request.app.state, "platform_orchestrator", None)
    if orch is None:
        orch = UnifiedAnalysisOrchestrator(get_storage(request))
        request.app.state.platform_orchestrator = orch
    return orch


def configure_platform_services(
    app: FastAPI,
    db_path: str | Path | None = None,
) -> tuple[PlatformStorage, UnifiedAnalysisOrchestrator]:
    """Attach or swap PlatformStorage and Orchestrator on the FastAPI app."""

    old_orch = getattr(app.state, "platform_orchestrator", None)
    if old_orch is not None:
        old_orch.shutdown()

    storage = PlatformStorage(db_path=db_path)
    orchestrator = UnifiedAnalysisOrchestrator(storage=storage)
    app.state.platform_storage = storage
    app.state.platform_orchestrator = orchestrator
    return storage, orchestrator


async def handle_analysis_submission(
    file: UploadFile,
    mode: str,
    submit_fn: Callable[..., dict[str, Any]],
    **kwargs: Any,
):
    """Shared sync/async job submission handler for printing, CNC, and intelligence routes."""

    file_bytes = await file.read()

    try:
        if mode == "sync":
            job = await asyncio.wait_for(
                run_in_threadpool(
                    submit_fn,
                    filename=file.filename,
                    file_bytes=file_bytes,
                    mode="sync",
                    **kwargs,
                ),
                timeout=SYNC_ANALYSIS_TIMEOUT_SEC,
            )
            if job["status"] == "failed":
                return JSONResponse(
                    status_code=400,
                    content={
                        "detail": job.get("error_detail") or "CAD analysis failed.",
                        "job": job,
                    },
                )
            return job

        job = submit_fn(
            filename=file.filename,
            file_bytes=file_bytes,
            mode=mode,
            **kwargs,
        )
        return JSONResponse(status_code=202, content=job)

    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=504,
            detail=(
                f"CAD analysis exceeded the {int(SYNC_ANALYSIS_TIMEOUT_SEC)}s synchronous processing limit. "
                "Try Background Job mode or inspect the model for excessive assembly complexity."
            ),
        )
    except PayloadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Analysis submission failed: {sanitize_error_message(str(exc))}",
        )
