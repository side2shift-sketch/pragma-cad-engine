import math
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
from app.manufacturing.cnc.machine import (
    list_all_machine_profiles,
    resolve_machine_profile,
    validate_machine_profile,
    validate_machine_profiles_map,
)
from app.manufacturing.cnc.operations import (
    DEFAULT_INTERPRETATION_CONFIG,
    validate_interpretation_config,
)
from app.manufacturing.cnc.stock import ALL_VALID_STOCK_TYPES, validate_stock_spec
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
    "default_stock_type": None,
    "default_cnc_machine_id": None,
    "printing_cost_overrides": {},
    "cnc_time_overrides": {},
    "cnc_cost_overrides": {},
    "cnc_interpretation_overrides": {},
    "cnc_cutting_data_overrides": {},
    "cnc_machine_profiles": {},
    "intelligence_overrides": {},
    "custom_cnc_machine": None,
}


def _validate_cutting_data_overrides(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("'cnc_cutting_data_overrides' must be a dictionary.")
    allowed_fields = {
        "vc_m_per_min",
        "fz_mm_per_tooth",
        "f_rev_mm_per_rev",
        "ap_mm",
        "ap_factor_of_d",
        "ae_factor_of_d",
        "recommended_teeth",
        "specific_cutting_energy_n_per_mm2",
        "coating",
        "conditions",
        "source",
    }
    cleaned: dict[str, Any] = {}
    for mat_key, ops_map in raw.items():
        m_clean, _ = validate_material(mat_key)
        if not isinstance(ops_map, dict):
            raise ValueError(f"cnc_cutting_data_overrides['{mat_key}'] must be a dictionary.")
        cleaned[m_clean] = {}
        for op_fam, entry in ops_map.items():
            if not isinstance(op_fam, str) or op_fam.strip().lower() not in {"milling", "facing", "drilling", "turning", "boring"}:
                raise ValueError(f"Unsupported cutting-data operation family '{op_fam}'.")
            if not isinstance(entry, dict):
                raise ValueError(f"Cutting-data entry for '{m_clean}.{op_fam}' must be a dictionary.")
            unknown = set(entry) - allowed_fields
            if unknown:
                raise ValueError(f"Unknown cutting-data field(s): {', '.join(sorted(unknown))}")
            clean_entry: dict[str, Any] = {}
            for k, v in entry.items():
                if k in {"coating", "conditions", "source"}:
                    if v is not None:
                        clean_entry[k] = str(v).strip()[:160]
                elif k == "recommended_teeth":
                    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                        raise ValueError("recommended_teeth must be an integer >= 1.")
                    clean_entry[k] = v
                else:
                    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or float(v) <= 0:
                        raise ValueError(f"Cutting-data field '{k}' must be a positive finite number.")
                    clean_entry[k] = float(v)
            cleaned[m_clean][op_fam.strip().lower()] = clean_entry
    return cleaned


def _validate_envelope_dict(env: Any, field_name: str) -> dict[str, float]:
    if not isinstance(env, dict):
        raise ValueError(f"'{field_name}' must be a dictionary with x, y, z keys.")
    if set(env) != {"x", "y", "z"}:
        raise ValueError(f"'{field_name}' must specify exact keys x, y, z.")
    cleaned = {}
    for axis in ("x", "y", "z"):
        val = env[axis]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
            raise ValueError(f"'{field_name}.{axis}' must be a positive finite number.")
        cleaned[axis] = float(val)
    return cleaned


def _validate_custom_cnc_machine(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("'custom_cnc_machine' must be a dictionary or null.")
    allowed_keys = {
        "machine_name",
        "machine_type",
        "axes",
        "controller",
        "cnc_max_envelope_mm",
    }
    unknown = set(raw) - allowed_keys
    if unknown:
        raise ValueError(f"Unknown custom_cnc_machine key(s): {', '.join(sorted(unknown))}")
    cleaned: dict[str, Any] = {}
    for text_key in ("machine_name", "machine_type", "controller"):
        if text_key in raw and raw[text_key] is not None:
            val = str(raw[text_key]).strip()
            if not val:
                raise ValueError(f"'custom_cnc_machine.{text_key}' cannot be empty.")
            cleaned[text_key] = val[:120]
    if "axes" in raw and raw["axes"] is not None:
        axes = raw["axes"]
        if isinstance(axes, bool) or not isinstance(axes, int) or axes < 3 or axes > 5:
            raise ValueError("'custom_cnc_machine.axes' must be an integer between 3 and 5.")
        cleaned["axes"] = axes
    if "cnc_max_envelope_mm" in raw and raw["cnc_max_envelope_mm"] is not None:
        cleaned["cnc_max_envelope_mm"] = _validate_envelope_dict(
            raw["cnc_max_envelope_mm"], "custom_cnc_machine.cnc_max_envelope_mm"
        )
    return cleaned


def _build_provenance_map(
    keys: Any,
    profile_keys: set[str],
    user_keys: set[str],
) -> dict[str, str]:
    provenance = {}
    for key in keys:
        if key in user_keys:
            provenance[key] = "client_configured"
        elif key in profile_keys:
            provenance[key] = "shop_profile"
        else:
            provenance[key] = "default"
    return provenance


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
            "default_stock_type": DEFAULT_PLATFORM_PREFERENCES[
                "default_stock_type"
            ],
            "default_cnc_machine_id": DEFAULT_PLATFORM_PREFERENCES[
                "default_cnc_machine_id"
            ],
        },
        "materials": cnc_materials,
        "printing_materials": PRINTING_MATERIALS,
        "printer_profiles": PRINTER_ENVELOPE_PRESETS,
        "shop_profiles": list_shop_profiles(),
        "cnc_machine_profiles": list_all_machine_profiles(),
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

    if "default_stock_type" in payload:
        st = payload["default_stock_type"]
        if st is None:
            cleaned["default_stock_type"] = None
        else:
            if not isinstance(st, str) or st.strip().lower() not in ALL_VALID_STOCK_TYPES:
                raise ValueError(
                    f"'default_stock_type' must be null or one of: {', '.join(sorted(ALL_VALID_STOCK_TYPES))}."
                )
            if st.strip().lower() != "automatic":
                raise ValueError(
                    "Default platform stock preference only supports null (legacy fallback) or 'automatic' because explicit stock shapes require per-part dimensions."
                )
            cleaned["default_stock_type"] = "automatic"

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

    if "cnc_interpretation_overrides" in payload:
        raw = payload["cnc_interpretation_overrides"]
        if not isinstance(raw, dict):
            raise ValueError("'cnc_interpretation_overrides' must be a dictionary.")
        validate_interpretation_config(raw)
        cleaned["cnc_interpretation_overrides"] = dict(raw)

    if "intelligence_overrides" in payload:
        raw = payload["intelligence_overrides"]
        if not isinstance(raw, dict):
            raise ValueError("'intelligence_overrides' must be a dictionary.")
        validate_intelligence_config(raw)
        cleaned["intelligence_overrides"] = dict(raw)

    if "custom_cnc_machine" in payload:
        cleaned["custom_cnc_machine"] = _validate_custom_cnc_machine(
            payload["custom_cnc_machine"]
        )

    if "cnc_cutting_data_overrides" in payload:
        cleaned["cnc_cutting_data_overrides"] = _validate_cutting_data_overrides(
            payload["cnc_cutting_data_overrides"]
        )

    if "cnc_machine_profiles" in payload:
        cleaned["cnc_machine_profiles"] = validate_machine_profiles_map(
            payload["cnc_machine_profiles"]
        )

    if "default_cnc_machine_id" in payload:
        mid = payload["default_cnc_machine_id"]
        if mid is None:
            cleaned["default_cnc_machine_id"] = None
        else:
            if not isinstance(mid, str) or not mid.strip():
                raise ValueError("'default_cnc_machine_id' must be a non-empty string or null.")
            cleaned["default_cnc_machine_id"] = mid.strip().lower()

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
        "default_stock_type",
        "default_cnc_machine_id",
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

    effective_interp = validate_interpretation_config(
        overrides.get("cnc_interpretation_overrides") or None
    )
    custom_machine = overrides.get("custom_cnc_machine")
    custom_machine_profiles = overrides.get("cnc_machine_profiles") or {}
    all_machine_profiles = list_all_machine_profiles(custom_machine_profiles)

    printing_user_keys = {
        k for k, v in (overrides.get("printing_cost_overrides") or {}).items() if v is not None
    }
    cnc_time_user_keys = {
        k for k, v in (overrides.get("cnc_time_overrides") or {}).items() if v is not None
    }
    cnc_cost_user_keys = {
        k for k, v in (overrides.get("cnc_cost_overrides") or {}).items() if v is not None
    }
    interp_user_keys = {
        k for k, v in (overrides.get("cnc_interpretation_overrides") or {}).items() if v is not None
    }
    profile_time_keys = set(profile_data["time_settings"]) if profile_data else set()
    profile_cost_keys = set(profile_data["cost_settings"]) if profile_data else set()

    return {
        "system_defaults": defaults,
        "user_overrides": overrides,
        "effective_config": {
            "preferences": prefs,
            "printing_cost_settings": effective_printing_cost,
            "cnc_feature_interpretation": effective_interp,
            "cnc_time_settings": effective_cnc_time,
            "cnc_cost_settings": effective_cnc_cost,
            "cnc_cutting_data_overrides": overrides.get("cnc_cutting_data_overrides") or {},
            "cnc_machine_profiles": all_machine_profiles,
            "intelligence_config": effective_intel,
            "custom_cnc_machine": custom_machine,
            "parameter_provenance": {
                "printing_cost_settings": _build_provenance_map(
                    effective_printing_cost.keys(), set(), printing_user_keys
                ),
                "cnc_feature_interpretation": _build_provenance_map(
                    effective_interp.keys(), set(), interp_user_keys
                ),
                "cnc_time_settings": _build_provenance_map(
                    effective_cnc_time.keys(), profile_time_keys, cnc_time_user_keys
                ),
                "cnc_cost_settings": _build_provenance_map(
                    effective_cnc_cost.keys(), profile_cost_keys, cnc_cost_user_keys
                ),
                "custom_cnc_machine": {
                    "source": (
                        "client_configured"
                        if custom_machine
                        else ("shop_profile" if profile_data else "default")
                    )
                },
            },
        },
    }


def resolve_analysis_settings(
    storage: PlatformStorage,
    *,
    material: str | None = None,
    quantity: int | None = None,
    application_intent: str | None = None,
    shop_profile: str | None = None,
    stock_type: str | None = None,
    stock_dimensions: dict[str, Any] | None = None,
    stock_price_per_kg: float | None = None,
    machine_id: str | None = None,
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

    effective_stock_type = (
        stock_type if stock_type is not None else prefs.get("default_stock_type")
    )
    validated_stock_type, validated_stock_dims = validate_stock_spec(
        effective_stock_type, stock_dimensions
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
    if stock_price_per_kg is not None:
        if (
            isinstance(stock_price_per_kg, bool)
            or not isinstance(stock_price_per_kg, (int, float))
            or not math.isfinite(stock_price_per_kg)
            or float(stock_price_per_kg) < 0
        ):
            raise ValueError(
                "'stock_price_per_kg' must be a non-negative finite number."
            )
        merged_cost["material_price_per_kg"] = float(stock_price_per_kg)

    merged_intel: dict[str, Any] = {}
    if profile_data:
        merged_intel.update(profile_data["intelligence_overrides"])
    merged_intel.update(overrides.get("intelligence_overrides") or {})

    interp_overrides = overrides.get("cnc_interpretation_overrides") or None
    custom_machine = overrides.get("custom_cnc_machine")
    custom_machine_profiles = overrides.get("cnc_machine_profiles") or {}

    chosen_machine_id = (
        machine_id.strip().lower()
        if isinstance(machine_id, str) and machine_id.strip()
        else prefs.get("default_cnc_machine_id")
    )
    selected_machine_profile = (
        resolve_machine_profile(
            chosen_machine_id,
            custom_profiles=custom_machine_profiles,
        )
        if chosen_machine_id
        else None
    )

    provenance = {
        k: dict(v) if isinstance(v, dict) else v
        for k, v in cfg_bundle["effective_config"]["parameter_provenance"].items()
    }
    if stock_price_per_kg is not None and "cnc_cost_settings" in provenance:
        provenance["cnc_cost_settings"]["material_price_per_kg"] = "client_configured"

    return {
        "material": resolved_material,
        "quantity": resolved_qty,
        "application_intent": resolved_intent,
        "shop_profile": (
            {"key": profile_data["key"], "label": profile_data["label"]}
            if profile_data
            else None
        ),
        "stock_type": validated_stock_type,
        "stock_dimensions": validated_stock_dims or None,
        "stock_price_per_kg": (
            float(stock_price_per_kg) if stock_price_per_kg is not None else None
        ),
        "printing_cost_settings": (
            validate_printing_cost_settings(printing_cost_overrides)
            if printing_cost_overrides
            else None
        ),
        "cnc_interpretation_config": (
            validate_interpretation_config(interp_overrides)
            if interp_overrides
            else None
        ),
        "cnc_time_settings": (
            validate_machining_time_settings(merged_time) if merged_time else None
        ),
        "cnc_cost_settings": (
            validate_cnc_cost_settings(merged_cost) if merged_cost else None
        ),
        "cnc_cutting_data_overrides": overrides.get("cnc_cutting_data_overrides") or None,
        "cnc_machine_profiles": list_all_machine_profiles(custom_machine_profiles),
        "selected_machine_profile": selected_machine_profile,
        "intelligence_config": (
            validate_intelligence_config(merged_intel) if merged_intel else None
        ),
        "custom_cnc_machine": custom_machine,
        "parameter_provenance": provenance,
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
        "parameter_provenance": {
            "printing_cost_settings": cfg_bundle["effective_config"]["parameter_provenance"][
                "printing_cost_settings"
            ]
        },
    }


def list_configured_cnc_machines(storage: PlatformStorage) -> dict[str, dict[str, Any]]:
    """Return combined built-in reference machine templates and persisted user machine profiles."""

    cfg = get_effective_platform_config(storage)
    return dict(cfg["effective_config"]["cnc_machine_profiles"])


def create_cnc_machine_profile(
    storage: PlatformStorage,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Validate and persist a new CNC machine profile under platform_config."""

    cfg = get_effective_platform_config(storage)
    existing_catalog = set(cfg["effective_config"]["cnc_machine_profiles"].keys())
    validated = validate_machine_profile(
        payload,
        existing_ids=existing_catalog,
        allow_existing_id=False,
    )
    user_profiles = dict(cfg["user_overrides"].get("cnc_machine_profiles") or {})
    user_profiles[validated["machine_id"]] = validated
    storage.save_config_overrides({"cnc_machine_profiles": user_profiles})
    return validated


def update_cnc_machine_profile(
    storage: PlatformStorage,
    machine_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Validate and update an existing CNC machine profile (rejecting read-only system template IDs unless custom)."""

    from app.manufacturing.cnc.machine import SYSTEM_MACHINE_PROFILES

    if not isinstance(machine_id, str) or not machine_id.strip():
        raise ValueError("machine_id must be a non-empty string.")
    key = machine_id.strip().lower()
    cfg = get_effective_platform_config(storage)
    user_profiles = dict(cfg["user_overrides"].get("cnc_machine_profiles") or {})

    if key in SYSTEM_MACHINE_PROFILES and key not in user_profiles:
        raise ValueError(
            f"Built-in reference template '{key}' is read-only; create a custom machine_id instead."
        )
    if key not in user_profiles:
        raise KeyError(f"Machine profile '{machine_id}' not found.")

    merged = dict(payload)
    merged["machine_id"] = key
    validated = validate_machine_profile(merged, allow_existing_id=True)
    user_profiles[key] = validated
    storage.save_config_overrides({"cnc_machine_profiles": user_profiles})
    return validated


def delete_cnc_machine_profile(
    storage: PlatformStorage,
    machine_id: str,
) -> dict[str, Any]:
    """Delete a persisted custom CNC machine profile."""

    from app.manufacturing.cnc.machine import SYSTEM_MACHINE_PROFILES

    if not isinstance(machine_id, str) or not machine_id.strip():
        raise ValueError("machine_id must be a non-empty string.")
    key = machine_id.strip().lower()
    cfg = get_effective_platform_config(storage)
    user_profiles = dict(cfg["user_overrides"].get("cnc_machine_profiles") or {})

    if key in SYSTEM_MACHINE_PROFILES and key not in user_profiles:
        raise ValueError(f"Built-in reference template '{key}' cannot be deleted.")
    if key not in user_profiles:
        raise KeyError(f"Machine profile '{machine_id}' not found.")

    removed = user_profiles.pop(key)
    patch: dict[str, Any] = {"cnc_machine_profiles": user_profiles}
    if cfg["user_overrides"].get("default_cnc_machine_id") == key:
        patch["default_cnc_machine_id"] = None
    storage.save_config_overrides(patch)
    return removed
