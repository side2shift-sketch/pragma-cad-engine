import math
from typing import Any


PRINTING_TRANSPARENCY_STATEMENT = (
    "Printing time and material consumption are estimated using the model and "
    "the configured slicing profile through PrusaSlicer."
)

CNC_TRANSPARENCY_STATEMENT = (
    "Machining time and cost are estimated using CAD geometry, detected features, "
    "inferred machining operations and Pragma's estimation model. Actual machining "
    "strategy, machine selection, tolerances and production conditions may change "
    "the final cost and time."
)

_GENERIC_BOILERPLATE_SUBSTRINGS = (
    "heuristic (mrr/feed-based) without cam toolpath",
    "preliminary and uses baseline shop rates",
    "only cylindrical features are interpreted",
    "not yet interpreted by this cylindrical feature layer",
)


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def check_bounding_envelope(
    dimensions_mm: dict[str, float] | None,
    envelope_mm: dict[str, float] | None,
    *,
    z_locked: bool = False,
    envelope_field: str = "envelope_mm",
) -> dict[str, Any]:
    """
    Check whether part dimensions fit inside a configured machine or printer envelope.

    When `z_locked=True` (FFF 3D printing build bed), XY may rotate on the build plate
    while Z height is checked against `envelope_mm['z']`. When `False` (CNC or generic),
    part axes are sorted so any 90-degree orientation fits if within sorted bounds.
    """

    if envelope_mm is None:
        return {"status": "not_configured", "fits": None}
    if not dimensions_mm:
        return {"status": "dimensions_missing", "fits": None}

    if z_locked:
        part_xy = sorted([float(dimensions_mm["x"]), float(dimensions_mm["y"])])
        bed_xy = sorted([float(envelope_mm["x"]), float(envelope_mm["y"])])
        fits = (
            part_xy[0] <= bed_xy[0] + 1e-6
            and part_xy[1] <= bed_xy[1] + 1e-6
            and float(dimensions_mm["z"]) <= float(envelope_mm["z"]) + 1e-6
        )
    else:
        part_sorted = sorted(float(dimensions_mm[a]) for a in ("x", "y", "z"))
        env_sorted = sorted(float(envelope_mm[a]) for a in ("x", "y", "z"))
        fits = all(p <= e + 1e-6 for p, e in zip(part_sorted, env_sorted))

    return {
        "status": "checked",
        "fits": fits,
        "part_dimensions_mm": dimensions_mm,
        envelope_field: envelope_mm,
    }


def filter_relevant_cnc_warnings(raw_warnings: list[str]) -> list[str]:
    """
    Separate part/feature-specific alerts from generic estimation disclaimers
    so routine clean quotes do not display unnecessary warning banners.
    """

    kept: list[str] = []
    seen: set[str] = set()
    for msg in raw_warnings:
        text = str(msg).strip()
        if not text:
            continue
        lowered = text.lower()
        if any(sub in lowered for sub in _GENERIC_BOILERPLATE_SUBSTRINGS):
            continue
        if text not in seen:
            seen.add(text)
            kept.append(text)
    return kept


