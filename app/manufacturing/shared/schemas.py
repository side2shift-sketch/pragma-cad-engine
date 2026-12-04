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


def _collect_missing_calibration_inputs(
    *,
    workflow: str,
    provenance: dict[str, Any] | None,
    envelope_check: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """List key shop/machine inputs currently relying on baseline Pragma defaults."""

    missing: list[dict[str, str]] = []
    if not isinstance(provenance, dict):
        return missing

    if workflow == "3d_printing":
        p_cost = provenance.get("printing_cost_settings") or {}
        if p_cost and all(src == "default" for src in p_cost.values()):
            missing.append(
                {
                    "key": "printing_cost_settings",
                    "status": "using_default",
                    "description": "3D printing machine, electricity, labor, overhead, and markup rates are using baseline Pragma defaults (not yet calibrated to shop actuals).",
                }
            )
    elif workflow == "cnc_machining":
        c_cost = provenance.get("cnc_cost_settings") or {}
        c_time = provenance.get("cnc_time_settings") or {}
        if c_cost and all(src == "default" for src in c_cost.values()):
            missing.append(
                {
                    "key": "cnc_cost_settings",
                    "status": "using_default",
                    "description": "CNC hourly machine, setup, tooling, labor, overhead, and markup rates are using baseline Pragma defaults.",
                }
            )
        if c_time and all(src == "default" for src in c_time.values()):
            missing.append(
                {
                    "key": "cnc_time_settings",
                    "status": "using_default",
                    "description": "CNC MRR, rapid positioning, setup, and tool-change parameters are using baseline Pragma defaults.",
                }
            )
        if isinstance(envelope_check, dict) and envelope_check.get("fits") is None:
            missing.append(
                {
                    "key": "cnc_machine_envelope",
                    "status": "not_configured",
                    "description": "No CNC machine work envelope is configured for dimensional fit checking.",
                }
            )
    return missing


def build_printing_workflow_result(
    *,
    job_record: dict[str, Any],
    file_info: dict[str, Any],
    printing_data: dict[str, Any],
    parameter_provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the dedicated 3D Printing workflow result payload."""

    mat = printing_data.get("material_compatibility") or {}
    cons = printing_data.get("material_consumption") or {}
    timing = printing_data.get("estimated_print_time") or {}
    cost = printing_data.get("cost_estimate") or {}
    pricing_model = cost.get("pricing_model") or {}
    qty = cost.get("quantity")
    env_check = (printing_data.get("printability") or {}).get("envelope_check")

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
        "cost_model": pricing_model,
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
                "Current 3D printing cost configuration (material, machine, electricity, labor, overhead, and cost-plus profit markup settings).",
            ],
        },
        "pricing_model": pricing_model,
        "parameter_provenance": parameter_provenance or {},
        "missing_inputs": _collect_missing_calibration_inputs(
            workflow="3d_printing",
            provenance=parameter_provenance,
            envelope_check=env_check,
        ),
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
    parameter_provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the dedicated CNC Machining workflow result payload."""

    geom = cnc_data.get("geometry") or {}

    # Phase 6.2 Confirmed / Manual-Review Multi-Solid Assembly Quotation Branch
    if cnc_data.get("confirmed_assembly") is not None:
        asm_result = cnc_data["confirmed_assembly"]
        totals = asm_result.get("totals") or {}
        val_status = asm_result.get("assembly_validation_status")
        cfg_qty = ((job_record.get("config") or {}).get("quantity")) or 1
        cfg_mat = ((job_record.get("config") or {}).get("material")) or "aluminum_6061"
        shop_label = (cnc_data.get("shop_profile") or {}).get("label") or "Standard Shop"

        quotation = {
            "process": "cnc_machining",
            "process_label": "CNC Machining (Multi-Solid Assembly)",
            "model_filename": file_info["filename"],
            "file_type": file_info["file_type"],
            "material_key": cfg_mat,
            "material_label": cfg_mat,
            "quantity": cfg_qty,
            "currency": totals.get("currency", "INR"),
            "unit_price": None,
            "total_price": totals.get("total_selling_price"),
            "is_partial_estimate": bool(asm_result.get("is_partial_estimate", False)),
            "unit_manufacturing_time_sec": None,
            "setup_time_sec": None,
            "total_manufacturing_time_sec": totals.get("total_estimated_machining_time_sec"),
            "total_manufacturing_time_basis": (
                "sum_of_confirmed_parts" if totals else None
            ),
            "material_consumption_summary": {
                "total_raw_stock_weight_kg": totals.get("total_raw_stock_weight_kg"),
            },
            "assembly_analysis": asm_result,
            "machine_analysis": cnc_data.get("machine_analysis"),
            "operations_summary": [],
        }

        transparency = {
            "basis_statement": CNC_TRANSPARENCY_STATEMENT,
            "how_calculated": {
                "title": "How this assembly estimate was calculated",
                "assumptions": list(asm_result.get("assumptions") or []) + [
                    f"Default shop rate context: {shop_label} unless overridden per component."
                ],
            },
            "parameter_provenance": parameter_provenance or {},
            "missing_inputs": _collect_missing_calibration_inputs(
                workflow="cnc_machining",
                provenance=parameter_provenance,
                envelope_check=cnc_data.get("envelope_check"),
            ),
        }

        warnings = filter_relevant_cnc_warnings(list(cnc_data.get("warnings") or []))
        result = {
            "schema_version": PLATFORM_SCHEMA_VERSION,
            "analysis_id": job_record["job_id"],
            "workflow": "cnc_machining",
            "process": "cnc_machining",
            "assembly_mode": cnc_data.get("assembly_mode", "confirmed_per_part"),
            "status": "completed",
            "metadata": {
                "created_at": job_record["created_at"],
                "started_at": job_record.get("started_at"),
                "completed_at": job_record.get("completed_at"),
                "project_id": job_record.get("project_id"),
                "engine": cnc_data["engine"],
                "shop_profile": cnc_data["shop_profile"],
                "machine_spec": cnc_data.get("machine_spec"),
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
            "machine_analysis": cnc_data.get("machine_analysis"),
            "geometry": geom,
            "assembly_analysis": asm_result,
            "feature_interpretation": None,
            "machining_time": None,
            "stock_analysis": None,
            "cost_estimate": {
                "currency": totals.get("currency", "INR"),
                "quantity": cfg_qty,
                "assembly_validation_status": val_status,
                "assembly_totals": totals or None,
            },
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

    interp = cnc_data.get("feature_interpretation") or {}
    part_sum = interp.get("part_summary") or {}
    op_sum = interp.get("operation_summary") or {}
    timing = cnc_data.get("machining_time") or {}
    tb = timing.get("time_breakdown") or {}
    time_model = timing.get("time_model") or {}
    cost = cnc_data.get("cost_estimate") or {}
    cb = cost.get("cost_breakdown") or {}
    pricing_model = cost.get("pricing_model") or {}
    batch = cost.get("batch_summary") or {}
    mat = cost.get("material") or {}
    stock_analysis = cnc_data.get("stock_analysis") or cost.get("stock_analysis") or {}
    qty = cost.get("quantity")
    asm = geom.get("assembly_analysis")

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
        "cost_model": pricing_model,
        "unit_manufacturing_time_sec": cycle_sec,
        "setup_time_sec": setup_sec,
        "total_manufacturing_time_sec": total_batch_time_sec,
        "total_manufacturing_time_basis": (
            "shared_setup_plus_unit_cycles" if total_batch_time_sec is not None else None
        ),
        "time_components": {
            "setup_time_sec": setup_sec,
            "tool_change_time_sec": tb.get("tool_change_time_sec"),
            "facing_time_sec": tb.get("facing_time_sec"),
            "bulk_roughing_time_sec": tb.get("bulk_roughing_time_sec"),
            "feature_cutting_time_sec": tb.get("feature_cutting_time_sec"),
            "operation_machining_time_sec": tb.get("operation_machining_time_sec"),
            "rapid_and_positioning_time_sec": tb.get("rapid_and_positioning_time_sec"),
            "additional_process_time_sec": tb.get("additional_process_time_sec", 0.0),
            "cycle_time_per_part_sec": cycle_sec,
            "total_production_time_sec": total_batch_time_sec,
            "time_model": time_model,
        },
        "material_consumption_summary": {
            "stock_mass_g": mat.get("stock_mass_g"),
            "stock_weight_kg": stock_analysis.get("stock_weight_kg") or mat.get("stock_weight_kg"),
            "finished_part_mass_g": mat.get("finished_part_mass_g"),
            "finished_part_weight_kg": stock_analysis.get("finished_part_weight_kg") or mat.get("finished_part_weight_kg"),
            "stock_volume_cm3": stock_analysis.get("stock_volume_cm3"),
            "finished_part_volume_cm3": stock_analysis.get("finished_part_volume_cm3"),
            "material_utilization_percent": stock_analysis.get("material_utilization_percent"),
            "theoretical_waste_percent": stock_analysis.get("theoretical_waste_percent"),
        },
        "stock_analysis": stock_analysis,
        "machining_parameters": cnc_data.get("machining_parameters"),
        "machine_analysis": cnc_data.get("machine_analysis"),
        "operations_summary": operations,
        "assembly_analysis": asm,
    }

    dims = geom.get("dimensions_mm") or {}
    feat_count = part_sum.get("cylindrical_feature_count", 0)
    ops_text = ", ".join(op.replace("_", " ") for op in operations)
    shop_label = (cnc_data.get("shop_profile") or {}).get("label") or "Standard Shop"
    stock_label = str(stock_analysis.get("stock_type") or "legacy_bounding_box").replace("_", " ")
    stock_method = str(stock_analysis.get("calculation_method") or "legacy_bounding_box_allowance").replace("_", " ")

    transparency = {
        "basis_statement": CNC_TRANSPARENCY_STATEMENT,
        "how_calculated": {
            "title": "How this estimate was calculated",
            "assumptions": [
                f"CAD geometry: {dims.get('x', '?')} × {dims.get('y', '?')} × {dims.get('z', '?')} mm solid from STEP model.",
                f"Detected features: {feat_count} cylindrical feature(s) interpreted from CAD surfaces.",
                f"Inferred operations: {ops_text}.",
                "Estimated machining time: single-part cycle time plus shared job setup time.",
                f"Selected material: {quotation['material_label']} using {stock_label} ({stock_method}).",
                f"Current cost configuration: {shop_label} machine, setup, tooling, labor, overhead, and cost-plus profit markup rates.",
            ],
        },
        "pricing_model": pricing_model,
        "time_model": time_model,
        "parameter_provenance": parameter_provenance or {},
        "missing_inputs": _collect_missing_calibration_inputs(
            workflow="cnc_machining",
            provenance=parameter_provenance,
            envelope_check=cnc_data.get("envelope_check"),
        ),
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
            "machine_spec": cnc_data.get("machine_spec"),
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
        "assembly_analysis": asm,
        "feature_interpretation": cnc_data["feature_interpretation"],
        "machining_time": cnc_data["machining_time"],
        "machining_parameters": cnc_data.get("machining_parameters"),
        "machine_analysis": cnc_data.get("machine_analysis"),
        "stock_analysis": stock_analysis,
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
