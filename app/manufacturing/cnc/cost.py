import math
from pathlib import Path

import cadquery as cq

from app.manufacturing.cnc.timing import (
    estimate_cnc_time_from_shape,
    validate_material,
)


CNC_MATERIAL_RATES = {
    "aluminum_6061": {
        "label": "Aluminum 6061-T6",
        "density_g_per_cm3": 2.70,
        "stock_price_per_kg_inr": 450.0,
    },
    "brass_360": {
        "label": "Free-Machining Brass C360",
        "density_g_per_cm3": 8.50,
        "stock_price_per_kg_inr": 750.0,
    },
    "mild_steel": {
        "label": "Mild / Carbon Steel (1018/A36)",
        "density_g_per_cm3": 7.85,
        "stock_price_per_kg_inr": 140.0,
    },
    "stainless_steel_304": {
        "label": "Stainless Steel 304",
        "density_g_per_cm3": 7.93,
        "stock_price_per_kg_inr": 380.0,
    },
    "acetal_pom": {
        "label": "Acetal / Delrin (POM)",
        "density_g_per_cm3": 1.41,
        "stock_price_per_kg_inr": 520.0,
    },
}


DEFAULT_CNC_COST_SETTINGS = {
    "material_price_per_kg": None,
    "machine_rate_per_hour": 600.0,
    "setup_rate_per_hour": 500.0,
    "machine_power_kw": 4.5,
    "electricity_rate_per_kwh": 8.0,
    "tooling_cost_per_tool": 25.0,
    "labor_cost_per_part": 40.0,
    "additional_process_cost_per_part": 0.0,
    "overhead_percent": 15.0,
    "profit_margin_percent": 20.0,
}


def validate_quantity(quantity):
    """Validate production batch quantity as a positive integer."""

    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ValueError("Quantity must be an integer, not boolean or float.")
    if quantity < 1:
        raise ValueError("Quantity must be at least 1.")
    return quantity


def validate_cnc_cost_settings(settings=None):
    """
    Validate CNC machining cost configuration.

    Rejects unknown keys, booleans, non-numeric, non-finite, and negative values.
    `material_price_per_kg` may be None (uses material preset) or a non-negative number.
    """

    config = DEFAULT_CNC_COST_SETTINGS.copy()

    if settings is None:
        return config

    if not isinstance(settings, dict):
        raise ValueError("Settings must be a dictionary.")

    unknown_keys = set(settings) - set(DEFAULT_CNC_COST_SETTINGS)
    if unknown_keys:
        unknown = ", ".join(sorted(unknown_keys))
        raise ValueError(f"Unknown configuration setting(s): {unknown}")

    config.update(settings)

    for key, value in config.items():
        if key == "material_price_per_kg" and value is None:
            continue
        if isinstance(value, bool):
            raise ValueError(
                f"Setting '{key}' must be a numeric value, not boolean."
            )
        if not isinstance(value, (int, float)):
            raise ValueError(f"Setting '{key}' must be numeric.")
        if not math.isfinite(value):
            raise ValueError(f"Setting '{key}' must be a finite number.")
        if value < 0:
            raise ValueError(f"Setting '{key}' cannot be negative.")
        config[key] = float(value)

    return config


def _compute_unit_cost_breakdown(
    material_cost,
    cycle_hours,
    amortized_setup_hours,
    tooling_cost_per_part,
    config,
):
    """Compute an itemized per-part CNC cost breakdown for given time inputs."""

    machine_cost = cycle_hours * config["machine_rate_per_hour"]
    setup_cost = amortized_setup_hours * config["setup_rate_per_hour"]
    electricity_cost = (
        cycle_hours
        * config["machine_power_kw"]
        * config["electricity_rate_per_kwh"]
    )
    labor_cost = float(config["labor_cost_per_part"])
    additional_process_cost = float(config["additional_process_cost_per_part"])

    base_cost = (
        material_cost
        + machine_cost
        + setup_cost
        + electricity_cost
        + tooling_cost_per_part
        + labor_cost
        + additional_process_cost
    )
    overhead_cost = base_cost * config["overhead_percent"] / 100.0
    production_cost = base_cost + overhead_cost
    profit = production_cost * config["profit_margin_percent"] / 100.0
    selling_price = production_cost + profit

    return {
        "material_cost": round(material_cost, 2),
        "machine_cost": round(machine_cost, 2),
        "setup_cost_per_part": round(setup_cost, 2),
        "electricity_cost": round(electricity_cost, 2),
        "tooling_cost_per_part": round(tooling_cost_per_part, 2),
        "labor_cost": round(labor_cost, 2),
        "additional_process_cost_per_part": round(additional_process_cost, 2),
        "base_cost": round(base_cost, 2),
        "overhead_cost": round(overhead_cost, 2),
        "production_cost": round(production_cost, 2),
        "profit": round(profit, 2),
        "selling_price": round(selling_price, 2),
    }


