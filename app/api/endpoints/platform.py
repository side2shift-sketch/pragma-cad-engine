from typing import Any

from fastapi import APIRouter, Body, File, HTTPException, Request, UploadFile

from app.api.dependencies import (
    get_orchestrator,
    get_storage,
    handle_analysis_submission,
)
from app.core.config import (
    get_effective_platform_config,
    validate_platform_overrides,
)
from app.core.database import validate_uuid_id
from app.manufacturing.orchestration.service import get_engine_capabilities
from app.manufacturing.shared.schemas import (
    PLATFORM_SCHEMA_VERSION,
    ProjectCreateRequest,
    ProjectUpdateRequest,
)


router = APIRouter(prefix="/api/v1", tags=["Platform Management & Comparison"])


@router.get("/health")
def platform_health(request: Request):
    """Report platform health, database connectivity, and engine availability."""

    storage = get_storage(request)
    try:
        storage.list_projects()
        db_ok = True
    except Exception:
        db_ok = False

    capabilities = get_engine_capabilities()
    return {
        "status": "healthy" if db_ok else "degraded",
        "service": "pragma-unified-platform",
        "schema_version": PLATFORM_SCHEMA_VERSION,
        "database_connected": db_ok,
        "capabilities": capabilities,
    }


@router.get("/engines")
def platform_engines(request: Request):
    """Inspect registered engines, supported formats, materials, and profiles."""

    cfg = get_effective_platform_config(get_storage(request))
    defaults = cfg["system_defaults"]
    return {
        **get_engine_capabilities(),
        "materials": defaults["materials"],
        "printing_materials": defaults["printing_materials"],
        "printer_profiles": defaults["printer_profiles"],
        "shop_profiles": {
            key: {
                "key": prof["key"],
                "label": prof["label"],
                "description": prof["description"],
                "printer_build_volume_mm": prof["printer_build_volume_mm"],
                "cnc_max_envelope_mm": prof["cnc_max_envelope_mm"],
            }
            for key, prof in defaults["shop_profiles"].items()
        },
        "application_intents": ["end_use", "prototype"],
    }


@router.get("/config")
def get_platform_config(request: Request):
    """Return system defaults, persisted user overrides, and effective configuration."""

    return get_effective_platform_config(get_storage(request))


