from typing import Any

from pydantic import BaseModel, Field

from app.manufacturing.shared.validation import (
    CNC_TRANSPARENCY_STATEMENT,
    PRINTING_TRANSPARENCY_STATEMENT,
    filter_relevant_cnc_warnings,
    validate_workflow_estimate,
)


PLATFORM_SCHEMA_VERSION = "4.0.0"


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class ProjectUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


def build_unified_platform_result(
    *,
    job_record: dict[str, Any],
    file_info: dict[str, Any],
    geometry_summary: dict[str, Any] | None,
    printing_raw: dict[str, Any] | None,
    cnc_raw: dict[str, Any] | None,
    intelligence_result: dict[str, Any],
    shop_profile: dict[str, str] | None = None,
    errors: list[str] | None = None,
) -> dict[str, Any]:
    """
    Build the standardized Phase 4 Unified Platform Result Contract.

    Preserves None/unavailable states whenever an engine could not run instead
    of substituting fabricated zero metrics.
    """

    processes_list = intelligence_result["comparison"]["processes"]
    p3d_entry = next(p for p in processes_list if p["process"] == "3d_printing")
    cnc_entry = next(p for p in processes_list if p["process"] == "cnc_machining")

    p3d_avail = bool(p3d_entry["available"])
    cnc_avail = bool(cnc_entry["available"])

    p3d_summary = p3d_entry["summary"]
    cnc_summary = cnc_entry["summary"]

    printing_section: dict[str, Any]
    if p3d_avail:
        printing_section = {
            "available": True,
            "engine": p3d_summary.get("engine"),
            "manufacturing_data": (printing_raw or {}).get("manufacturing_data"),
            "cost_estimate": (printing_raw or {}).get("cost_estimate"),
            "summary": p3d_summary,
        }
    else:
        printing_section = {
            "available": False,
            "reason": p3d_summary.get("unavailable_reason"),
            "manufacturing_data": None,
            "cost_estimate": None,
            "summary": None,
        }

    cnc_section: dict[str, Any]
    if cnc_avail:
        cnc_section = {
            "available": True,
            "engine": cnc_summary.get("engine"),
            "feature_interpretation": (cnc_raw or {}).get(
                "feature_interpretation"
            ),
            "machining_time": (cnc_raw or {}).get("machining_time"),
            "cost_estimate": (cnc_raw or {}).get("cost_estimate"),
            "summary": cnc_summary,
        }
    else:
        cnc_section = {
            "available": False,
            "reason": cnc_summary.get("unavailable_reason"),
            "feature_interpretation": None,
            "machining_time": None,
            "cost_estimate": None,
            "summary": None,
        }

    limitations = list(intelligence_result.get("uncertainties") or [])
    if not any("quotation" in item.lower() for item in limitations):
        limitations.insert(
            0,
            "All estimates are heuristic engineering indicators, not binding supplier quotations.",
        )

    return {
        "schema_version": PLATFORM_SCHEMA_VERSION,
        "analysis_id": job_record["job_id"],
        "status": "completed",
        "metadata": {
            "created_at": job_record["created_at"],
            "started_at": job_record.get("started_at"),
            "completed_at": job_record.get("completed_at"),
            "project_id": job_record.get("project_id"),
            "shop_profile": shop_profile,
            "estimation_disclaimer": intelligence_result.get(
                "estimation_disclaimer"
            ),
        },
        "job": {
            "job_id": job_record["job_id"],
            "status": job_record["status"],
            "current_stage": job_record["current_stage"],
            "completed_stages": job_record["completed_stages"],
            "error": job_record.get("error_detail"),
        },
        "file": {
            "filename": file_info["filename"],
            "file_type": file_info["file_type"],
            "file_size_bytes": file_info["file_size_bytes"],
            "file_hash_sha256": file_info["file_hash"],
        },
        "geometry": geometry_summary
        or {
            "dimensions_mm": None,
            "volume_mm3": None,
            "surface_area_mm2": None,
            "topology": None,
            "mesh_quality": None,
        },
        "processes": {
            "availability": {
                "3d_printing": {
                    "available": p3d_avail,
                    "reason": None if p3d_avail else p3d_summary.get("unavailable_reason"),
                },
                "cnc_machining": {
                    "available": cnc_avail,
                    "reason": None if cnc_avail else cnc_summary.get("unavailable_reason"),
                },
            },
            "3d_printing": printing_section,
            "cnc_machining": cnc_section,
        },
        "intelligence": {
            "material": intelligence_result["material"],
            "quantity": intelligence_result["quantity"],
            "suitability": intelligence_result["suitability"],
            "cost_comparison": intelligence_result["comparison"]["cost_comparison"],
            "time_comparison": intelligence_result["comparison"]["time_comparison"],
            "recommendation": intelligence_result["recommendation"],
        },
        "warnings": list(intelligence_result.get("warnings") or []),
        "limitations": limitations,
        "errors": list(errors or []),
    }


