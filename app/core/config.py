from typing import Any

from app.core.database import PlatformStorage
from app.core.shop_profiles import (
    get_shop_profile,
    list_shop_profiles,
    validate_shop_profile_name,
)
from app.manufacturing.cnc.cost import (
    CNC_MATERIAL_RATES,
    DEFAULT_CNC_COST_SETTINGS,
    validate_cnc_cost_settings,
    validate_quantity,
)
from app.manufacturing.cnc.operations import DEFAULT_INTERPRETATION_CONFIG
from app.manufacturing.cnc.timing import (
    DEFAULT_MACHINING_TIME_SETTINGS,
    MATERIAL_MACHINABILITY_PRESETS,
    validate_machining_time_settings,
    validate_material,
)
from app.manufacturing.printing.cost import (
    DEFAULT_SETTINGS as DEFAULT_PRINTING_COST_SETTINGS,
    validate_settings as validate_printing_cost_settings,
)
from app.manufacturing.printing.engine import (
    PRINTING_MATERIALS,
    PRINTER_ENVELOPE_PRESETS,
    validate_printer_profile,
    validate_printing_material,
)


DEFAULT_PLATFORM_PREFERENCES: dict[str, Any] = {
    "default_material": "aluminum_6061",
    "default_printing_material": "pla_generic",
    "default_printer_profile": "default_unconfigured",
    "default_quantity": 1,
    "default_application_intent": "end_use",
    "default_shop_profile": None,
    "printing_cost_overrides": {},
    "cnc_time_overrides": {},
    "cnc_cost_overrides": {},
    "intelligence_overrides": {},
}


def get_system_defaults() -> dict[str, Any]:
    """Return read-only baseline configuration across all Pragma engines."""

    from app.manufacturing.intelligence.engine import DEFAULT_INTELLIGENCE_CONFIG

    cnc_materials = {
        key: {
            "label": CNC_MATERIAL_RATES[key]["label"],
            "machinability_factor": MATERIAL_MACHINABILITY_PRESETS[key][
                "machinability_factor"
            ],
            "density_g_per_cm3": CNC_MATERIAL_RATES[key]["density_g_per_cm3"],
            "stock_price_per_kg_inr": CNC_MATERIAL_RATES[key][
                "stock_price_per_kg_inr"
            ],
        }
        for key in CNC_MATERIAL_RATES
    }

    return {
        "preferences": {
            "default_material": DEFAULT_PLATFORM_PREFERENCES["default_material"],
            "default_printing_material": DEFAULT_PLATFORM_PREFERENCES[
                "default_printing_material"
            ],
            "default_printer_profile": DEFAULT_PLATFORM_PREFERENCES[
                "default_printer_profile"
            ],
            "default_quantity": DEFAULT_PLATFORM_PREFERENCES["default_quantity"],
            "default_application_intent": DEFAULT_PLATFORM_PREFERENCES[
                "default_application_intent"
            ],
            "default_shop_profile": DEFAULT_PLATFORM_PREFERENCES[
                "default_shop_profile"
            ],
        },
        "materials": cnc_materials,
        "printing_materials": PRINTING_MATERIALS,
        "printer_profiles": PRINTER_ENVELOPE_PRESETS,
        "shop_profiles": list_shop_profiles(),
        "printing_cost_settings": DEFAULT_PRINTING_COST_SETTINGS.copy(),
        "cnc_feature_interpretation": DEFAULT_INTERPRETATION_CONFIG.copy(),
        "cnc_time_settings": DEFAULT_MACHINING_TIME_SETTINGS.copy(),
        "cnc_cost_settings": DEFAULT_CNC_COST_SETTINGS.copy(),
        "intelligence_config": DEFAULT_INTELLIGENCE_CONFIG.copy(),
    }


