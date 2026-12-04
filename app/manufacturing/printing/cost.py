import math
import re


# --------------------------------------------------
# PRAGMA MANUFACTURING COST ENGINE (3D PRINTING)
# --------------------------------------------------

DEFAULT_SETTINGS = {
    "filament_price_per_gram": 1.50,
    "machine_rate_per_hour": 20.00,
    "machine_power_kw": 1.20,
    "electricity_rate_per_kwh": 8.00,
    "labor_cost": 10.00,
    "overhead_percent": 10.00,
    "profit_margin_percent": 20.00,
}


def validate_settings(settings=None):
    """
    Validate manufacturing cost configuration.

    Rules:
    - Settings must be a dictionary.
    - Unknown configuration keys are rejected.
    - Values must be numeric.
    - Boolean values are rejected.
    - Values must be finite.
    - Negative values are rejected.
    """

    config = DEFAULT_SETTINGS.copy()

    if settings is None:
        return config

    if not isinstance(settings, dict):
        raise ValueError("Settings must be a dictionary.")

    unknown_keys = set(settings) - set(DEFAULT_SETTINGS)

    if unknown_keys:
        unknown = ", ".join(sorted(unknown_keys))
        raise ValueError(
            f"Unknown configuration setting(s): {unknown}"
        )

    config.update(settings)

    for key, value in config.items():
        if isinstance(value, bool):
            raise ValueError(
                f"Setting '{key}' must be a numeric value, not boolean."
            )
        if not isinstance(value, (int, float)):
            raise ValueError(
                f"Setting '{key}' must be numeric."
            )
        if not math.isfinite(value):
            raise ValueError(
                f"Setting '{key}' must be a finite number."
            )
        if value < 0:
            raise ValueError(
                f"Setting '{key}' cannot be negative."
            )

    return config


def parse_print_time(time_string):
    """
    Convert PrusaSlicer time text into total seconds.

    Examples:
        '1h 20m' -> 4800
        '45m 30s' -> 2730
        '2d 3h 10m' -> 184200
    """

    if not isinstance(time_string, str):
        raise ValueError("Print time must be a string.")

    units = {
        "d": 86400,
        "h": 3600,
        "m": 60,
        "s": 1,
    }

    matches = re.findall(
        r"(\d+)\s*([dhms])",
        time_string.lower(),
    )

    if not matches:
        raise ValueError(
            f"Unable to parse print time: {time_string}"
        )

    return sum(
        int(value) * units[unit]
        for value, unit in matches
    )


def estimate_cost(manufacturing_data, settings=None):
    """
    Calculate manufacturing cost from PrusaSlicer metadata.

    Returns an itemized cost breakdown.
    """

    config = validate_settings(settings)

    required_fields = [
        "filament_weight_g",
        "print_time",
    ]

    for field in required_fields:
        if field not in manufacturing_data:
            raise ValueError(
                f"Missing manufacturing data: {field}"
            )

    filament_weight = float(
        manufacturing_data["filament_weight_g"]
    )

    if filament_weight < 0:
        raise ValueError(
            "Filament weight cannot be negative."
        )

    print_seconds = parse_print_time(
        manufacturing_data["print_time"]
    )

    print_hours = print_seconds / 3600

    material_cost = (
        filament_weight
        * config["filament_price_per_gram"]
    )

    machine_cost = (
        print_hours
        * config["machine_rate_per_hour"]
    )

    electricity_kwh = (
        print_hours
        * config["machine_power_kw"]
    )

    electricity_cost = (
        electricity_kwh
        * config["electricity_rate_per_kwh"]
    )

    labor_cost = float(config["labor_cost"])

    base_cost = (
        material_cost
        + machine_cost
        + electricity_cost
        + labor_cost
    )

    overhead_cost = (
        base_cost
        * config["overhead_percent"]
        / 100
    )

    cost_with_overhead = base_cost + overhead_cost

    profit = (
        cost_with_overhead
        * config["profit_margin_percent"]
        / 100
    )

    selling_price = cost_with_overhead + profit
    gross_margin_pct = (
        round((profit / selling_price) * 100.0, 2)
        if selling_price > 0
        else 0.0
    )
    parameter_provenance = {
        key: ("configured" if (settings and key in settings and settings[key] is not None) else "default")
        for key in config
    }

    return {
        "currency": "INR",
        "manufacturing": {
            "filament_weight_g": round(filament_weight, 3),
            "print_time_seconds": print_seconds,
            "print_time_hours": round(print_hours, 4),
        },
        "cost_breakdown": {
            "material_cost": round(material_cost, 2),
            "machine_cost": round(machine_cost, 2),
            "electricity_cost": round(electricity_cost, 2),
            "labor_cost": round(labor_cost, 2),
            "base_cost": round(base_cost, 2),
            "overhead_cost": round(overhead_cost, 2),
            "production_cost": round(cost_with_overhead, 2),
            "profit": round(profit, 2),
            "selling_price": round(selling_price, 2),
        },
        "pricing_model": {
            "currency": "INR",
            "markup_basis": "cost_plus_markup",
            "configured_profit_markup_percent": round(float(config["profit_margin_percent"]), 2),
            "effective_gross_margin_percent": gross_margin_pct,
            "overhead_basis": "percent_of_base_cost",
            "configured_overhead_percent": round(float(config["overhead_percent"]), 2),
            "machine_vs_machining_note": (
                "Machine operating cost covers PrusaSlicer estimated print time at machine_rate_per_hour."
            ),
            "parameter_provenance": parameter_provenance,
        },
        "settings_used": config,
    }