def estimate_cnc_cost(
    machining_time_result,
    quantity=1,
    settings=None,
    stock_result=None,
):
    """
    Calculate preliminary CNC machining cost from `estimate_cnc_machining_time` output.

    When `stock_result` is provided (from `cnc.stock.resolve_stock_model`), uses the
    selected raw stock geometry volume for material procurement weight and cost while
    preserving all machining time, setup, labor, tooling, electricity, overhead, and
    profit formulas.
    """

    if not isinstance(machining_time_result, dict):
        raise ValueError("machining_time_result must be a dictionary.")

    for required_key in (
        "material",
        "setup_summary",
        "stock_and_bulk_summary",
        "time_breakdown",
    ):
        if required_key not in machining_time_result:
            raise ValueError(
                f"Missing required machining time field: {required_key}"
            )

    qty = validate_quantity(quantity)
    config = validate_cnc_cost_settings(settings)

    material_key_raw = machining_time_result["material"].get("key")
    material_key, _ = validate_material(material_key_raw)
    material_rate = CNC_MATERIAL_RATES[material_key]

    density_g_cm3 = material_rate.get("density_g_per_cm3")
    if (
        isinstance(density_g_cm3, bool)
        or not isinstance(density_g_cm3, (int, float))
        or not math.isfinite(density_g_cm3)
        or float(density_g_cm3) <= 0
    ):
        raise ValueError(
            f"Material density for '{material_key}' is missing or invalid."
        )
    density_g_cm3 = float(density_g_cm3)
    density_source = "pragma_material_preset"

    stock_summary = machining_time_result["stock_and_bulk_summary"]
    setup_summary = machining_time_result["setup_summary"]
    time_breakdown = machining_time_result["time_breakdown"]

    if stock_result is not None:
        if not isinstance(stock_result, dict):
            raise ValueError("stock_result must be a dictionary.")
        stock_volume_cm3 = float(stock_result["stock_volume_cm3"])
    else:
        stock_volume_cm3 = float(stock_summary["stock_volume_cm3"])

    if not math.isfinite(stock_volume_cm3) or stock_volume_cm3 <= 0:
        raise ValueError("Stock volume must be positive and finite.")

    cycle_sec = float(time_breakdown["cycle_time_per_part_sec"])
    setup_sec = float(time_breakdown["setup_time_sec"])
    if cycle_sec < 0 or setup_sec < 0:
        raise ValueError("Machining times cannot be negative.")

    distinct_tools = int(setup_summary.get("distinct_tool_count", 1))
    if distinct_tools < 0:
        raise ValueError("Distinct tool count cannot be negative.")

    if config["material_price_per_kg"] is not None:
        price_per_kg = float(config["material_price_per_kg"])
        price_source = "client_configured"
        legacy_price_source = "configured"
    else:
        preset_price = material_rate.get("stock_price_per_kg_inr")
        if (
            isinstance(preset_price, bool)
            or not isinstance(preset_price, (int, float))
            or not math.isfinite(preset_price)
            or float(preset_price) < 0
        ):
            raise ValueError(
                f"Material price per kg for '{material_key}' is missing or invalid."
            )
        price_per_kg = float(preset_price)
        price_source = "pragma_default_preset"
        legacy_price_source = "default_preset"

    stock_mass_g = stock_volume_cm3 * density_g_cm3
    stock_mass_kg = stock_mass_g / 1000.0
    material_cost = stock_mass_kg * price_per_kg

    part_volume_cm3 = (
        stock_result.get("finished_part_volume_cm3")
        if stock_result is not None
        else stock_summary.get("part_volume_cm3")
    )
    finished_mass_g = (
        round(float(part_volume_cm3) * density_g_cm3, 3)
        if part_volume_cm3 is not None
        else None
    )
    finished_mass_kg = (
        round((float(part_volume_cm3) * density_g_cm3) / 1000.0, 4)
        if part_volume_cm3 is not None
        else None
    )

    cycle_hours = cycle_sec / 3600.0
    amortized_setup_hours = (setup_sec / 3600.0) / qty
    tooling_cost_per_part = (distinct_tools * config["tooling_cost_per_tool"]) / qty

    nominal_breakdown = _compute_unit_cost_breakdown(
        material_cost=material_cost,
        cycle_hours=cycle_hours,
        amortized_setup_hours=amortized_setup_hours,
        tooling_cost_per_part=tooling_cost_per_part,
        config=config,
    )

    uncertainty_range = machining_time_result.get("uncertainty_range") or {}
    low_factor = float(uncertainty_range.get("low_factor", 1.0))
    high_factor = float(uncertainty_range.get("high_factor", 1.0))

    low_breakdown = _compute_unit_cost_breakdown(
        material_cost=material_cost,
        cycle_hours=cycle_hours * low_factor,
        amortized_setup_hours=amortized_setup_hours * low_factor,
        tooling_cost_per_part=tooling_cost_per_part,
        config=config,
    )
    high_breakdown = _compute_unit_cost_breakdown(
        material_cost=material_cost,
        cycle_hours=cycle_hours * high_factor,
        amortized_setup_hours=amortized_setup_hours * high_factor,
        tooling_cost_per_part=tooling_cost_per_part,
        config=config,
    )

    uncertainties = list(machining_time_result.get("uncertainties") or [])
    uncertainties.append(
        "CNC cost estimate is preliminary and uses baseline shop rates and "
        "raw stock billet pricing without supplier quotes or scrap credit."
    )

    resolved_settings = config.copy()
    resolved_settings["effective_material_price_per_kg"] = price_per_kg

    nominal_selling = nominal_breakdown["selling_price"]
    nominal_profit = nominal_breakdown["profit"]
    gross_margin_pct = (
        round((nominal_profit / nominal_selling) * 100.0, 2)
        if nominal_selling > 0
        else 0.0
    )
    parameter_provenance = {
        key: ("configured" if (settings and key in settings and settings[key] is not None) else "default")
        for key in config
    }

    if stock_result is not None:
        stock_analysis = {
            **stock_result,
            "stock_weight_kg": round(stock_mass_kg, 4),
            "finished_part_weight_kg": finished_mass_kg,
            "stock_material_cost": round(material_cost, 2),
            "currency": "INR",
            "material_density_g_cm3": density_g_cm3,
            "material_density_source": density_source,
            "material_price_per_kg": price_per_kg,
            "material_price_source": price_source,
        }
    else:
        part_vol = float(part_volume_cm3) if part_volume_cm3 is not None else None
        util_pct = (
            round((part_vol / stock_volume_cm3) * 100.0, 2)
            if part_vol is not None and stock_volume_cm3 > 0
            else None
        )
        waste_cm3 = (
            round(max(0.0, stock_volume_cm3 - part_vol), 3)
            if part_vol is not None
            else None
        )
        waste_pct = (
            round(max(0.0, ((stock_volume_cm3 - part_vol) / stock_volume_cm3) * 100.0), 2)
            if part_vol is not None and stock_volume_cm3 > 0
            else None
        )
        stock_analysis = {
            "stock_type": "legacy_bounding_box",
            "stock_dimensions_mm": dict(stock_summary.get("stock_dimensions_mm") or {}),
            "stock_volume_cm3": round(stock_volume_cm3, 3),
            "finished_part_volume_cm3": part_vol,
            "stock_weight_kg": round(stock_mass_kg, 4),
            "finished_part_weight_kg": finished_mass_kg,
            "material_utilization_percent": util_pct,
            "theoretical_waste_volume_cm3": waste_cm3,
            "theoretical_waste_percent": waste_pct,
            "stock_material_cost": round(material_cost, 2),
            "currency": "INR",
            "material_density_g_cm3": density_g_cm3,
            "material_density_source": density_source,
            "material_price_per_kg": price_per_kg,
            "material_price_source": price_source,
            "calculation_method": "legacy_bounding_box_allowance",
            "orientation_assumption": "axis_aligned_bounding_box_plus_allowance",
            "per_part_stock_status": "not_applicable_single_solid",
            "validation_status": "legacy_default_assumption",
            "validation_messages": [
                "No explicit stock model supplied; using bounding-box envelope with allowance."
            ],
            "assumptions": [
                "Geometric waste estimate does not include kerf, workholding allowance, or real CAM scrap."
            ],
        }

    return {
        "estimation_mode": "preliminary_heuristic",
        "currency": "INR",
        "quantity": qty,
        "material": {
            "key": material_key,
            "label": material_rate["label"],
            "density_g_per_cm3": density_g_cm3,
            "density_source": density_source,
            "stock_mass_g": round(stock_mass_g, 3),
            "stock_weight_kg": round(stock_mass_kg, 4),
            "finished_part_mass_g": finished_mass_g,
            "finished_part_weight_kg": finished_mass_kg,
            "stock_price_per_kg_inr": price_per_kg,
            "stock_price_source": legacy_price_source,
            "material_price_source": price_source,
        },
        "stock_analysis": stock_analysis,
        "manufacturing": {
            "cycle_time_per_part_sec": round(cycle_sec, 2),
            "setup_time_total_sec": round(setup_sec, 2),
            "amortized_setup_time_per_part_sec": round(setup_sec / qty, 2),
            "distinct_tool_count": distinct_tools,
            "setup_count": int(setup_summary.get("setup_count", 1)),
        },
        "cost_breakdown": nominal_breakdown,
        "pricing_model": {
            "currency": "INR",
            "markup_basis": "cost_plus_markup",
            "configured_profit_markup_percent": round(float(config["profit_margin_percent"]), 2),
            "effective_gross_margin_percent": gross_margin_pct,
            "overhead_basis": "percent_of_base_cost",
            "configured_overhead_percent": round(float(config["overhead_percent"]), 2),
            "machine_vs_machining_note": (
                "Machine operating cost covers cycle time at machine_rate_per_hour; "
                "setup cost covers one-time orientation setup amortized across quantity "
                "(no double counting)."
            ),
            "parameter_provenance": parameter_provenance,
        },
        "batch_summary": {
            "quantity": qty,
            "total_production_cost": round(
                nominal_breakdown["production_cost"] * qty, 2
            ),
            "total_selling_price": round(
                nominal_breakdown["selling_price"] * qty, 2
            ),
        },
        "uncertainty_range": {
            "time_low_factor": low_factor,
            "time_high_factor": high_factor,
            "unit_selling_price_range": [
                low_breakdown["selling_price"],
                high_breakdown["selling_price"],
            ],
            "batch_selling_price_range": [
                round(low_breakdown["selling_price"] * qty, 2),
                round(high_breakdown["selling_price"] * qty, 2),
            ],
        },
        "uncertainties": uncertainties,
        "settings_used": resolved_settings,
    }