@router.put("/config")
def update_platform_config(
    request: Request,
    payload: dict[str, Any] = Body(...),
):
    """Validate and persist platform user configuration overrides."""

    from app.core.config import list_configured_cnc_machines
    from app.manufacturing.cnc.machine import resolve_machine_profile

    storage = get_storage(request)
    try:
        cleaned = validate_platform_overrides(payload)
        if cleaned.get("default_cnc_machine_id") is not None:
            merged_machines = dict(list_configured_cnc_machines(storage))
            merged_machines.update(cleaned.get("cnc_machine_profiles") or {})
            resolve_machine_profile(
                cleaned["default_cnc_machine_id"],
                custom_profiles=merged_machines,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    storage.save_config_overrides(cleaned)
    return get_effective_platform_config(storage)


@router.post("/config/reset")
def reset_platform_config(request: Request):
    """Clear persisted user overrides and restore system defaults."""

    storage = get_storage(request)
    storage.clear_config_overrides()
    return get_effective_platform_config(storage)


@router.post("/analyses")
async def submit_platform_analysis(
    request: Request,
    file: UploadFile = File(...),
    material: str | None = None,
    quantity: int | None = None,
    application_intent: str | None = None,
    shop_profile: str | None = None,
    project_id: str | None = None,
    mode: str = "sync",
):
    """
    Submit a CAD file (.stl, .step, .stp) for cross-process Manufacturing
    Intelligence comparison.
    """

    orchestrator = get_orchestrator(request)
    return await handle_analysis_submission(
        file,
        mode,
        orchestrator.submit_analysis,
        material=material,
        quantity=quantity,
        application_intent=application_intent,
        shop_profile=shop_profile,
        project_id=project_id,
    )


@router.get("/analyses")
def list_platform_analyses(
    request: Request,
    limit: int = 20,
    offset: int = 0,
    status: str | None = None,
    file_type: str | None = None,
    workflow: str | None = None,
    project_id: str | None = None,
    search: str | None = None,
):
    """List persisted analysis history with pagination and filters."""

    storage = get_storage(request)
    try:
        return storage.list_jobs(
            limit=limit,
            offset=offset,
            status=status,
            file_type=file_type,
            workflow=workflow,
            project_id=project_id,
            search=search,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/analyses/{job_id}")
def get_platform_analysis_result(request: Request, job_id: str):
    """Retrieve the persisted result contract for a completed analysis."""

    storage = get_storage(request)
    try:
        job = storage.get_job(job_id, include_result=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if job is None:
        raise HTTPException(status_code=404, detail="Analysis job not found.")

    if job["status"] != "completed" or job.get("result") is None:
        raise HTTPException(
            status_code=409,
            detail=job.get("error_detail")
            or f"Analysis is in '{job['status']}' state and has no completed result.",
        )
    return job["result"]


@router.delete("/analyses/{job_id}")
def delete_platform_analysis(request: Request, job_id: str):
    """Delete a stored analysis record safely."""

    storage = get_storage(request)
    try:
        deleted = storage.delete_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not deleted:
        raise HTTPException(status_code=404, detail="Analysis job not found.")
    return {"status": "deleted", "job_id": validate_uuid_id(job_id, "job_id")}


@router.get("/jobs/{job_id}")
def get_platform_job(request: Request, job_id: str):
    """Retrieve job status, stage progress, errors, and completed result."""

    storage = get_storage(request)
    try:
        job = storage.get_job(job_id, include_result=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@router.post("/jobs/{job_id}/cancel")
def cancel_platform_job(request: Request, job_id: str):
    """Cancel a queued or active job where supported."""

    storage = get_storage(request)
    try:
        job = storage.cancel_job(job_id)
    except ValueError as exc:
        detail = str(exc)
        code = 409 if "cannot be cancelled" in detail else 400
        raise HTTPException(status_code=code, detail=detail)

    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@router.post("/projects", status_code=201)
def create_platform_project(request: Request, body: ProjectCreateRequest):
    """Create a project for grouping related CAD analyses."""

    storage = get_storage(request)
    try:
        return storage.create_project(name=body.name, description=body.description)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/projects")
def list_platform_projects(request: Request):
    """List all projects with analysis counts."""

    return {"projects": get_storage(request).list_projects()}


@router.get("/projects/{project_id}")
def get_platform_project(request: Request, project_id: str):
    """Retrieve project details and its analysis history."""

    storage = get_storage(request)
    try:
        project = storage.get_project(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return project


@router.patch("/projects/{project_id}")
def update_platform_project(
    request: Request,
    project_id: str,
    body: ProjectUpdateRequest,
):
    """Rename or update a project's description."""

    storage = get_storage(request)
    try:
        updated = storage.update_project(
            project_id,
            name=body.name,
            description=body.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return updated


@router.delete("/projects/{project_id}")
def delete_platform_project(request: Request, project_id: str):
    """Delete a project safely while preserving its analysis records."""

    storage = get_storage(request)
    try:
        deleted = storage.delete_project(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {
        "status": "deleted",
        "project_id": validate_uuid_id(project_id, "project_id"),
    }


@router.post("/projects/{project_id}/analyses/{job_id}")
def attach_analysis_to_project(request: Request, project_id: str, job_id: str):
    """Assign an existing analysis job to a project."""

    storage = get_storage(request)
    try:
        return storage.assign_job_to_project(project_id, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/projects/{project_id}/compare")
def compare_project_analyses(request: Request, project_id: str):
    """Compare completed analyses within a project side-by-side."""

    storage = get_storage(request)
    try:
        comparison = storage.get_project_analyses_for_comparison(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if comparison is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return comparison