def validate_workflow_estimate(result: dict[str, Any]) -> dict[str, Any]:
    """
    Validate internal consistency and completeness of a completed workflow result
    without mutating any engine outputs or cost formulas.
    """

    issues: list[str] = []
    checks_passed: list[str] = []

    workflow = result.get("workflow") or result.get("process")
    quotation = result.get("quotation") or {}
    geometry = result.get("geometry") or {}
    cost_est = result.get("cost_estimate") or {}

    # 1. Geometry completeness
    dims = geometry.get("dimensions_mm")
    vol = geometry.get("volume_mm3")
    area = geometry.get("surface_area_mm2")
    if (
        not isinstance(dims, dict)
        or not all(_is_finite_number(dims.get(ax)) and dims[ax] > 0 for ax in ("x", "y", "z"))
        or not _is_finite_number(vol)
        or vol < 0
        or not _is_finite_number(area)
        or area < 0
    ):
        issues.append("Geometry dimensions, volume, or surface area are incomplete or invalid.")
    else:
        checks_passed.append("geometry_complete")

    # 2. Quantity and currency consistency
    qty = cost_est.get("quantity")
    q_qty = quotation.get("quantity")
    currency = cost_est.get("currency")
    if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
        issues.append("Quantity is missing or invalid in the cost estimate.")
    elif q_qty is not None and q_qty != qty:
        issues.append("Quotation quantity does not match cost estimate quantity.")
    else:
        checks_passed.append("quantity_valid")

    if not isinstance(currency, str) or not currency.strip():
        issues.append("Estimate currency code is missing.")
    else:
        checks_passed.append("currency_present")

    # 3. Workflow-specific cost, breakdown, time, and material checks
    if workflow == "3d_printing":
        cb = cost_est.get("unit_cost_breakdown") or {}
        unit_price = cost_est.get("unit_selling_price")
        batch_price = cost_est.get("batch_selling_price")
        required_cb_keys = (
            "material_cost",
            "machine_cost",
            "electricity_cost",
            "labor_cost",
            "base_cost",
            "overhead_cost",
            "production_cost",
            "profit",
            "selling_price",
        )
        _check_cost_consistency(
            cb=cb,
            required_keys=required_cb_keys,
            unit_price=unit_price,
            batch_price=batch_price,
            qty=qty,
            issues=issues,
            checks_passed=checks_passed,
        )

        timing = result.get("estimated_print_time") or {}
        unit_sec = timing.get("unit_print_time_sec")
        total_sec = timing.get("total_print_time_sec")
        if not _is_finite_number(unit_sec) or unit_sec <= 0:
            issues.append("Estimated unit printing time is missing or non-positive.")
        elif not _is_finite_number(total_sec) or total_sec < unit_sec:
            issues.append("Total production print time is missing or smaller than unit time.")
        elif isinstance(qty, int) and qty >= 1 and abs((unit_sec * qty) - total_sec) > max(1.0, 0.05 * qty):
            issues.append("Total print time is inconsistent with unit print time and quantity.")
        else:
            checks_passed.append("manufacturing_time_consistent")

        mat = result.get("material_compatibility") or {}
        cons = result.get("material_consumption") or {}
        unit_wt = cons.get("unit_filament_weight_g")
        total_wt = cons.get("total_filament_weight_g")
        if not mat.get("material_key"):
            issues.append("Selected 3D printing material is missing.")
        elif not _is_finite_number(unit_wt) or unit_wt <= 0:
            issues.append("Slicer filament consumption weight is missing or invalid.")
        elif (
            isinstance(qty, int)
            and qty >= 1
            and (
                not _is_finite_number(total_wt)
                or abs((unit_wt * qty) - total_wt) > max(0.05, 0.01 * qty)
            )
        ):
            issues.append("Total filament weight is inconsistent with per-unit usage and quantity.")
        else:
            checks_passed.append("material_consumption_consistent")

    elif workflow == "cnc_machining":
        assembly_mode = result.get("assembly_mode")
        if assembly_mode in {"confirmed_per_part", "uncertain_manual_review"}:
            asm_res = result.get("assembly_analysis") or quotation.get("assembly_analysis") or {}
            val_status = asm_res.get("assembly_validation_status")
            if not asm_res:
                issues.append("Confirmed assembly analysis payload is missing.")
            elif val_status == "pending_user_classification":
                if asm_res.get("totals") is not None:
                    issues.append("Unclassified assembly must not emit calculated totals.")
                else:
                    checks_passed.append("assembly_manual_classification_honest")
            elif val_status == "failed_no_valid_parts":
                if asm_res.get("totals") is not None:
                    issues.append("Failed assembly with 0 valid parts must not emit totals.")
                else:
                    checks_passed.append("assembly_no_valid_parts_reported")
            else:
                totals = asm_res.get("totals") or {}
                parts = asm_res.get("parts") or []
                succ_parts = [p for p in parts if p.get("estimation_status") == "completed"]
                expected_sell = round(
                    sum(float((p.get("batch_summary") or {}).get("total_selling_price", 0.0)) for p in succ_parts),
                    2,
                )
                actual_sell = totals.get("total_selling_price")
                if not _is_finite_number(actual_sell) or abs(float(actual_sell) - expected_sell) > 0.1 * max(1, len(succ_parts)):
                    issues.append("Assembly total selling price is inconsistent with successful component totals.")
                else:
                    checks_passed.append("assembly_totals_consistent")
            return {
                "valid": len(issues) == 0,
                "status": "passed" if len(issues) == 0 else "attention_required",
                "issue_count": len(issues),
                "issues": issues,
                "checks_passed": checks_passed,
            }

        cb = cost_est.get("cost_breakdown") or {}
        batch_sum = cost_est.get("batch_summary") or {}
        unit_price = cb.get("selling_price")
        batch_price = batch_sum.get("total_selling_price")
        batch_qty = batch_sum.get("quantity")
        if isinstance(qty, int) and batch_qty is not None and batch_qty != qty:
            issues.append("Batch summary quantity does not match estimate quantity.")

        required_cb_keys = (
            "material_cost",
            "machine_cost",
            "setup_cost_per_part",
            "electricity_cost",
            "tooling_cost_per_part",
            "labor_cost",
            "base_cost",
            "overhead_cost",
            "production_cost",
            "profit",
            "selling_price",
        )
        if "additional_process_cost_per_part" in cb:
            add_cost = cb.get("additional_process_cost_per_part")
            if not _is_finite_number(add_cost) or float(add_cost) < 0:
                issues.append(
                    "Cost breakdown has an invalid additional process cost per part."
                )
        _check_cost_consistency(
            cb=cb,
            required_keys=required_cb_keys,
            unit_price=unit_price,
            batch_price=batch_price,
            qty=qty,
            issues=issues,
            checks_passed=checks_passed,
        )

        tb = (result.get("machining_time") or {}).get("time_breakdown") or {}
        cycle_sec = tb.get("cycle_time_per_part_sec")
        setup_sec = tb.get("setup_time_sec")
        add_sec = tb.get("additional_process_time_sec", 0.0)
        total_q_sec = quotation.get("total_manufacturing_time_sec")
        if not _is_finite_number(cycle_sec) or cycle_sec < 0:
            issues.append("Estimated CNC cycle time per part is missing or negative.")
        elif not _is_finite_number(setup_sec) or setup_sec < 0:
            issues.append("Estimated CNC setup time is missing or negative.")
        elif not _is_finite_number(add_sec) or add_sec < 0:
            issues.append("Additional CNC process time per part is invalid.")
        elif (
            isinstance(qty, int)
            and qty >= 1
            and _is_finite_number(total_q_sec)
            and abs((setup_sec + cycle_sec * qty) - total_q_sec) > 0.2
        ):
            issues.append("Total CNC batch time is inconsistent with setup time, cycle time, and quantity.")
        else:
            checks_passed.append("manufacturing_time_consistent")

        asm = geometry.get("assembly_analysis") or {}
        if asm.get("is_assembly") and geometry.get("solid_count"):
            solids_list = asm.get("solids") or []
            if not isinstance(solids_list, list) or (
                not asm.get("per_solid_truncated") and len(solids_list) != geometry["solid_count"]
            ):
                issues.append("Multi-solid assembly summary does not match reported solid count.")
            else:
                checks_passed.append("assembly_summary_consistent")

        mat = cost_est.get("material") or {}
        stock_mass = mat.get("stock_mass_g")
        if not mat.get("key"):
            issues.append("Selected CNC workpiece material is missing.")
        elif not _is_finite_number(stock_mass) or stock_mass <= 0:
            issues.append("Calculated raw stock mass is missing or non-positive.")
        else:
            checks_passed.append("material_consumption_consistent")

        stock_analysis = result.get("stock_analysis") or cost_est.get("stock_analysis")
        if isinstance(stock_analysis, dict) and stock_analysis:
            sv = stock_analysis.get("stock_volume_cm3")
            sw = stock_analysis.get("stock_weight_kg")
            sc = stock_analysis.get("stock_material_cost")
            util = stock_analysis.get("material_utilization_percent")
            waste = stock_analysis.get("theoretical_waste_percent")
            if not _is_finite_number(sv) or sv <= 0 or not _is_finite_number(sw) or sw < 0 or not _is_finite_number(sc) or sc < 0:
                issues.append("Raw stock analysis volume, weight, or cost contains invalid values.")
            elif util is not None and waste is not None and abs((float(util) + float(waste)) - 100.0) > 0.15:
                issues.append("Material utilization and theoretical waste percentages do not sum cleanly to 100%.")
            else:
                checks_passed.append("stock_analysis_consistent")

        machining_params = result.get("machining_parameters") or quotation.get("machining_parameters")
        if isinstance(machining_params, dict) and machining_params:
            ops = machining_params.get("operations") or []
            bad_param = False
            for op in ops:
                for pkey in ("cutting_speed", "spindle_speed", "feed_rate", "material_removal_rate"):
                    entry = op.get(pkey)
                    if isinstance(entry, dict) and entry.get("value") is not None:
                        v = entry["value"]
                        if not _is_finite_number(v) or float(v) <= 0:
                            bad_param = True
            if bad_param:
                issues.append("Machining parameter recommendation contains non-positive or non-finite values.")
            else:
                checks_passed.append("machining_parameters_consistent")

        machine_analysis = result.get("machine_analysis") or quotation.get("machine_analysis")
        if isinstance(machine_analysis, dict) and machine_analysis:
            valid_machine_statuses = {
                "passed",
                "constraint_exceeded",
                "incomplete_data",
                "not_evaluated",
                "manual_review_required",
            }
            if machine_analysis.get("validation_status") not in valid_machine_statuses:
                issues.append("Machine capability analysis reported an unrecognized validation_status.")
            else:
                checks_passed.append("machine_analysis_consistent")

    return {
        "valid": len(issues) == 0,
        "status": "passed" if len(issues) == 0 else "attention_required",
        "issue_count": len(issues),
        "issues": issues,
        "checks_passed": checks_passed,
    }