def build_printing_workflow_result(
    *,
    job_record: dict[str, Any],
    file_info: dict[str, Any],
    printing_data: dict[str, Any],
) -> dict[str, Any]:
    """Build the dedicated 3D Printing workflow result payload."""

    mat = printing_data.get("material_compatibility") or {}
    cons = printing_data.get("material_consumption") or {}
    timing = printing_data.get("estimated_print_time") or {}
    cost = printing_data.get("cost_estimate") or {}
    qty = cost.get("quantity")

    quotation = {
        "process": "3d_printing",
        "process_label": "3D Printing",
        "model_filename": file_info["filename"],
        "file_type": file_info["file_type"],
        "material_key": mat.get("material_key"),
        "material_label": mat.get("material_label") or mat.get("material_key"),
        "quantity": qty,
        "currency": cost.get("currency", "INR"),
        "unit_price": cost.get("unit_selling_price"),
        "total_price": cost.get("batch_selling_price"),
        "unit_manufacturing_time_sec": timing.get("unit_print_time_sec"),
        "unit_manufacturing_time_text": timing.get("unit_print_time_text"),
        "setup_time_sec": None,
        "total_manufacturing_time_sec": timing.get("total_print_time_sec"),
        "total_manufacturing_time_basis": "linear_unit_time",
        "material_consumption_summary": {
            "unit_weight_g": cons.get("unit_filament_weight_g"),
            "total_weight_g": cons.get("total_filament_weight_g"),
            "filament_length_mm": cons.get("filament_length_mm"),
        },
        "operations_summary": [mat.get("slicer_profile")] if mat.get("slicer_profile") else [],
    }

    unit_wt = cons.get("unit_filament_weight_g")
    unit_time_label = timing.get("unit_print_time_text") or (
        f"{timing.get('unit_print_time_sec')} s"
        if timing.get("unit_print_time_sec") is not None
        else "N/A"
    )
    transparency = {
        "basis_statement": PRINTING_TRANSPARENCY_STATEMENT,
        "how_calculated": {
            "title": "How this estimate was calculated",
            "assumptions": [
                f"Slicer-derived print time: {unit_time_label} per unit via PrusaSlicer ({mat.get('slicer_profile') or 'configured profile'}).",
                f"Slicer-derived material consumption: {unit_wt} g per unit."
                if unit_wt is not None
                else "Slicer-derived filament consumption from the configured slicing profile.",
                f"Selected material: {quotation['material_label']}.",
                "Current 3D printing cost configuration (material, machine, electricity, labor, overhead, and profit settings).",
            ],
        },
    }

    warnings = list(printing_data.get("warnings") or [])
    result = {
        "schema_version": PLATFORM_SCHEMA_VERSION,
        "analysis_id": job_record["job_id"],
        "workflow": "3d_printing",
        "process": "3d_printing",
        "status": "completed",
        "metadata": {
            "created_at": job_record["created_at"],
            "started_at": job_record.get("started_at"),
            "completed_at": job_record.get("completed_at"),
            "project_id": job_record.get("project_id"),
            "engine": printing_data["engine"],
        },
        "job": {
            "job_id": job_record["job_id"],
            "status": job_record["status"],
            "current_stage": job_record["current_stage"],
            "completed_stages": job_record["completed_stages"],
            "error": job_record.get("error_detail"),
        },
        "file": {
            "filename": file_info["filename"],
            "file_type": file_info["file_type"],
            "file_size_bytes": file_info["file_size_bytes"],
            "file_hash_sha256": file_info["file_hash"],
        },
        "quotation": quotation,
        "transparency": transparency,
        "geometry": printing_data["geometry"],
        "topology": printing_data["topology"],
        "quality_assessment": printing_data["quality_assessment"],
        "printability": printing_data["printability"],
        "material_compatibility": printing_data["material_compatibility"],
        "material_consumption": printing_data["material_consumption"],
        "estimated_print_time": printing_data["estimated_print_time"],
        "cost_estimate": printing_data["cost_estimate"],
        "manufacturing_data": printing_data["manufacturing_data"],
        "warnings": warnings,
        "limitations": printing_data["limitations"],
    }
    validation = validate_workflow_estimate(result)
    result["validation"] = validation
    if not validation["valid"]:
        warnings.append(
            "Estimate consistency check flagged missing or inconsistent values; please review the breakdown details."
        )
    return result