def validate_platform_overrides(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate partial or full platform configuration overrides."""

    from app.manufacturing.intelligence.engine import (
        validate_application_intent,
        validate_intelligence_config,
    )

    if not isinstance(payload, dict):
        raise ValueError("Configuration update payload must be a dictionary.")

    unknown = set(payload) - set(DEFAULT_PLATFORM_PREFERENCES)
    if unknown:
        keys = ", ".join(sorted(unknown))
        raise ValueError(f"Unknown platform configuration key(s): {keys}")

    cleaned: dict[str, Any] = {}

    if "default_material" in payload:
        mat_key, _ = validate_material(payload["default_material"])
        cleaned["default_material"] = mat_key

    if "default_printing_material" in payload:
        pmat_key, _ = validate_printing_material(payload["default_printing_material"])
        cleaned["default_printing_material"] = pmat_key

    if "default_printer_profile" in payload:
        pprof_key, _ = validate_printer_profile(payload["default_printer_profile"])
        cleaned["default_printer_profile"] = pprof_key

    if "default_quantity" in payload:
        cleaned["default_quantity"] = validate_quantity(payload["default_quantity"])

    if "default_application_intent" in payload:
        cleaned["default_application_intent"] = validate_application_intent(
            payload["default_application_intent"]
        )

    if "default_shop_profile" in payload:
        prof = payload["default_shop_profile"]
        cleaned["default_shop_profile"] = (
            validate_shop_profile_name(prof) if prof is not None else None
        )

    if "printing_cost_overrides" in payload:
        raw = payload["printing_cost_overrides"]
        if not isinstance(raw, dict):
            raise ValueError("'printing_cost_overrides' must be a dictionary.")
        validate_printing_cost_settings(raw)
        cleaned["printing_cost_overrides"] = dict(raw)

    if "cnc_time_overrides" in payload:
        raw = payload["cnc_time_overrides"]
        if not isinstance(raw, dict):
            raise ValueError("'cnc_time_overrides' must be a dictionary.")
        validate_machining_time_settings(raw)
        cleaned["cnc_time_overrides"] = dict(raw)

    if "cnc_cost_overrides" in payload:
        raw = payload["cnc_cost_overrides"]
        if not isinstance(raw, dict):
            raise ValueError("'cnc_cost_overrides' must be a dictionary.")
        validate_cnc_cost_settings(raw)
        cleaned["cnc_cost_overrides"] = dict(raw)

    if "intelligence_overrides" in payload:
        raw = payload["intelligence_overrides"]
        if not isinstance(raw, dict):
            raise ValueError("'intelligence_overrides' must be a dictionary.")
        validate_intelligence_config(raw)
        cleaned["intelligence_overrides"] = dict(raw)

    return cleaned


def get_effective_platform_config(storage: PlatformStorage) -> dict[str, Any]:
    """Return system defaults, persisted user overrides, and resolved effective config."""

    from app.manufacturing.intelligence.engine import validate_intelligence_config

    defaults = get_system_defaults()
    raw_overrides = storage.get_config_overrides()
    try:
        overrides = validate_platform_overrides(raw_overrides)
    except ValueError:
        overrides = {}

    prefs = dict(defaults["preferences"])
    for key in (
        "default_material",
        "default_printing_material",
        "default_printer_profile",
        "default_quantity",
        "default_application_intent",
        "default_shop_profile",
    ):
        if key in overrides:
            prefs[key] = overrides[key]

    profile_name = prefs["default_shop_profile"]
    profile_data = get_shop_profile(profile_name) if profile_name else None

    effective_printing_cost = validate_printing_cost_settings(
        overrides.get("printing_cost_overrides") or None
    )

    merged_time = {}
    if profile_data:
        merged_time.update(profile_data["time_settings"])
    merged_time.update(overrides.get("cnc_time_overrides") or {})
    effective_cnc_time = validate_machining_time_settings(merged_time or None)

    merged_cost = {}
    if profile_data:
        merged_cost.update(profile_data["cost_settings"])
    merged_cost.update(overrides.get("cnc_cost_overrides") or {})
    effective_cnc_cost = validate_cnc_cost_settings(merged_cost or None)

    merged_intel = {}
    if profile_data:
        merged_intel.update(profile_data["intelligence_overrides"])
    merged_intel.update(overrides.get("intelligence_overrides") or {})
    effective_intel = validate_intelligence_config(merged_intel or None)

    return {
        "system_defaults": defaults,
        "user_overrides": overrides,
        "effective_config": {
            "preferences": prefs,
            "printing_cost_settings": effective_printing_cost,
            "cnc_time_settings": effective_cnc_time,
            "cnc_cost_settings": effective_cnc_cost,
            "intelligence_config": effective_intel,
        },
    }


def resolve_analysis_settings(
    storage: PlatformStorage,
    *,
    material: str | None = None,
    quantity: int | None = None,
    application_intent: str | None = None,
    shop_profile: str | None = None,
) -> dict[str, Any]:
    """
    Resolve effective settings for CNC or comparison workflows, combining persisted
    platform configuration, optional shop profile, and explicit per-request inputs.
    """

    from app.manufacturing.intelligence.engine import (
        validate_application_intent,
        validate_intelligence_config,
    )

    cfg_bundle = get_effective_platform_config(storage)
    overrides = cfg_bundle["user_overrides"]
    prefs = cfg_bundle["effective_config"]["preferences"]

    resolved_material, _ = validate_material(
        material if material is not None else prefs["default_material"]
    )
    resolved_qty = validate_quantity(
        quantity if quantity is not None else prefs["default_quantity"]
    )
    resolved_intent = validate_application_intent(
        application_intent
        if application_intent is not None
        else prefs["default_application_intent"]
    )

    chosen_profile = (
        shop_profile if shop_profile is not None else prefs["default_shop_profile"]
    )
    profile_data = (
        get_shop_profile(validate_shop_profile_name(chosen_profile))
        if chosen_profile is not None
        else None
    )

    printing_cost_overrides = overrides.get("printing_cost_overrides") or None

    merged_time: dict[str, Any] = {}
    if profile_data:
        merged_time.update(profile_data["time_settings"])
    merged_time.update(overrides.get("cnc_time_overrides") or {})

    merged_cost: dict[str, Any] = {}
    if profile_data:
        merged_cost.update(profile_data["cost_settings"])
    merged_cost.update(overrides.get("cnc_cost_overrides") or {})

    merged_intel: dict[str, Any] = {}
    if profile_data:
        merged_intel.update(profile_data["intelligence_overrides"])
    merged_intel.update(overrides.get("intelligence_overrides") or {})

    return {
        "material": resolved_material,
        "quantity": resolved_qty,
        "application_intent": resolved_intent,
        "shop_profile": (
            {"key": profile_data["key"], "label": profile_data["label"]}
            if profile_data
            else None
        ),
        "printing_cost_settings": (
            validate_printing_cost_settings(printing_cost_overrides)
            if printing_cost_overrides
            else None
        ),
        "cnc_time_settings": (
            validate_machining_time_settings(merged_time) if merged_time else None
        ),
        "cnc_cost_settings": (
            validate_cnc_cost_settings(merged_cost) if merged_cost else None
        ),
        "intelligence_config": (
            validate_intelligence_config(merged_intel) if merged_intel else None
        ),
    }


def resolve_printing_workflow_settings(
    storage: PlatformStorage,
    *,
    material: str | None = None,
    quantity: int | None = None,
    printer_profile: str | None = None,
) -> dict[str, Any]:
    """Resolve effective settings for the dedicated 3D Printing workflow."""

    cfg_bundle = get_effective_platform_config(storage)
    overrides = cfg_bundle["user_overrides"]
    prefs = cfg_bundle["effective_config"]["preferences"]

    mat_key, _ = validate_printing_material(
        material if material is not None else prefs["default_printing_material"]
    )
    qty = validate_quantity(
        quantity if quantity is not None else prefs["default_quantity"]
    )
    prof_key, _ = validate_printer_profile(
        printer_profile
        if printer_profile is not None
        else prefs["default_printer_profile"]
    )

    printing_cost_overrides = overrides.get("printing_cost_overrides") or None
    return {
        "material": mat_key,
        "quantity": qty,
        "printer_profile": prof_key,
        "printing_cost_settings": (
            validate_printing_cost_settings(printing_cost_overrides)
            if printing_cost_overrides
            else None
        ),
    }