def _check_cost_consistency(
    *,
    cb: dict[str, Any],
    required_keys: tuple[str, ...],
    unit_price: Any,
    batch_price: Any,
    qty: Any,
    issues: list[str],
    checks_passed: list[str],
) -> None:
    missing_or_bad = [
        k
        for k in required_keys
        if not _is_finite_number(cb.get(k)) or float(cb[k]) < 0
    ]
    if missing_or_bad:
        issues.append(
            f"Cost breakdown is missing or has invalid values for: {', '.join(missing_or_bad)}."
        )
        return

    base_cost = float(cb["base_cost"])
    overhead = float(cb["overhead_cost"])
    prod_cost = float(cb["production_cost"])
    profit = float(cb["profit"])
    cb_selling = float(cb["selling_price"])

    if abs((base_cost + overhead) - prod_cost) > 0.03:
        issues.append("Cost breakdown production cost is inconsistent with base cost and overhead.")
    elif abs((prod_cost + profit) - cb_selling) > 0.03:
        issues.append("Cost breakdown selling price is inconsistent with production cost and profit.")
    else:
        checks_passed.append("cost_breakdown_arithmetic")

    if not _is_finite_number(unit_price) or float(unit_price) < 0:
        issues.append("Unit selling price is missing or negative.")
    elif abs(float(unit_price) - cb_selling) > 0.03:
        issues.append("Unit selling price does not match cost breakdown selling price.")
    elif not _is_finite_number(batch_price) or float(batch_price) < 0:
        issues.append("Total batch selling price is missing or negative.")
    elif (
        isinstance(qty, int)
        and qty >= 1
        and abs((float(unit_price) * qty) - float(batch_price)) > max(0.05, 0.02 * qty)
    ):
        issues.append("Total estimated price is inconsistent with unit price multiplied by quantity.")
    else:
        checks_passed.append("unit_and_batch_price_consistent")
