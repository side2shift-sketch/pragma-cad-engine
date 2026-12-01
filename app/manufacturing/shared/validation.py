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
        total_q_sec = quotation.get("total_manufacturing_time_sec")
        if not _is_finite_number(cycle_sec) or cycle_sec < 0:
            issues.append("Estimated CNC cycle time per part is missing or negative.")
        elif not _is_finite_number(setup_sec) or setup_sec < 0:
            issues.append("Estimated CNC setup time is missing or negative.")
        elif (
            isinstance(qty, int)
            and qty >= 1
            and _is_finite_number(total_q_sec)
            and abs((setup_sec + cycle_sec * qty) - total_q_sec) > 0.2
        ):
            issues.append("Total CNC batch time is inconsistent with setup time, cycle time, and quantity.")
        else:
            checks_passed.append("manufacturing_time_consistent")

        mat = cost_est.get("material") or {}
        stock_mass = mat.get("stock_mass_g")
        if not mat.get("key"):
            issues.append("Selected CNC workpiece material is missing.")
        elif not _is_finite_number(stock_mass) or stock_mass <= 0:
            issues.append("Calculated raw stock mass is missing or non-positive.")
        else:
            checks_passed.append("material_consumption_consistent")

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