def build_cnc_workflow_result(
    *,
    job_record: dict[str, Any],
    file_info: dict[str, Any],
    cnc_data: dict[str, Any],
) -> dict[str, Any]:
    """Build the dedicated CNC Machining workflow result payload."""

    geom = cnc_data.get("geometry") or {}
    interp = cnc_data.get("feature_interpretation") or {}
    part_sum = interp.get("part_summary") or {}
    op_sum = interp.get("operation_summary") or {}
    timing = cnc_data.get("machining_time") or {}
    tb = timing.get("time_breakdown") or {}
    cost = cnc_data.get("cost_estimate") or {}
    cb = cost.get("cost_breakdown") or {}
    batch = cost.get("batch_summary") or {}
    mat = cost.get("material") or {}
    qty = cost.get("quantity")

    cycle_sec = tb.get("cycle_time_per_part_sec")
    setup_sec = tb.get("setup_time_sec")
    total_batch_time_sec = (
        round(float(setup_sec) + float(cycle_sec) * qty, 2)
        if isinstance(qty, int)
        and qty >= 1
        and isinstance(cycle_sec, (int, float))
        and isinstance(setup_sec, (int, float))
        else None
    )

    operations = list((op_sum.get("primary_operation_counts") or {}).keys())
    if not operations:
        operations = ["bulk_facing_and_roughing"]

    price_range = (cost.get("uncertainty_range") or {}).get("unit_selling_price_range")
    batch_range = (cost.get("uncertainty_range") or {}).get("batch_selling_price_range")

    quotation = {
        "process": "cnc_machining",
        "process_label": "CNC Machining",
        "model_filename": file_info["filename"],
        "file_type": file_info["file_type"],
        "material_key": mat.get("key"),
        "material_label": mat.get("label") or mat.get("key"),
        "quantity": qty,
        "currency": cost.get("currency", "INR"),
        "unit_price": cb.get("selling_price"),
        "total_price": batch.get("total_selling_price"),
        "unit_price_range": price_range,
        "total_price_range": batch_range,
        "unit_manufacturing_time_sec": cycle_sec,
        "setup_time_sec": setup_sec,
        "total_manufacturing_time_sec": total_batch_time_sec,
        "total_manufacturing_time_basis": (
            "shared_setup_plus_unit_cycles" if total_batch_time_sec is not None else None
        ),
        "material_consumption_summary": {
            "stock_mass_g": mat.get("stock_mass_g"),
            "finished_part_mass_g": mat.get("finished_part_mass_g"),
        },
        "operations_summary": operations,
    }

    dims = geom.get("dimensions_mm") or {}
    feat_count = part_sum.get("cylindrical_feature_count", 0)
    ops_text = ", ".join(op.replace("_", " ") for op in operations)
    shop_label = (cnc_data.get("shop_profile") or {}).get("label") or "Standard Shop"

    transparency = {
        "basis_statement": CNC_TRANSPARENCY_STATEMENT,
        "how_calculated": {
            "title": "How this estimate was calculated",
            "assumptions": [
                f"CAD geometry: {dims.get('x', '?')} × {dims.get('y', '?')} × {dims.get('z', '?')} mm solid from STEP model.",
                f"Detected features: {feat_count} cylindrical feature(s) interpreted from CAD surfaces.",
                f"Inferred operations: {ops_text}.",
                "Estimated machining time: single-part cycle time plus shared job setup time.",
                f"Selected material: {quotation['material_label']} (raw stock envelope estimation).",
                f"Current cost configuration: {shop_label} machine, setup, tooling, labor, overhead, and margin rates.",
            ],
        },
    }

    warnings = filter_relevant_cnc_warnings(list(cnc_data.get("warnings") or []))
    if feat_count == 0 and not any("cylindrical" in w.lower() for w in warnings):
        warnings.append(
            "No cylindrical holes or bosses were detected; estimate reflects bulk stock facing and roughing."
        )

    result = {
        "schema_version": PLATFORM_SCHEMA_VERSION,
        "analysis_id": job_record["job_id"],
        "workflow": "cnc_machining",
        "process": "cnc_machining",
        "status": "completed",
        "metadata": {
            "created_at": job_record["created_at"],
            "started_at": job_record.get("started_at"),
            "completed_at": job_record.get("completed_at"),
            "project_id": job_record.get("project_id"),
            "engine": cnc_data["engine"],
            "shop_profile": cnc_data["shop_profile"],
        },
        "job": {
            "job_id": job_record["job_id"],
            "status": job_record["status"],
            "current_stage": job_record["current_stage"],
            "completed_stages": job_record["completed_stages"],
            "error": job_record.get("error_detail"),
        },
        "file": {
            "filename": file_info["filename"],
            "file_type": file_info["file_type"],
            "file_size_bytes": file_info["file_size_bytes"],
            "file_hash_sha256": file_info["file_hash"],
        },
        "quotation": quotation,
        "transparency": transparency,
        "envelope_check": cnc_data["envelope_check"],
        "geometry": cnc_data["geometry"],
        "feature_interpretation": cnc_data["feature_interpretation"],
        "machining_time": cnc_data["machining_time"],
        "cost_estimate": cnc_data["cost_estimate"],
        "warnings": warnings,
        "limitations": cnc_data["limitations"],
    }
    validation = validate_workflow_estimate(result)
    result["validation"] = validation
    if not validation["valid"]:
        warnings.append(
            "Estimate consistency check flagged missing or inconsistent values; please review the breakdown details."
        )
    return result