def estimate_cnc_cost_from_shape(
    shape,
    material="aluminum_6061",
    quantity=1,
    time_settings=None,
    cost_settings=None,
    interpretation_config=None,
    stock_type=None,
    stock_dimensions=None,
    allow_multi_solid_stock_override=False,
):
    """Interpret, time-estimate, stock-resolve, and cost-estimate a CadQuery solid shape."""

    from app.manufacturing.cnc.engine import extract_step_geometry_summary
    from app.manufacturing.cnc.stock import resolve_stock_model

    time_result = estimate_cnc_time_from_shape(
        shape=shape,
        material=material,
        settings=time_settings,
        interpretation_config=interpretation_config,
    )
    geometry = extract_step_geometry_summary(shape)
    stock_result = resolve_stock_model(
        part_geometry=geometry,
        interpretation_result={"part_summary": {}},
        machining_time_result=time_result,
        stock_type=stock_type,
        stock_dimensions=stock_dimensions,
        allow_multi_solid_override=allow_multi_solid_stock_override,
    )
    return estimate_cnc_cost(
        machining_time_result=time_result,
        quantity=quantity,
        settings=cost_settings,
        stock_result=stock_result,
    )


def estimate_cnc_cost_from_step(
    file_path,
    material="aluminum_6061",
    quantity=1,
    time_settings=None,
    cost_settings=None,
    interpretation_config=None,
    stock_type=None,
    stock_dimensions=None,
    allow_multi_solid_stock_override=False,
):
    """Load a STEP/STP file and calculate its preliminary CNC manufacturing cost."""

    path = Path(file_path)

    if path.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("Only STEP (.step, .stp) files are supported")

    if not path.exists():
        raise FileNotFoundError(f"STEP file not found: {path}")

    imported = cq.importers.importStep(str(path))
    shape = imported.val()

    if shape is None:
        raise ValueError("STEP file contains no usable geometry")

    result = estimate_cnc_cost_from_shape(
        shape=shape,
        material=material,
        quantity=quantity,
        time_settings=time_settings,
        cost_settings=cost_settings,
        interpretation_config=interpretation_config,
        stock_type=stock_type,
        stock_dimensions=stock_dimensions,
        allow_multi_solid_stock_override=allow_multi_solid_stock_override,
    )
    result["file_name"] = path.name
    return result
