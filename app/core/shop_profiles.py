from typing import Any

from app.manufacturing.cnc.cost import (
    DEFAULT_CNC_COST_SETTINGS,
    validate_cnc_cost_settings,
)
from app.manufacturing.cnc.timing import (
    DEFAULT_MACHINING_TIME_SETTINGS,
    validate_machining_time_settings,
)


SHOP_PROFILES: dict[str, dict[str, Any]] = {
    "standard_workshop": {
        "label": "Standard Job-Shop Workshop",
        "description": (
            "Balanced 3-axis VMC CNC workshop and desktop FFF 3D printer "
            "using Pragma baseline shop rates."
        ),
        "machine_spec": {
            "machine_type": "3-Axis VMC Mill (Baseline Assumption)",
            "axes": 3,
            "controller": "Generic ISO / Fanuc-style (Assumed)",
            "source": "pragma_default_profile",
        },
        "printer_build_volume_mm": {"x": 250.0, "y": 210.0, "z": 210.0},
        "cnc_max_envelope_mm": {"x": 500.0, "y": 400.0, "z": 350.0},
        "time_settings": DEFAULT_MACHINING_TIME_SETTINGS.copy(),
        "cost_settings": DEFAULT_CNC_COST_SETTINGS.copy(),
    },
    "prototype_lab": {
        "label": "Rapid Prototype Lab",
        "description": (
            "Quick-turnaround prototyping lab with desktop FFF printer and "
            "compact benchtop CNC mill (lower setup time, gentler MRR)."
        ),
        "machine_spec": {
            "machine_type": "Benchtop 3-Axis CNC Mill (Baseline Assumption)",
            "axes": 3,
            "controller": "Generic Stepper / GRBL-class (Assumed)",
            "source": "pragma_default_profile",
        },
        "printer_build_volume_mm": {"x": 250.0, "y": 210.0, "z": 210.0},
        "cnc_max_envelope_mm": {"x": 250.0, "y": 200.0, "z": 150.0},
        "time_settings": {
            "base_job_setup_min": 5.0,
            "setup_time_per_orientation_min": 10.0,
            "base_milling_mrr_cm3_per_min": 10.0,
            "base_turning_mrr_cm3_per_min": 14.0,
            "base_drill_feed_mm_per_min": 140.0,
        },
        "cost_settings": {
            "machine_rate_per_hour": 450.0,
            "setup_rate_per_hour": 400.0,
            "machine_power_kw": 2.5,
            "tooling_cost_per_tool": 20.0,
            "labor_cost_per_part": 25.0,
        },
    },
    "production_job_shop": {
        "label": "Production CNC Job Shop",
        "description": (
            "Higher-power production VMC shop with larger machine envelope, "
            "faster cutting MRR, higher setup investment, and lower unit labor."
        ),
        "machine_spec": {
            "machine_type": "High-Speed Production VMC (Baseline Assumption)",
            "axes": 3,
            "controller": "Industrial CNC Controller (Assumed)",
            "source": "pragma_default_profile",
        },
        "printer_build_volume_mm": {"x": 300.0, "y": 300.0, "z": 300.0},
        "cnc_max_envelope_mm": {"x": 800.0, "y": 500.0, "z": 500.0},
        "time_settings": {
            "base_job_setup_min": 20.0,
            "setup_time_per_orientation_min": 20.0,
            "base_milling_mrr_cm3_per_min": 28.0,
            "base_turning_mrr_cm3_per_min": 38.0,
            "base_drill_feed_mm_per_min": 240.0,
            "facing_feed_mm_per_min": 900.0,
        },
        "cost_settings": {
            "machine_rate_per_hour": 950.0,
            "setup_rate_per_hour": 750.0,
            "machine_power_kw": 7.5,
            "tooling_cost_per_tool": 40.0,
            "labor_cost_per_part": 20.0,
        },
    },
}


def validate_shop_profile_name(profile_name: str) -> str:
    """Validate and normalize a shop capability profile key."""

    if not isinstance(profile_name, str) or not profile_name.strip():
        raise ValueError("shop_profile must be a non-empty string.")
    key = profile_name.strip().lower()
    if key not in SHOP_PROFILES:
        supported = ", ".join(sorted(SHOP_PROFILES))
        raise ValueError(
            f"Unsupported shop_profile '{profile_name}'. "
            f"Supported profiles: {supported}"
        )
    return key


def get_shop_profile(profile_name: str = "standard_workshop") -> dict[str, Any]:
    """Return validated time, cost, and machine-envelope settings for a shop profile."""

    key = validate_shop_profile_name(profile_name)
    raw = SHOP_PROFILES[key]

    return {
        "key": key,
        "label": raw["label"],
        "description": raw["description"],
        "machine_spec": dict(raw["machine_spec"]),
        "printer_build_volume_mm": dict(raw["printer_build_volume_mm"]),
        "cnc_max_envelope_mm": dict(raw["cnc_max_envelope_mm"]),
        "time_settings": validate_machining_time_settings(raw["time_settings"]),
        "cost_settings": validate_cnc_cost_settings(raw["cost_settings"]),
        "intelligence_overrides": {
            "printer_build_volume_mm": dict(raw["printer_build_volume_mm"]),
            "cnc_max_envelope_mm": dict(raw["cnc_max_envelope_mm"]),
        },
    }


def list_shop_profiles() -> dict[str, dict[str, Any]]:
    """Return all calibrated shop profiles keyed by profile identifier."""

    return {key: get_shop_profile(key) for key in SHOP_PROFILES}
