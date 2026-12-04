import json
from typing import Any

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile

from app.api.dependencies import get_orchestrator, get_storage, handle_analysis_submission
from app.core.config import (
    create_cnc_machine_profile,
    delete_cnc_machine_profile,
    list_configured_cnc_machines,
    update_cnc_machine_profile,
)
from app.manufacturing.cnc.engine import get_cnc_capabilities
from app.manufacturing.cnc.machine import resolve_machine_profile


router = APIRouter(prefix="/api/v1/cnc", tags=["CNC Machining Workflow"])


def _parse_stock_dimensions_query(
    *,
    stock_dimensions: str | None,
    stock_length_mm: float | None,
    stock_width_mm: float | None,
    stock_height_mm: float | None,
    stock_diameter_mm: float | None,
    stock_thickness_mm: float | None,
    stock_side_mm: float | None,
) -> dict[str, Any] | None:
    flat_map = {
        "length_mm": stock_length_mm,
        "width_mm": stock_width_mm,
        "height_mm": stock_height_mm,
        "diameter_mm": stock_diameter_mm,
        "thickness_mm": stock_thickness_mm,
        "side_mm": stock_side_mm,
    }
    flat_dims = {k: v for k, v in flat_map.items() if v is not None}

    if stock_dimensions is not None and stock_dimensions.strip():
        if flat_dims:
            raise HTTPException(
                status_code=400,
                detail="Provide either 'stock_dimensions' JSON or individual stock_*_mm query parameters, not both.",
            )
        try:
            parsed = json.loads(stock_dimensions)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid JSON in 'stock_dimensions' query parameter.",
            ) from exc
        if not isinstance(parsed, dict):
            raise HTTPException(
                status_code=400,
                detail="'stock_dimensions' must decode to a JSON object of dimensions in mm.",
            )
        return parsed

    return flat_dims or None


@router.get("/capabilities")
def cnc_capabilities(request: Request):
    """Return supported STEP formats, CNC materials, stock models, machines, shop profiles, and defaults."""

    caps = get_cnc_capabilities()
    caps["machines"] = list_configured_cnc_machines(get_storage(request))
    return caps


@router.get("/machines")
def list_cnc_machines(request: Request):
    """List available CNC machine profiles (built-in reference templates + persisted user profiles)."""

    machines = list_configured_cnc_machines(get_storage(request))
    return {
        "count": len(machines),
        "machines": machines,
    }


@router.get("/machines/{machine_id}")
def get_cnc_machine(request: Request, machine_id: str):
    """Retrieve details and completeness status for one CNC machine profile."""

    machines = list_configured_cnc_machines(get_storage(request))
    try:
        return resolve_machine_profile(machine_id, custom_profiles=machines)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/machines", status_code=201)
def create_cnc_machine(
    request: Request,
    payload: dict[str, Any] = Body(...),
):
    """Create and persist a new configurable CNC machine profile."""

    storage = get_storage(request)
    try:
        profile = create_cnc_machine_profile(storage, payload)
    except ValueError as exc:
        status_code = 409 if "Duplicate machine_id" in str(exc) else 400
        raise HTTPException(status_code=status_code, detail=str(exc))
    return profile


@router.put("/machines/{machine_id}")
def update_cnc_machine(
    request: Request,
    machine_id: str,
    payload: dict[str, Any] = Body(...),
):
    """Update and persist an existing user-configured CNC machine profile."""

    storage = get_storage(request)
    try:
        return update_cnc_machine_profile(storage, machine_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/machines/{machine_id}")
def remove_cnc_machine(request: Request, machine_id: str):
    """Delete a user-configured CNC machine profile."""

    storage = get_storage(request)
    try:
        removed = delete_cnc_machine_profile(storage, machine_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"deleted": True, "machine_id": removed["machine_id"]}


@router.post("/analyses")
async def submit_cnc_analysis(
    request: Request,
    file: UploadFile = File(...),
    material: str | None = None,
    quantity: int | None = None,
    shop_profile: str | None = None,
    machine_id: str | None = None,
    project_id: str | None = None,
    stock_type: str | None = None,
    stock_dimensions: str | None = None,
    stock_length_mm: float | None = None,
    stock_width_mm: float | None = None,
    stock_height_mm: float | None = None,
    stock_diameter_mm: float | None = None,
    stock_thickness_mm: float | None = None,
    stock_side_mm: float | None = None,
    stock_price_per_kg: float | None = None,
    assembly_plan: str | None = Form(default=None),
    assembly_plan_json: str | None = None,
    parameter_overrides: str | None = Form(default=None),
    parameter_overrides_json: str | None = None,
    mode: str = "sync",
):
    """
    Analyze an uploaded STEP/STP model using the dedicated CNC Machining workflow.

    Supports STEP (.step, .stp) files only, optional raw stock selection,
    optional confirmed multi-solid component grouping (`assembly_plan`), and
    optional cutting parameter/tool overrides (`parameter_overrides`).
    """

    raw_plan = assembly_plan if (assembly_plan is not None and assembly_plan.strip()) else assembly_plan_json
    parsed_assembly_plan: dict[str, Any] | None = None
    if raw_plan is not None and raw_plan.strip():
        try:
            parsed_obj = json.loads(raw_plan)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid JSON in 'assembly_plan' parameter.",
            ) from exc
        if not isinstance(parsed_obj, dict):
            raise HTTPException(
                status_code=400,
                detail="'assembly_plan' must decode to a JSON object.",
            )
        parsed_assembly_plan = parsed_obj

    raw_param_ovr = (
        parameter_overrides
        if (parameter_overrides is not None and parameter_overrides.strip())
        else parameter_overrides_json
    )
    parsed_parameter_overrides: dict[str, Any] | None = None
    if raw_param_ovr is not None and raw_param_ovr.strip():
        try:
            parsed_p = json.loads(raw_param_ovr)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid JSON in 'parameter_overrides' parameter.",
            ) from exc
        if not isinstance(parsed_p, dict):
            raise HTTPException(
                status_code=400,
                detail="'parameter_overrides' must decode to a JSON object.",
            )
        parsed_parameter_overrides = parsed_p

    parsed_dims = _parse_stock_dimensions_query(
        stock_dimensions=stock_dimensions,
        stock_length_mm=stock_length_mm,
        stock_width_mm=stock_width_mm,
        stock_height_mm=stock_height_mm,
        stock_diameter_mm=stock_diameter_mm,
        stock_thickness_mm=stock_thickness_mm,
        stock_side_mm=stock_side_mm,
    )

    orchestrator = get_orchestrator(request)
    return await handle_analysis_submission(
        file,
        mode,
        orchestrator.submit_cnc_analysis,
        material=material,
        quantity=quantity,
        shop_profile=shop_profile,
        machine_id=machine_id,
        project_id=project_id,
        stock_type=stock_type,
        stock_dimensions=parsed_dims,
        stock_price_per_kg=stock_price_per_kg,
        assembly_plan=parsed_assembly_plan,
        parameter_overrides=parsed_parameter_overrides,
    )
