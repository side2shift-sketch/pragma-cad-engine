import math
import re
from typing import Any

from app.manufacturing.cnc.parameters import (
    TOOL_CATEGORIES,
    calculate_cutting_speed_m_per_min,
    calculate_drilling_feed_rate_mm_per_min,
    calculate_milling_feed_rate_mm_per_min,
    calculate_milling_mrr_mm3_per_min,
    calculate_turning_feed_rate_mm_per_min,
    calculate_turning_mrr_mm3_per_min,
)


VALID_MACHINE_TYPES = {
    "cnc_milling",
    "cnc_turning",
    "cnc_drilling",
    "cnc_mill_turn",
    "other_configured",
}

MACHINE_TYPE_LABELS: dict[str, str] = {
    "cnc_milling": "CNC Milling Machine / VMC",
    "cnc_turning": "CNC Turning Center / Lathe",
    "cnc_drilling": "CNC Drilling Machine",
    "cnc_mill_turn": "CNC Mill-Turn Center",
    "other_configured": "Custom Configured CNC Machine",
}

MACHINE_TYPE_OPERATION_FAMILIES: dict[str, set[str]] = {
    "cnc_milling": {"milling", "facing", "drilling", "boring"},
    "cnc_turning": {"turning", "drilling", "boring"},
    "cnc_drilling": {"drilling"},
    "cnc_mill_turn": {"milling", "facing", "drilling", "boring", "turning"},
    "other_configured": {"milling", "facing", "drilling", "boring", "turning"},
}

VALID_DATA_SOURCES = {
    "user_configured",
    "client_configured",
    "pragma_reference_template",
    "shop_profile_derived",
    "manufacturer_sourced",
}

MACHINE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")

_TORQUE_POWER_FACTOR = 9549.29658551372  # (1000 * 60) / (2 * pi)


# =====================================================================
# BUILT-IN REFERENCE MACHINE TEMPLATES (NEVER CLAIMED MANUFACTURER-VALIDATED)
# =====================================================================

SYSTEM_MACHINE_PROFILES: dict[str, dict[str, Any]] = {
    "ref_3axis_vmc": {
        "machine_id": "ref_3axis_vmc",
        "machine_name": "Reference 3-Axis VMC Mill",
        "manufacturer": "Pragma Reference Template",
        "model": "Generic-VMC-500",
        "machine_type": "cnc_milling",
        "data_source": "pragma_reference_template",
        "working_envelope": {
            "x_travel_mm": 500.0,
            "y_travel_mm": 400.0,
            "z_travel_mm": 350.0,
            "table_dimensions_mm": {"x": 550.0, "y": 420.0},
            "max_workpiece_weight_kg": 250.0,
        },
        "spindle_specs": {
            "min_rpm": 100.0,
            "max_rpm": 8000.0,
            "base_rpm": 1500.0,
            "max_power_kw": 7.5,
            "max_torque_nm": 47.7,
            "spindle_type": "BT40 Direct/Belt Reference Spindle",
        },
        "feed_specs": {
            "max_feed_x_mm_per_min": 5000.0,
            "max_feed_y_mm_per_min": 5000.0,
            "max_feed_z_mm_per_min": 4000.0,
            "max_programmed_feed_mm_per_min": 5000.0,
            "rapid_traverse_mm_per_min": 20000.0,
        },
        "tooling_specs": {
            "supported_tool_families": ["end_mill", "face_mill", "twist_drill", "boring_bar"],
            "max_tool_diameter_mm": 63.0,
            "tool_holder_type": "BT40",
            "tool_capacity": 20,
            "supported_tool_materials": ["carbide", "hss"],
            "max_tool_rpm": 10000.0,
        },
        "notes": "Baseline 3-axis VMC reference envelope and limits; replace with verified shop machine specs before production.",
    },
    "ref_benchtop_mill": {
        "machine_id": "ref_benchtop_mill",
        "machine_name": "Reference Benchtop CNC Mill (Incomplete Torque/Curve)",
        "manufacturer": "Pragma Reference Template",
        "model": "Generic-Bench-250",
        "machine_type": "cnc_milling",
        "data_source": "pragma_reference_template",
        "working_envelope": {
            "x_travel_mm": 250.0,
            "y_travel_mm": 200.0,
            "z_travel_mm": 150.0,
            "max_workpiece_weight_kg": 35.0,
        },
        "spindle_specs": {
            "min_rpm": 500.0,
            "max_rpm": 6000.0,
            "max_power_kw": 1.5,
            "spindle_type": "ER20 Benchtop High-Speed Spindle",
        },
        "feed_specs": {
            "max_feed_x_mm_per_min": 1500.0,
            "max_feed_y_mm_per_min": 1500.0,
            "max_feed_z_mm_per_min": 1000.0,
            "max_programmed_feed_mm_per_min": 1500.0,
            "rapid_traverse_mm_per_min": 3000.0,
        },
        "tooling_specs": {
            "supported_tool_families": ["end_mill", "face_mill", "twist_drill"],
            "max_tool_diameter_mm": 20.0,
            "tool_holder_type": "ER20",
            "tool_capacity": 1,
            "supported_tool_materials": ["carbide", "hss"],
            "max_tool_rpm": 8000.0,
        },
        "notes": "Compact benchtop reference mill; omits spindle torque and torque curve so missing-limit handling can be evaluated explicitly.",
    },
    "ref_cnc_lathe": {
        "machine_id": "ref_cnc_lathe",
        "machine_name": "Reference 2-Axis CNC Lathe",
        "manufacturer": "Pragma Reference Template",
        "model": "Generic-Lathe-200",
        "machine_type": "cnc_turning",
        "data_source": "pragma_reference_template",
        "working_envelope": {
            "x_travel_mm": 160.0,
            "z_travel_mm": 380.0,
            "max_workpiece_diameter_mm": 200.0,
            "max_workpiece_length_mm": 350.0,
            "max_workpiece_weight_kg": 120.0,
        },
        "spindle_specs": {
            "min_rpm": 80.0,
            "max_rpm": 3500.0,
            "base_rpm": 750.0,
            "max_power_kw": 5.5,
            "max_torque_nm": 70.0,
            "spindle_type": "A2-5 Chucking Lathe Spindle",
        },
        "feed_specs": {
            "max_feed_x_mm_per_min": 3500.0,
            "max_feed_z_mm_per_min": 4500.0,
            "max_programmed_feed_mm_per_min": 4500.0,
            "rapid_traverse_mm_per_min": 15000.0,
        },
        "tooling_specs": {
            "supported_tool_families": ["turning_insert", "twist_drill", "boring_bar"],
            "max_tool_diameter_mm": 25.0,
            "tool_holder_type": "VDI30 Turret",
            "tool_capacity": 8,
            "supported_tool_materials": ["carbide", "hss"],
            "max_tool_rpm": 3500.0,
        },
        "notes": "Baseline 2-axis CNC turning center reference template; not configured for milled pockets or multi-axis features.",
    },
}


# =====================================================================
# STRICT VALIDATORS (NEVER SILENTLY CLAMP INVALID MACHINE SPECS)
# =====================================================================


def _pos_float(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{field}' must be numeric, got {type(value).__name__}.")
    num = float(value)
    if not math.isfinite(num) or num <= 0.0:
        raise ValueError(f"'{field}' must be a positive finite number (> 0).")
    return num


def _pos_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{field}' must be an integer, got {type(value).__name__}.")
    if value < 1:
        raise ValueError(f"'{field}' must be at least 1.")
    return value


def _clean_opt_text(value: Any, field: str, max_len: int = 160) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"'{field}' must be a string.")
    s = value.strip()
    if not s:
        return None
    return s[:max_len]


def compute_machine_completeness(profile: dict[str, Any]) -> dict[str, Any]:
    """
    Evaluate whether a CNC machine profile contains complete operational limits.
    Missing specs remain explicitly missing rather than assumed unlimited.
    """

    mtype = profile.get("machine_type", "cnc_milling")
    env = profile.get("working_envelope") or {}
    spindle = profile.get("spindle_specs") or {}
    feed = profile.get("feed_specs") or {}
    tooling = profile.get("tooling_specs") or {}

    missing: list[str] = []

    if mtype == "cnc_turning":
        for k in ("max_workpiece_diameter_mm", "max_workpiece_length_mm"):
            if env.get(k) is None:
                missing.append(f"working_envelope.{k}")
    else:
        for k in ("x_travel_mm", "y_travel_mm", "z_travel_mm"):
            if env.get(k) is None:
                missing.append(f"working_envelope.{k}")

    for k in ("min_rpm", "max_rpm", "max_power_kw", "max_torque_nm"):
        if spindle.get(k) is None:
            missing.append(f"spindle_specs.{k}")

    if spindle.get("torque_curve") is None and spindle.get("base_rpm") is None:
        missing.append("spindle_specs.torque_curve_or_base_rpm")

    if feed.get("max_programmed_feed_mm_per_min") is None and not (
        feed.get("max_feed_x_mm_per_min")
        or feed.get("max_feed_y_mm_per_min")
        or feed.get("max_feed_z_mm_per_min")
    ):
        missing.append("feed_specs.max_programmed_feed_mm_per_min")

    if not tooling.get("supported_tool_families"):
        missing.append("tooling_specs.supported_tool_families")
    if tooling.get("max_tool_diameter_mm") is None:
        missing.append("tooling_specs.max_tool_diameter_mm")
    if not tooling.get("supported_tool_materials"):
        missing.append("tooling_specs.supported_tool_materials")

    status = "complete" if not missing else "incomplete"
    return {
        "configuration_status": status,
        "is_complete": status == "complete",
        "missing_specifications": missing,
    }


def validate_machine_profile(
    payload: Any,
    *,
    existing_ids: set[str] | None = None,
    allow_existing_id: bool = True,
) -> dict[str, Any]:
    """Validate a CNC machine profile strictly without clamping invalid numbers."""

    if not isinstance(payload, dict):
        raise ValueError("Machine profile payload must be a dictionary.")

    allowed_top_keys = {
        "machine_id",
        "machine_name",
        "manufacturer",
        "model",
        "machine_type",
        "data_source",
        "working_envelope",
        "spindle_specs",
        "feed_specs",
        "tooling_specs",
        "notes",
        # Read-only computed fields tolerated on client update round-trips
        "configuration_status",
        "completeness",
    }
    unknown = set(payload) - allowed_top_keys
    if unknown:
        raise ValueError(f"Unknown machine profile key(s): {', '.join(sorted(unknown))}")

    raw_id = payload.get("machine_id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError("'machine_id' is required and must be a non-empty string.")
    machine_id = raw_id.strip().lower()
    if not MACHINE_ID_PATTERN.match(machine_id):
        raise ValueError(
            "'machine_id' must be 2-64 lowercase alphanumeric/underscore/hyphen characters starting with [a-z0-9]."
        )
    if existing_ids is not None and not allow_existing_id and machine_id in existing_ids:
        raise ValueError(f"Duplicate machine_id '{machine_id}' already exists.")

    raw_name = payload.get("machine_name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError("'machine_name' is required and cannot be empty.")
    machine_name = raw_name.strip()[:120]

    raw_type = payload.get("machine_type")
    if not isinstance(raw_type, str) or not raw_type.strip():
        raise ValueError("'machine_type' is required.")
    machine_type = raw_type.strip().lower()
    if machine_type not in VALID_MACHINE_TYPES:
        raise ValueError(
            f"Unsupported machine_type '{raw_type}'. Supported: {', '.join(sorted(VALID_MACHINE_TYPES))}"
        )

    data_source = _clean_opt_text(payload.get("data_source"), "data_source", 80) or "user_configured"
    if data_source not in VALID_DATA_SOURCES:
        raise ValueError(
            f"Invalid machine data_source '{data_source}'. Supported: {', '.join(sorted(VALID_DATA_SOURCES))}"
        )

    manufacturer = _clean_opt_text(payload.get("manufacturer"), "manufacturer", 120)
    model = _clean_opt_text(payload.get("model"), "model", 120)
    notes = _clean_opt_text(payload.get("notes"), "notes", 400)

    # 1. Working envelope
    raw_env = payload.get("working_envelope")
    clean_env: dict[str, Any] = {}
    if raw_env is not None:
        if not isinstance(raw_env, dict):
            raise ValueError("'working_envelope' must be a dictionary.")
        env_keys = {
            "x_travel_mm",
            "y_travel_mm",
            "z_travel_mm",
            "max_workpiece_diameter_mm",
            "max_workpiece_length_mm",
            "table_dimensions_mm",
            "max_workpiece_weight_kg",
        }
        bad_env = set(raw_env) - env_keys
        if bad_env:
            raise ValueError(f"Unknown working_envelope field(s): {', '.join(sorted(bad_env))}")
        for num_k in (
            "x_travel_mm",
            "y_travel_mm",
            "z_travel_mm",
            "max_workpiece_diameter_mm",
            "max_workpiece_length_mm",
            "max_workpiece_weight_kg",
        ):
            if raw_env.get(num_k) is not None:
                clean_env[num_k] = _pos_float(raw_env[num_k], f"working_envelope.{num_k}")
        if raw_env.get("table_dimensions_mm") is not None:
            td = raw_env["table_dimensions_mm"]
            if not isinstance(td, dict) or set(td) != {"x", "y"}:
                raise ValueError("'working_envelope.table_dimensions_mm' must be a dict with exact keys x, y.")
            clean_env["table_dimensions_mm"] = {
                "x": _pos_float(td["x"], "working_envelope.table_dimensions_mm.x"),
                "y": _pos_float(td["y"], "working_envelope.table_dimensions_mm.y"),
            }

    # 2. Spindle specifications
    raw_sp = payload.get("spindle_specs")
    clean_sp: dict[str, Any] = {}
    if raw_sp is not None:
        if not isinstance(raw_sp, dict):
            raise ValueError("'spindle_specs' must be a dictionary.")
        sp_keys = {
            "min_rpm",
            "max_rpm",
            "base_rpm",
            "max_power_kw",
            "max_torque_nm",
            "spindle_type",
            "torque_curve",
        }
        bad_sp = set(raw_sp) - sp_keys
        if bad_sp:
            raise ValueError(f"Unknown spindle_specs field(s): {', '.join(sorted(bad_sp))}")
        for num_k in ("min_rpm", "max_rpm", "base_rpm", "max_power_kw", "max_torque_nm"):
            if raw_sp.get(num_k) is not None:
                clean_sp[num_k] = _pos_float(raw_sp[num_k], f"spindle_specs.{num_k}")
        if (
            "min_rpm" in clean_sp
            and "max_rpm" in clean_sp
            and clean_sp["max_rpm"] < clean_sp["min_rpm"]
        ):
            raise ValueError(
                f"spindle_specs.max_rpm ({clean_sp['max_rpm']}) cannot be lower than min_rpm ({clean_sp['min_rpm']})."
            )
        if "base_rpm" in clean_sp:
            if "min_rpm" in clean_sp and clean_sp["base_rpm"] < clean_sp["min_rpm"]:
                raise ValueError("spindle_specs.base_rpm cannot be below min_rpm.")
            if "max_rpm" in clean_sp and clean_sp["base_rpm"] > clean_sp["max_rpm"]:
                raise ValueError("spindle_specs.base_rpm cannot exceed max_rpm.")
        sp_type = _clean_opt_text(raw_sp.get("spindle_type"), "spindle_specs.spindle_type", 120)
        if sp_type is not None:
            clean_sp["spindle_type"] = sp_type
        if raw_sp.get("torque_curve") is not None:
            tc = raw_sp["torque_curve"]
            if not isinstance(tc, list) or not tc:
                raise ValueError("'spindle_specs.torque_curve' must be a non-empty list of points.")
            clean_curve: list[dict[str, float]] = []
            prev_rpm = 0.0
            for idx, pt in enumerate(tc):
                if not isinstance(pt, dict):
                    raise ValueError(f"spindle_specs.torque_curve[{idx}] must be a dictionary.")
                bad_pt = set(pt) - {"rpm", "max_torque_nm", "max_power_kw"}
                if bad_pt:
                    raise ValueError(f"Unknown torque_curve key(s): {', '.join(sorted(bad_pt))}")
                rpm_val = _pos_float(pt.get("rpm"), f"torque_curve[{idx}].rpm")
                if rpm_val <= prev_rpm:
                    raise ValueError("spindle_specs.torque_curve points must have strictly increasing RPM.")
                prev_rpm = rpm_val
                clean_pt: dict[str, float] = {"rpm": rpm_val}
                if pt.get("max_torque_nm") is None and pt.get("max_power_kw") is None:
                    raise ValueError(f"torque_curve[{idx}] must specify max_torque_nm and/or max_power_kw.")
                if pt.get("max_torque_nm") is not None:
                    clean_pt["max_torque_nm"] = _pos_float(pt["max_torque_nm"], f"torque_curve[{idx}].max_torque_nm")
                if pt.get("max_power_kw") is not None:
                    clean_pt["max_power_kw"] = _pos_float(pt["max_power_kw"], f"torque_curve[{idx}].max_power_kw")
                clean_curve.append(clean_pt)
            clean_sp["torque_curve"] = clean_curve

    # 3. Feed specifications
    raw_feed = payload.get("feed_specs")
    clean_feed: dict[str, Any] = {}
    if raw_feed is not None:
        if not isinstance(raw_feed, dict):
            raise ValueError("'feed_specs' must be a dictionary.")
        feed_keys = {
            "max_feed_x_mm_per_min",
            "max_feed_y_mm_per_min",
            "max_feed_z_mm_per_min",
            "max_programmed_feed_mm_per_min",
            "rapid_traverse_mm_per_min",
        }
        bad_feed = set(raw_feed) - feed_keys
        if bad_feed:
            raise ValueError(f"Unknown feed_specs field(s): {', '.join(sorted(bad_feed))}")
        for num_k in feed_keys:
            if raw_feed.get(num_k) is not None:
                clean_feed[num_k] = _pos_float(raw_feed[num_k], f"feed_specs.{num_k}")

    # 4. Tooling specifications
    raw_tool = payload.get("tooling_specs")
    clean_tool: dict[str, Any] = {}
    if raw_tool is not None:
        if not isinstance(raw_tool, dict):
            raise ValueError("'tooling_specs' must be a dictionary.")
        tool_keys = {
            "supported_tool_families",
            "max_tool_diameter_mm",
            "tool_holder_type",
            "tool_capacity",
            "supported_tool_materials",
            "max_tool_rpm",
        }
        bad_tool = set(raw_tool) - tool_keys
        if bad_tool:
            raise ValueError(f"Unknown tooling_specs field(s): {', '.join(sorted(bad_tool))}")
        if raw_tool.get("supported_tool_families") is not None:
            fams = raw_tool["supported_tool_families"]
            if not isinstance(fams, list) or not fams:
                raise ValueError("'tooling_specs.supported_tool_families' must be a non-empty list.")
            norm_fams: list[str] = []
            for f in fams:
                fk = str(f).strip().lower()
                if fk not in TOOL_CATEGORIES:
                    raise ValueError(
                        f"Unsupported tool family '{f}'. Supported: {', '.join(sorted(TOOL_CATEGORIES))}"
                    )
                if fk not in norm_fams:
                    norm_fams.append(fk)
            clean_tool["supported_tool_families"] = norm_fams
        if raw_tool.get("max_tool_diameter_mm") is not None:
            clean_tool["max_tool_diameter_mm"] = _pos_float(
                raw_tool["max_tool_diameter_mm"], "tooling_specs.max_tool_diameter_mm"
            )
        if raw_tool.get("tool_holder_type") is not None:
            ht = _clean_opt_text(raw_tool["tool_holder_type"], "tooling_specs.tool_holder_type", 80)
            if ht is not None:
                clean_tool["tool_holder_type"] = ht
        if raw_tool.get("tool_capacity") is not None:
            clean_tool["tool_capacity"] = _pos_int(raw_tool["tool_capacity"], "tooling_specs.tool_capacity")
        if raw_tool.get("supported_tool_materials") is not None:
            mats = raw_tool["supported_tool_materials"]
            if not isinstance(mats, list) or not mats:
                raise ValueError("'tooling_specs.supported_tool_materials' must be a non-empty list.")
            norm_mats: list[str] = []
            for m in mats:
                ms = str(m).strip().lower()
                if not ms:
                    raise ValueError("tooling_specs.supported_tool_materials cannot contain empty entries.")
                if ms not in norm_mats:
                    norm_mats.append(ms)
            clean_tool["supported_tool_materials"] = norm_mats
        if raw_tool.get("max_tool_rpm") is not None:
            clean_tool["max_tool_rpm"] = _pos_float(raw_tool["max_tool_rpm"], "tooling_specs.max_tool_rpm")

    validated = {
        "machine_id": machine_id,
        "machine_name": machine_name,
        "manufacturer": manufacturer,
        "model": model,
        "machine_type": machine_type,
        "data_source": data_source,
        "working_envelope": clean_env,
        "spindle_specs": clean_sp,
        "feed_specs": clean_feed,
        "tooling_specs": clean_tool,
        "notes": notes,
    }
    comp = compute_machine_completeness(validated)
    validated["configuration_status"] = comp["configuration_status"]
    validated["completeness"] = comp
    return validated


def validate_machine_profiles_map(raw: Any) -> dict[str, dict[str, Any]]:
    """Validate a mapping of machine_id -> machine_profile dictionary."""

    if not isinstance(raw, dict):
        raise ValueError("'cnc_machine_profiles' must be a dictionary keyed by machine_id.")
    cleaned: dict[str, dict[str, Any]] = {}
    for map_key, profile_raw in raw.items():
        if not isinstance(profile_raw, dict):
            raise ValueError(f"Machine profile entry '{map_key}' must be a dictionary.")
        merged_input = dict(profile_raw)
        if "machine_id" not in merged_input:
            merged_input["machine_id"] = map_key
        prof = validate_machine_profile(merged_input, allow_existing_id=True)
        if prof["machine_id"] != str(map_key).strip().lower():
            raise ValueError(
                f"Machine profile key '{map_key}' does not match machine_id '{prof['machine_id']}'."
            )
        cleaned[prof["machine_id"]] = prof
    return cleaned


def list_all_machine_profiles(
    custom_profiles: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Combine system reference machine templates and user-configured machine profiles."""

    combined: dict[str, dict[str, Any]] = {}
    for mid, raw in SYSTEM_MACHINE_PROFILES.items():
        combined[mid] = validate_machine_profile(raw, allow_existing_id=True)
    if custom_profiles:
        for mid, raw in custom_profiles.items():
            combined[mid] = validate_machine_profile(raw, allow_existing_id=True)
    return combined


def resolve_machine_profile(
    machine_id: str,
    *,
    custom_profiles: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve and validate a selected machine_id from system templates or persisted user machines."""

    if not isinstance(machine_id, str) or not machine_id.strip():
        raise ValueError("machine_id must be a non-empty string.")
    key = machine_id.strip().lower()
    catalog = list_all_machine_profiles(custom_profiles)
    if key not in catalog:
        raise ValueError(
            f"Unknown CNC machine profile '{machine_id}'. Available machines: {', '.join(sorted(catalog))}"
        )
    return catalog[key]


def derive_legacy_machine_profile_from_custom_spec(
    custom_cnc_machine: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Adapt legacy `custom_cnc_machine` setting into a partial machine profile (explicitly incomplete)."""

    if not isinstance(custom_cnc_machine, dict) or not custom_cnc_machine:
        return None
    env_mm = custom_cnc_machine.get("cnc_max_envelope_mm") or {}
    working_env: dict[str, Any] = {}
    if isinstance(env_mm, dict) and {"x", "y", "z"}.issubset(env_mm.keys()):
        working_env = {
            "x_travel_mm": float(env_mm["x"]),
            "y_travel_mm": float(env_mm["y"]),
            "z_travel_mm": float(env_mm["z"]),
        }
    return validate_machine_profile(
        {
            "machine_id": "custom_configured_machine",
            "machine_name": custom_cnc_machine.get("machine_name") or "Custom CNC Machine",
            "machine_type": "cnc_milling",
            "data_source": "client_configured",
            "working_envelope": working_env,
            "notes": "Derived from legacy custom_cnc_machine setting; spindle/feed/tooling limits remain unconfigured.",
        },
        allow_existing_id=True,
    )


# =====================================================================
# INDIVIDUAL CAPABILITY CHECKS
# =====================================================================


def _check_record(
    *,
    check_name: str,
    limit_value: Any,
    actual_value: Any,
    unit: str,
    status: str,
    source: str,
    explanation: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "check_name": check_name,
        "configured_limit": limit_value,
        "actual_or_calculated_value": actual_value,
        "unit": unit,
        "status": status,
        "source": source,
        "explanation": explanation,
        "details": details or {},
    }


def _extract_stock_envelope_info(stock_analysis: dict[str, Any] | None) -> tuple[dict[str, float] | None, float | None, str | None]:
    if not isinstance(stock_analysis, dict) or not stock_analysis:
        return None, None, None
    stock_type = stock_analysis.get("stock_type")
    sd = stock_analysis.get("stock_dimensions_mm")
    weight_kg = stock_analysis.get("stock_weight_kg")
    if not isinstance(sd, dict) or not sd:
        return None, (float(weight_kg) if weight_kg is not None else None), stock_type

    if "x" in sd and "y" in sd and "z" in sd:
        return {"x": float(sd["x"]), "y": float(sd["y"]), "z": float(sd["z"])}, (
            float(weight_kg) if weight_kg is not None else None
        ), stock_type
    if "length_mm" in sd and "width_mm" in sd and "height_mm" in sd:
        return {"x": float(sd["length_mm"]), "y": float(sd["width_mm"]), "z": float(sd["height_mm"])}, (
            float(weight_kg) if weight_kg is not None else None
        ), stock_type
    if "length_mm" in sd and "width_mm" in sd and "thickness_mm" in sd:
        return {"x": float(sd["length_mm"]), "y": float(sd["width_mm"]), "z": float(sd["thickness_mm"])}, (
            float(weight_kg) if weight_kg is not None else None
        ), stock_type
    if "side_mm" in sd and "length_mm" in sd:
        s = float(sd["side_mm"])
        return {"x": float(sd["length_mm"]), "y": s, "z": s}, (
            float(weight_kg) if weight_kg is not None else None
        ), stock_type
    if "diameter_mm" in sd and "length_mm" in sd:
        d = float(sd["diameter_mm"])
        return {"x": d, "y": d, "z": float(sd["length_mm"]), "diameter_mm": d, "length_mm": float(sd["length_mm"])}, (
            float(weight_kg) if weight_kg is not None else None
        ), stock_type
    return None, (float(weight_kg) if weight_kg is not None else None), stock_type


def validate_working_envelope(
    machine_profile: dict[str, Any],
    part_dimensions_mm: dict[str, float] | None,
    stock_analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Validate part & raw stock dimensions + weight against configured machine travel/workpiece envelope.
    Distinguishes finished part dimensions from raw stock and flags reorientation requirements honestly.
    """

    env = machine_profile.get("working_envelope") or {}
    mtype = machine_profile.get("machine_type", "cnc_milling")
    src = machine_profile.get("data_source", "user_configured")
    stock_dims, stock_weight_kg, stock_type = _extract_stock_envelope_info(stock_analysis)

    if not part_dimensions_mm or not all(a in part_dimensions_mm for a in ("x", "y", "z")):
        return _check_record(
            check_name="working_envelope",
            limit_value=env or None,
            actual_value=part_dimensions_mm,
            unit="mm",
            status="incomplete_data",
            source=src,
            explanation="Part bounding dimensions are missing; working envelope check cannot run.",
        )

    px = float(part_dimensions_mm["x"])
    py = float(part_dimensions_mm["y"])
    pz = float(part_dimensions_mm["z"])
    weight_check = None

    if env.get("max_workpiece_weight_kg") is not None and stock_weight_kg is not None:
        max_w = float(env["max_workpiece_weight_kg"])
        weight_exceeded = stock_weight_kg > max_w + 1e-6
        weight_check = {
            "configured_limit_kg": max_w,
            "stock_weight_kg": round(stock_weight_kg, 4),
            "status": "constraint_exceeded" if weight_exceeded else "passed",
        }

    # Lathe / turning center evaluation
    if mtype == "cnc_turning":
        max_dia = env.get("max_workpiece_diameter_mm")
        max_len = env.get("max_workpiece_length_mm")
        if max_dia is None or max_len is None:
            return _check_record(
                check_name="working_envelope",
                limit_value=env or None,
                actual_value={"finished_part_mm": part_dimensions_mm, "raw_stock_mm": stock_dims},
                unit="mm",
                status="incomplete_data",
                source=src,
                explanation="Turning machine requires max_workpiece_diameter_mm and max_workpiece_length_mm to validate swing and bar/chuck length.",
                details={"weight_check": weight_check},
            )

        if stock_dims and "diameter_mm" in stock_dims and "length_mm" in stock_dims:
            eff_dia = stock_dims["diameter_mm"]
            eff_len = stock_dims["length_mm"]
            basis = "raw_round_bar_stock"
        elif stock_type and stock_type not in {"automatic", "round_bar", "legacy_bounding_box"}:
            return _check_record(
                check_name="working_envelope",
                limit_value={"max_workpiece_diameter_mm": max_dia, "max_workpiece_length_mm": max_len},
                actual_value={"finished_part_mm": part_dimensions_mm, "raw_stock_mm": stock_dims, "stock_type": stock_type},
                unit="mm",
                status="manual_review_required",
                source=src,
                explanation=f"Stock type '{stock_type}' is non-cylindrical on a CNC turning center; chucking orientation and swing clearance require manual review.",
                details={"weight_check": weight_check},
            )
        else:
            # Conservative check assuming spindle axis aligned along dominant length vs XY cross-section
            sorted_p = sorted([px, py, pz])
            eff_dia = round(math.hypot(sorted_p[0], sorted_p[1]), 2) if abs(sorted_p[0] - sorted_p[1]) > 0.5 else round(sorted_p[1], 2)
            eff_len = round(sorted_p[2], 2)
            basis = "finished_part_inferred"

        dia_ok = eff_dia <= float(max_dia) + 1e-6
        len_ok = eff_len <= float(max_len) + 1e-6
        weight_bad = bool(weight_check and weight_check["status"] == "constraint_exceeded")

        if not dia_ok or not len_ok or weight_bad:
            reasons = []
            if not dia_ok:
                reasons.append(f"workpiece swing diameter {eff_dia} mm > max {max_dia} mm")
            if not len_ok:
                reasons.append(f"workpiece length {eff_len} mm > max {max_len} mm")
            if weight_bad:
                reasons.append(f"raw stock weight {weight_check['stock_weight_kg']} kg > max {weight_check['configured_limit_kg']} kg")
            return _check_record(
                check_name="working_envelope",
                limit_value={"max_workpiece_diameter_mm": max_dia, "max_workpiece_length_mm": max_len, "max_workpiece_weight_kg": env.get("max_workpiece_weight_kg")},
                actual_value={"effective_diameter_mm": eff_dia, "effective_length_mm": eff_len, "stock_weight_kg": stock_weight_kg},
                unit="mm",
                status="constraint_exceeded",
                source=src,
                explanation=f"Turning machine capacity exceeded: {'; '.join(reasons)}.",
                details={"basis": basis, "weight_check": weight_check},
            )

        if abs(px - py) > 1.0 and abs(px - pz) > 1.0 and abs(py - pz) > 1.0 and stock_type not in {"round_bar"}:
            return _check_record(
                check_name="working_envelope",
                limit_value={"max_workpiece_diameter_mm": max_dia, "max_workpiece_length_mm": max_len},
                actual_value={"finished_part_mm": part_dimensions_mm, "raw_stock_mm": stock_dims},
                unit="mm",
                status="manual_review_required",
                source=src,
                explanation="Part is non-axisymmetric in XYZ bounding dimensions; chuck orientation and turning suitability require manual review.",
                details={"basis": basis, "weight_check": weight_check},
            )

        return _check_record(
            check_name="working_envelope",
            limit_value={"max_workpiece_diameter_mm": max_dia, "max_workpiece_length_mm": max_len, "max_workpiece_weight_kg": env.get("max_workpiece_weight_kg")},
            actual_value={"effective_diameter_mm": eff_dia, "effective_length_mm": eff_len, "raw_stock_mm": stock_dims, "finished_part_mm": part_dimensions_mm},
            unit="mm",
            status="passed",
            source=src,
            explanation=f"Workpiece ({eff_dia} mm dia × {eff_len} mm length, basis: {basis}) fits within turning swing and length limits. Does not verify chuck jaw grip or tailstock collision clearance.",
            details={"basis": basis, "weight_check": weight_check},
        )

    # Prismatic / milling / drilling machine travel evaluation
    tx = env.get("x_travel_mm")
    ty = env.get("y_travel_mm")
    tz = env.get("z_travel_mm")
    if tx is None or ty is None or tz is None:
        return _check_record(
            check_name="working_envelope",
            limit_value=env or None,
            actual_value={"finished_part_mm": part_dimensions_mm, "raw_stock_mm": stock_dims},
            unit="mm",
            status="incomplete_data",
            source=src,
            explanation="Machine X, Y, and Z axis travels must all be configured to complete working envelope validation.",
            details={"weight_check": weight_check},
        )

    lim_xyz = {"x": float(tx), "y": float(ty), "z": float(tz)}
    target_dims = (
        {"x": stock_dims["x"], "y": stock_dims["y"], "z": stock_dims["z"]}
        if stock_dims and {"x", "y", "z"}.issubset(stock_dims)
        else {"x": px, "y": py, "z": pz}
    )
    target_label = "raw stock" if stock_dims else "finished part"

    direct_part_fits = px <= tx + 1e-6 and py <= ty + 1e-6 and pz <= tz + 1e-6
    direct_target_fits = (
        target_dims["x"] <= tx + 1e-6
        and target_dims["y"] <= ty + 1e-6
        and target_dims["z"] <= tz + 1e-6
    )
    sorted_target = sorted([target_dims["x"], target_dims["y"], target_dims["z"]])
    sorted_travel = sorted([tx, ty, tz])
    reoriented_fits = all(p <= e + 1e-6 for p, e in zip(sorted_target, sorted_travel))

    weight_bad = bool(weight_check and weight_check["status"] == "constraint_exceeded")

    if not reoriented_fits or weight_bad:
        reasons = []
        if not direct_target_fits:
            for axis_name, val, lim in (("X", target_dims["x"], tx), ("Y", target_dims["y"], ty), ("Z", target_dims["z"], tz)):
                if val > lim + 1e-6:
                    reasons.append(f"{target_label} {axis_name}={val} mm > {axis_name}_travel={lim} mm")
        if weight_bad:
            reasons.append(f"raw stock weight {weight_check['stock_weight_kg']} kg > max {weight_check['configured_limit_kg']} kg")
        return _check_record(
            check_name="working_envelope",
            limit_value={**lim_xyz, "max_workpiece_weight_kg": env.get("max_workpiece_weight_kg")},
            actual_value={"finished_part_mm": part_dimensions_mm, "raw_stock_mm": stock_dims, "stock_weight_kg": stock_weight_kg},
            unit="mm",
            status="constraint_exceeded",
            source=src,
            explanation=f"Workpiece exceeds machine working envelope even after 90-degree orientation check: {'; '.join(reasons)}.",
            details={"direct_orientation_fits": direct_target_fits, "reoriented_90deg_fits": reoriented_fits, "weight_check": weight_check},
        )

    if not direct_target_fits or not direct_part_fits:
        return _check_record(
            check_name="working_envelope",
            limit_value=lim_xyz,
            actual_value={"finished_part_mm": part_dimensions_mm, "raw_stock_mm": stock_dims},
            unit="mm",
            status="manual_review_required",
            source=src,
            explanation=f"As-modeled {target_label} dimensions exceed direct axis orientation ({tx} × {ty} × {tz} mm), though sorted dimensions fit only if fixture reorientation is feasible. Manual setup orientation review required.",
            details={"direct_orientation_fits": direct_target_fits, "reoriented_90deg_fits": True, "weight_check": weight_check},
        )

    return _check_record(
        check_name="working_envelope",
        limit_value={**lim_xyz, "max_workpiece_weight_kg": env.get("max_workpiece_weight_kg")},
        actual_value={"finished_part_mm": part_dimensions_mm, "raw_stock_mm": stock_dims, "stock_weight_kg": stock_weight_kg},
        unit="mm",
        status="passed",
        source=src,
        explanation=f"Both finished part and {target_label} dimensions fit within configured X/Y/Z axis travels ({tx} × {ty} × {tz} mm). Does not establish vise/fixture clearance, tool reach, or collision freedom.",
        details={"direct_orientation_fits": True, "reoriented_90deg_fits": True, "weight_check": weight_check},
    )


def validate_spindle_rpm(
    machine_profile: dict[str, Any],
    recommended_rpm: float | None,
    tool_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate calculated spindle RPM against machine min/max RPM and tool max RPM."""

    sp = machine_profile.get("spindle_specs") or {}
    tooling = machine_profile.get("tooling_specs") or {}
    src = machine_profile.get("data_source", "user_configured")

    if recommended_rpm is None:
        return _check_record(
            check_name="spindle_rpm",
            limit_value={"min_rpm": sp.get("min_rpm"), "max_rpm": sp.get("max_rpm")},
            actual_value=None,
            unit="RPM",
            status="incomplete_data",
            source=src,
            explanation="Recommended spindle RPM is unavailable from cutting parameter calculation.",
        )

    rpm = float(recommended_rpm)
    min_rpm = sp.get("min_rpm")
    max_rpm = sp.get("max_rpm")

    tool_user_max = (tool_spec or {}).get("max_rpm")
    machine_tool_max = tooling.get("max_tool_rpm")
    effective_tool_max = None
    if tool_user_max is not None and machine_tool_max is not None:
        effective_tool_max = min(float(tool_user_max), float(machine_tool_max))
    elif tool_user_max is not None:
        effective_tool_max = float(tool_user_max)
    elif machine_tool_max is not None:
        effective_tool_max = float(machine_tool_max)

    limits_summary = {
        "machine_min_rpm": min_rpm,
        "machine_max_rpm": max_rpm,
        "tool_max_rpm": effective_tool_max,
    }

    if min_rpm is None and max_rpm is None:
        return _check_record(
            check_name="spindle_rpm",
            limit_value=limits_summary,
            actual_value=rpm,
            unit="RPM",
            status="incomplete_data",
            source=src,
            explanation="Machine minimum and maximum spindle RPM specifications are missing.",
            details={"missing_tool_max_rpm": effective_tool_max is None},
        )

    exceeded_msgs: list[str] = []
    if max_rpm is not None and rpm > float(max_rpm) + 1e-6:
        exceeded_msgs.append(f"exceeds machine max RPM ({rpm} > {max_rpm} RPM)")
    if min_rpm is not None and rpm < float(min_rpm) - 1e-6:
        exceeded_msgs.append(f"is below machine min RPM ({rpm} < {min_rpm} RPM)")
    if effective_tool_max is not None and rpm > effective_tool_max + 1e-6:
        exceeded_msgs.append(f"exceeds tool/holder max RPM ({rpm} > {effective_tool_max} RPM)")

    if exceeded_msgs:
        return _check_record(
            check_name="spindle_rpm",
            limit_value=limits_summary,
            actual_value=rpm,
            unit="RPM",
            status="constraint_exceeded",
            source=src,
            explanation=f"Calculated spindle speed {'; '.join(exceeded_msgs)}.",
            details={
                "exceeds_machine_max": bool(max_rpm is not None and rpm > float(max_rpm) + 1e-6),
                "below_machine_min": bool(min_rpm is not None and rpm < float(min_rpm) - 1e-6),
                "exceeds_tool_max": bool(effective_tool_max is not None and rpm > effective_tool_max + 1e-6),
                "missing_tool_max_rpm": effective_tool_max is None,
            },
        )

    missing_parts: list[str] = []
    if max_rpm is None:
        missing_parts.append("machine_max_rpm")
    if min_rpm is None:
        missing_parts.append("machine_min_rpm")
    if effective_tool_max is None:
        missing_parts.append("tool_max_rpm")

    if missing_parts:
        return _check_record(
            check_name="spindle_rpm",
            limit_value=limits_summary,
            actual_value=rpm,
            unit="RPM",
            status="incomplete_data",
            source=src,
            explanation=f"Spindle speed ({rpm} RPM) fits configured machine bounds, but {', '.join(missing_parts)} is not specified.",
            details={"missing_limits": missing_parts, "configured_bounds_passed": True},
        )

    return _check_record(
        check_name="spindle_rpm",
        limit_value=limits_summary,
        actual_value=rpm,
        unit="RPM",
        status="passed",
        source=src,
        explanation=f"Calculated spindle speed ({rpm} RPM) is within machine [{min_rpm}, {max_rpm}] RPM and tool max ({effective_tool_max} RPM).",
        details={"configured_bounds_passed": True},
    )


def validate_feed_rate(
    machine_profile: dict[str, Any],
    feed_rate_mm_per_min: float | None,
    *,
    operation_type: str | None = None,
    axis_label: str | None = None,
) -> dict[str, Any]:
    """Validate calculated feed rate against general programmed and axis-specific machine feed limits."""

    feed = machine_profile.get("feed_specs") or {}
    src = machine_profile.get("data_source", "user_configured")

    if feed_rate_mm_per_min is None:
        return _check_record(
            check_name="feed_rate",
            limit_value=feed or None,
            actual_value=None,
            unit="mm/min",
            status="incomplete_data",
            source=src,
            explanation="Feed rate Vf is unavailable from cutting parameter calculation.",
        )

    vf = float(feed_rate_mm_per_min)
    prog_max = feed.get("max_programmed_feed_mm_per_min")
    fx = feed.get("max_feed_x_mm_per_min")
    fy = feed.get("max_feed_y_mm_per_min")
    fz = feed.get("max_feed_z_mm_per_min")

    # Determine motion axis carefully without guessing
    axis_note = None
    applicable_axis_limit = None
    applicable_axis_name = None

    if operation_type in {"drilling", "boring"}:
        if axis_label == "Z" and fz is not None:
            applicable_axis_limit = float(fz)
            applicable_axis_name = "Z_axis"
        elif axis_label == "X" and fx is not None:
            applicable_axis_limit = float(fx)
            applicable_axis_name = "X_axis"
        elif axis_label == "Y" and fy is not None:
            applicable_axis_limit = float(fy)
            applicable_axis_name = "Y_axis"
        else:
            axis_note = f"Feed axis could not be uniquely locked from axis_label='{axis_label}'; evaluating general programmed feed limit only."
    elif operation_type in {"facing", "bulk_roughing", "contour_milling", "profile_milling", "helical_milling", "counterboring"}:
        if axis_label in {"Z", "XY_planar"} and (fx is not None or fy is not None):
            xy_lims = [float(v) for v in (fx, fy) if v is not None]
            applicable_axis_limit = min(xy_lims)
            applicable_axis_name = "XY_planar_axes"
        else:
            axis_note = f"Planar/angled milling axis orientation ('{axis_label}') is uncertain; evaluating general programmed feed limit only."
    elif operation_type == "turning":
        zx_lims = [float(v) for v in (fz, fx) if v is not None]
        if zx_lims:
            applicable_axis_limit = min(zx_lims)
            applicable_axis_name = "lathe_XZ_axes"

    if prog_max is None and applicable_axis_limit is None:
        return _check_record(
            check_name="feed_rate",
            limit_value=feed or None,
            actual_value=vf,
            unit="mm/min",
            status="incomplete_data",
            source=src,
            explanation="Machine maximum programmed feed and applicable axis feed limits are not configured.",
            details={"axis_note": axis_note},
        )

    candidates = [float(x) for x in (prog_max, applicable_axis_limit) if x is not None]
    eff_limit = min(candidates)

    limits_summary = {
        "max_programmed_feed_mm_per_min": prog_max,
        "applicable_axis_name": applicable_axis_name,
        "applicable_axis_limit_mm_per_min": applicable_axis_limit,
        "effective_feed_limit_mm_per_min": eff_limit,
    }

    if vf > eff_limit + 1e-6:
        return _check_record(
            check_name="feed_rate",
            limit_value=limits_summary,
            actual_value=vf,
            unit="mm/min",
            status="constraint_exceeded",
            source=src,
            explanation=f"Calculated feed rate ({vf} mm/min) exceeds effective machine feed limit ({eff_limit} mm/min)."
            + (f" Note: {axis_note}" if axis_note else ""),
            details={"axis_note": axis_note},
        )

    if axis_note:
        return _check_record(
            check_name="feed_rate",
            limit_value=limits_summary,
            actual_value=vf,
            unit="mm/min",
            status="incomplete_data",
            source=src,
            explanation=f"Feed rate ({vf} mm/min) fits general programmed limit ({eff_limit} mm/min), but {axis_note}",
            details={"configured_bounds_passed": True, "axis_note": axis_note},
        )

    return _check_record(
        check_name="feed_rate",
        limit_value=limits_summary,
        actual_value=vf,
        unit="mm/min",
        status="passed",
        source=src,
        explanation=f"Calculated feed rate ({vf} mm/min) is within machine feed limit ({eff_limit} mm/min).",
        details={"configured_bounds_passed": True},
    )


def validate_tooling_compatibility(
    machine_profile: dict[str, Any],
    *,
    operation_type: str,
    operation_family: str,
    tool_spec: dict[str, Any] | None,
) -> dict[str, Any]:
    """Validate operation family, tool family, tool material, and tool diameter limits against machine tooling."""

    mtype = machine_profile.get("machine_type", "cnc_milling")
    tooling = machine_profile.get("tooling_specs") or {}
    src = machine_profile.get("data_source", "user_configured")

    supported_families_by_machine = MACHINE_TYPE_OPERATION_FAMILIES.get(mtype, set())
    if operation_family == "unsupported":
        return _check_record(
            check_name="tooling_compatibility",
            limit_value=tooling or None,
            actual_value={"operation_type": operation_type},
            unit="compatibility",
            status="manual_review_required",
            source=src,
            explanation=f"Operation '{operation_type}' requires manual CAM review and cannot be verified automatically.",
        )

    if operation_family not in supported_families_by_machine:
        return _check_record(
            check_name="tooling_compatibility",
            limit_value={"machine_type": mtype, "supported_operation_families": sorted(supported_families_by_machine)},
            actual_value={"operation_type": operation_type, "operation_family": operation_family},
            unit="compatibility",
            status="constraint_exceeded",
            source=src,
            explanation=f"Machine type '{mtype}' does not support '{operation_family}' operations (operation: '{operation_type}').",
        )

    if not tool_spec:
        return _check_record(
            check_name="tooling_compatibility",
            limit_value=tooling or None,
            actual_value=None,
            unit="compatibility",
            status="incomplete_data",
            source=src,
            explanation="Cutting tool specification is missing for tooling compatibility verification.",
        )

    tool_type = tool_spec.get("tool_type")
    tool_mat = tool_spec.get("tool_material")
    tool_dia = tool_spec.get("cutting_diameter_mm")

    sup_tools = tooling.get("supported_tool_families")
    max_tool_d = tooling.get("max_tool_diameter_mm")
    sup_mats = tooling.get("supported_tool_materials")

    failures: list[str] = []
    missing_specs: list[str] = []

    if sup_tools is None:
        missing_specs.append("tooling_specs.supported_tool_families")
    elif tool_type not in sup_tools:
        failures.append(f"tool family '{tool_type}' not supported by machine ({', '.join(sup_tools)})")

    if sup_mats is None:
        missing_specs.append("tooling_specs.supported_tool_materials")
    elif tool_mat and tool_mat not in sup_mats:
        failures.append(f"tool material '{tool_mat}' not listed in supported tool materials ({', '.join(sup_mats)})")

    # Note: for turning inserts, Phase 6.3 stores workpiece OD in cutting_diameter_mm rather than rotary tool diameter
    if tool_type != "turning_insert":
        if max_tool_d is None:
            missing_specs.append("tooling_specs.max_tool_diameter_mm")
        elif tool_dia is not None and float(tool_dia) > float(max_tool_d) + 1e-6:
            failures.append(f"tool diameter {tool_dia} mm > max machine tool diameter {max_tool_d} mm")

    if failures:
        return _check_record(
            check_name="tooling_compatibility",
            limit_value=tooling,
            actual_value={"tool_type": tool_type, "tool_material": tool_mat, "cutting_diameter_mm": tool_dia},
            unit="compatibility",
            status="constraint_exceeded",
            source=src,
            explanation=f"Machine tooling constraint violated: {'; '.join(failures)}.",
        )

    if missing_specs:
        return _check_record(
            check_name="tooling_compatibility",
            limit_value=tooling or None,
            actual_value={"tool_type": tool_type, "tool_material": tool_mat, "cutting_diameter_mm": tool_dia},
            unit="compatibility",
            status="incomplete_data",
            source=src,
            explanation=f"Incomplete machine tooling specification: missing {', '.join(missing_specs)}.",
            details={"missing_limits": missing_specs},
        )

    return _check_record(
        check_name="tooling_compatibility",
        limit_value=tooling,
        actual_value={"tool_type": tool_type, "tool_material": tool_mat, "cutting_diameter_mm": tool_dia},
        unit="compatibility",
        status="passed",
        source=src,
        explanation=f"Tool '{tool_spec.get('tool_id')}' ({tool_type}, {tool_mat}) is compatible with machine tooling capabilities.",
        details={"configured_bounds_passed": True},
    )


def _available_power_and_torque_at_rpm(
    spindle_specs: dict[str, Any],
    rpm: float,
) -> tuple[float | None, float | None, str]:
    """
    Determine available spindle power (kW) and torque (Nm) at a given RPM from configured curve/knee data.
    Never assumes constant max torque across all RPMs when torque curve/base_rpm is absent.
    """

    curve = spindle_specs.get("torque_curve")
    if isinstance(curve, list) and len(curve) >= 2:
        if rpm < curve[0]["rpm"] or rpm > curve[-1]["rpm"]:
            return None, None, "rpm_outside_configured_torque_curve"
        for i in range(len(curve) - 1):
            p0, p1 = curve[i], curve[i + 1]
            if p0["rpm"] <= rpm <= p1["rpm"]:
                frac = (rpm - p0["rpm"]) / (p1["rpm"] - p0["rpm"])
                t_avail = None
                p_avail = None
                if "max_torque_nm" in p0 and "max_torque_nm" in p1:
                    t_avail = p0["max_torque_nm"] + frac * (p1["max_torque_nm"] - p0["max_torque_nm"])
                if "max_power_kw" in p0 and "max_power_kw" in p1:
                    p_avail = p0["max_power_kw"] + frac * (p1["max_power_kw"] - p0["max_power_kw"])
                if t_avail is not None and p_avail is None:
                    p_avail = (t_avail * rpm) / _TORQUE_POWER_FACTOR
                if p_avail is not None and t_avail is None:
                    t_avail = (_TORQUE_POWER_FACTOR * p_avail) / rpm
                return (
                    round(p_avail, 3) if p_avail is not None else None,
                    round(t_avail, 3) if t_avail is not None else None,
                    "interpolated_torque_curve",
                )

    max_p = spindle_specs.get("max_power_kw")
    max_t = spindle_specs.get("max_torque_nm")
    base_rpm = spindle_specs.get("base_rpm")

    if base_rpm is not None and max_t is not None and max_p is not None:
        if rpm <= float(base_rpm):
            t_avail = float(max_t)
            p_avail = min(float(max_p), (t_avail * rpm) / _TORQUE_POWER_FACTOR)
            return round(p_avail, 3), round(t_avail, 3), "knee_curve_constant_torque_region"
        p_avail = float(max_p)
        t_avail = (_TORQUE_POWER_FACTOR * p_avail) / rpm
        return round(p_avail, 3), round(t_avail, 3), "knee_curve_constant_power_region"

    if max_p is not None:
        # Nominal power only; torque across full RPM cannot be safely assumed constant
        return round(float(max_p), 3), None, "nominal_max_power_only_no_torque_curve"

    return None, None, "missing_spindle_power_and_torque"


def validate_cutting_power_and_torque(
    machine_profile: dict[str, Any],
    *,
    mrr_mm3_per_min: float | None,
    spindle_rpm: float | None,
    specific_cutting_energy_n_per_mm2: float | None = None,
    energy_source: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Evaluate cutting power P_cut = (kc * MRR) / 6e7 [kW] and torque T = 9549.3 * P_cut / n [Nm].
    Marks power/torque validation explicitly unavailable whenever specific cutting energy kc or machine specs are missing.
    """

    sp = machine_profile.get("spindle_specs") or {}
    src = machine_profile.get("data_source", "user_configured")

    if specific_cutting_energy_n_per_mm2 is None:
        msg = (
            "Material-specific cutting energy (kc, N/mm^2) is not configured; "
            "power and torque validation cannot be executed without fabricating cutting-force data."
        )
        return (
            _check_record(
                check_name="spindle_power",
                limit_value=sp.get("max_power_kw"),
                actual_value=None,
                unit="kW",
                status="incomplete_data",
                source="unavailable",
                explanation=msg,
                details={"missing_input": "specific_cutting_energy_n_per_mm2"},
            ),
            _check_record(
                check_name="spindle_torque",
                limit_value=sp.get("max_torque_nm"),
                actual_value=None,
                unit="Nm",
                status="incomplete_data",
                source="unavailable",
                explanation=msg,
                details={"missing_input": "specific_cutting_energy_n_per_mm2"},
            ),
        )

    if mrr_mm3_per_min is None or spindle_rpm is None or float(spindle_rpm) <= 0:
        return (
            _check_record(
                check_name="spindle_power",
                limit_value=sp.get("max_power_kw"),
                actual_value=None,
                unit="kW",
                status="incomplete_data",
                source="unavailable",
                explanation="MRR or spindle RPM is unavailable for cutting power calculation.",
            ),
            _check_record(
                check_name="spindle_torque",
                limit_value=sp.get("max_torque_nm"),
                actual_value=None,
                unit="Nm",
                status="incomplete_data",
                source="unavailable",
                explanation="MRR or spindle RPM is unavailable for spindle torque calculation.",
            ),
        )

    kc = float(specific_cutting_energy_n_per_mm2)
    mrr = float(mrr_mm3_per_min)
    rpm = float(spindle_rpm)

    p_cut_kw = round((kc * mrr) / 60_000_000.0, 4)
    t_cut_nm = round((_TORQUE_POWER_FACTOR * p_cut_kw) / rpm, 3)

    p_avail, t_avail, curve_mode = _available_power_and_torque_at_rpm(sp, rpm)
    calc_source = energy_source or "configured_cutting_energy"

    # Power validation
    if p_avail is None:
        power_check = _check_record(
            check_name="spindle_power",
            limit_value=None,
            actual_value=p_cut_kw,
            unit="kW",
            status="incomplete_data",
            source=calc_source,
            explanation=f"Estimated net cutting power is {p_cut_kw} kW, but machine spindle power specification at {rpm} RPM is unavailable ({curve_mode}).",
            details={"curve_mode": curve_mode, "kc_n_per_mm2": kc, "mrr_mm3_per_min": mrr},
        )
    elif p_cut_kw > p_avail + 1e-6:
        power_check = _check_record(
            check_name="spindle_power",
            limit_value={"available_power_at_rpm_kw": p_avail, "nominal_max_power_kw": sp.get("max_power_kw")},
            actual_value=p_cut_kw,
            unit="kW",
            status="constraint_exceeded",
            source=src,
            explanation=f"Estimated net cutting power ({p_cut_kw} kW) exceeds available spindle power ({p_avail} kW at {rpm} RPM via {curve_mode}).",
            details={"curve_mode": curve_mode, "kc_n_per_mm2": kc, "note": "Net cutting power excludes mechanical drivetrain losses."},
        )
    else:
        power_check = _check_record(
            check_name="spindle_power",
            limit_value={"available_power_at_rpm_kw": p_avail, "nominal_max_power_kw": sp.get("max_power_kw")},
            actual_value=p_cut_kw,
            unit="kW",
            status="passed",
            source=src,
            explanation=f"Estimated net cutting power ({p_cut_kw} kW) is within available spindle power ({p_avail} kW at {rpm} RPM via {curve_mode}). Net power excludes drivetrain efficiency losses.",
            details={"curve_mode": curve_mode, "kc_n_per_mm2": kc},
        )

    # Torque validation
    if t_avail is None:
        torque_check = _check_record(
            check_name="spindle_torque",
            limit_value={"nominal_max_torque_nm": sp.get("max_torque_nm")},
            actual_value=t_cut_nm,
            unit="Nm",
            status="incomplete_data",
            source=calc_source,
            explanation=f"Estimated cutting torque is {t_cut_nm} Nm, but RPM-dependent torque limit at {rpm} RPM is unavailable ({curve_mode}). Constant torque cannot be assumed across the RPM range.",
            details={"curve_mode": curve_mode, "kc_n_per_mm2": kc},
        )
    elif t_cut_nm > t_avail + 1e-6:
        torque_check = _check_record(
            check_name="spindle_torque",
            limit_value={"available_torque_at_rpm_nm": t_avail, "nominal_max_torque_nm": sp.get("max_torque_nm")},
            actual_value=t_cut_nm,
            unit="Nm",
            status="constraint_exceeded",
            source=src,
            explanation=f"Estimated cutting torque ({t_cut_nm} Nm) exceeds available spindle torque ({t_avail} Nm at {rpm} RPM via {curve_mode}).",
            details={"curve_mode": curve_mode, "kc_n_per_mm2": kc},
        )
    else:
        torque_check = _check_record(
            check_name="spindle_torque",
            limit_value={"available_torque_at_rpm_nm": t_avail, "nominal_max_torque_nm": sp.get("max_torque_nm")},
            actual_value=t_cut_nm,
            unit="Nm",
            status="passed",
            source=src,
            explanation=f"Estimated cutting torque ({t_cut_nm} Nm) is within available torque ({t_avail} Nm at {rpm} RPM via {curve_mode}).",
            details={"curve_mode": curve_mode, "kc_n_per_mm2": kc},
        )

    return power_check, torque_check


# =====================================================================
# MACHINE-LIMITED PARAMETER CANDIDATE RESOLUTION
# =====================================================================


def calculate_machine_limited_operation_parameters(
    op_rec: dict[str, Any],
    *,
    machine_profile: dict[str, Any],
    spindle_check: dict[str, Any],
    feed_check: dict[str, Any],
    tooling_check: dict[str, Any],
) -> dict[str, Any] | None:
    """
    When upper RPM or feed constraints limit a valid Phase 6.3 recommendation, compute an explicit
    machine-limited candidate parameter set without overwriting the original Phase 6.3 values.
    Returns None when no upper-limit adjustment is applicable or supported.
    """

    if tooling_check["status"] in {"constraint_exceeded", "manual_review_required"}:
        return None

    sp_entry = op_rec.get("spindle_speed") or {}
    vc_entry = op_rec.get("cutting_speed") or {}
    vf_entry = op_rec.get("feed_rate") or {}
    ap_entry = op_rec.get("depth_of_cut") or {}
    ae_entry = op_rec.get("width_of_cut") or {}
    fz_entry = op_rec.get("feed_per_tooth") or {}
    frev_entry = op_rec.get("feed_per_revolution") or {}
    time_entry = op_rec.get("estimated_cutting_time") or {}
    tool = op_rec.get("tool") or {}

    n_orig = sp_entry.get("value")
    vf_orig = vf_entry.get("value")
    if n_orig is None or vf_orig is None:
        return None

    n_orig = float(n_orig)
    vf_orig = float(vf_orig)
    d_mm = tool.get("cutting_diameter_mm")
    z_teeth = tool.get("teeth_count")
    op_family = op_rec.get("operation_family")

    # Cannot auto-adjust up above cutting speed limit when below machine minimum RPM
    if spindle_check.get("details", {}).get("below_machine_min"):
        return {
            "adjusted": False,
            "reason": "below_machine_minimum_rpm",
            "explanation": "Recommended RPM is below machine minimum spindle RPM; increasing RPM above cutting-data recommendation is not automatically adjusted.",
        }

    sp_limits = spindle_check.get("configured_limit") or {}
    max_rpm_candidates = [
        float(v)
        for v in (sp_limits.get("machine_max_rpm"), sp_limits.get("tool_max_rpm"))
        if v is not None
    ]
    eff_max_rpm = min(max_rpm_candidates) if max_rpm_candidates else None

    feed_limits = feed_check.get("configured_limit") or {}
    eff_max_feed = feed_limits.get("effective_feed_limit_mm_per_min")
    eff_max_feed = float(eff_max_feed) if eff_max_feed is not None else None

    rpm_capped = eff_max_rpm is not None and n_orig > eff_max_rpm + 1e-6
    n_adj = eff_max_rpm if rpm_capped else n_orig

    # Compute adjusted Vc and initial adjusted Vf from n_adj
    if d_mm is not None and float(d_mm) > 0:
        vc_adj = calculate_cutting_speed_m_per_min(float(d_mm), n_adj) if rpm_capped else float(vc_entry.get("value"))
    else:
        vc_adj = vc_entry.get("value")

    if op_family in {"milling", "facing"} and fz_entry.get("value") is not None and z_teeth:
        fz_orig = float(fz_entry["value"])
        vf_from_n = calculate_milling_feed_rate_mm_per_min(fz_orig, int(z_teeth), n_adj)
        fz_adj = fz_orig
        frev_adj = None
    elif op_family in {"drilling", "boring", "turning"} and frev_entry.get("value") is not None:
        frev_orig = float(frev_entry["value"])
        vf_from_n = (
            calculate_turning_feed_rate_mm_per_min(frev_orig, n_adj)
            if op_family == "turning"
            else calculate_drilling_feed_rate_mm_per_min(frev_orig, n_adj)
        )
        frev_adj = frev_orig
        fz_adj = None
    else:
        return None

    feed_capped = eff_max_feed is not None and vf_from_n > eff_max_feed + 1e-6
    if not rpm_capped and not feed_capped:
        return None

    vf_adj = eff_max_feed if feed_capped else vf_from_n
    if feed_capped:
        if op_family in {"milling", "facing"} and z_teeth:
            fz_adj = round(vf_adj / (int(z_teeth) * n_adj), 4)
        elif op_family in {"drilling", "boring", "turning"}:
            frev_adj = round(vf_adj / n_adj, 4)

    # Recalculate MRR consistently
    ap_val = ap_entry.get("value")
    ae_val = ae_entry.get("value")
    mrr_adj = None
    if op_family in {"milling", "facing"} and ap_val is not None and ae_val is not None:
        mrr_adj = calculate_milling_mrr_mm3_per_min(float(ap_val), float(ae_val), vf_adj)
    elif op_family == "turning" and vc_adj is not None and ap_val is not None and frev_adj is not None:
        mrr_adj = calculate_turning_mrr_mm3_per_min(float(vc_adj), float(ap_val), float(frev_adj))

    # Recalculate theoretical cutting time from preserved Phase 6.3 travel length (never invented)
    orig_t_sec = time_entry.get("value")
    t_adj_sec = None
    if orig_t_sec is not None and vf_orig > 0 and vf_adj > 0:
        t_adj_sec = round(float(orig_t_sec) * (vf_orig / vf_adj), 2)

    constraints_applied = []
    if rpm_capped:
        constraints_applied.append(f"spindle_rpm_capped_at_{round(eff_max_rpm, 2)}")
    if feed_capped:
        constraints_applied.append(f"feed_rate_capped_at_{round(eff_max_feed, 2)}")

    return {
        "adjusted": True,
        "source": "machine_limited_adjusted",
        "constraints_applied": constraints_applied,
        "spindle_speed_rpm": round(n_adj, 2),
        "cutting_speed_m_per_min": round(float(vc_adj), 2) if vc_adj is not None else None,
        "feed_rate_mm_per_min": round(vf_adj, 2),
        "feed_per_tooth_mm": fz_adj,
        "feed_per_revolution_mm": frev_adj,
        "material_removal_rate_mm3_per_min": mrr_adj,
        "theoretical_cutting_time_sec": t_adj_sec,
        "assumptions": [
            "Machine-limited candidate preserves original Phase 6.3 recommendation and scales dependent feed/MRR/cutting time against configured machine limits.",
            "Adjusted parameters are machine-constrained engineering candidates, NOT manufacturer-verified cutting settings or CAM toolpaths.",
        ],
    }


# =====================================================================
# END-TO-END PART & OPERATION MACHINE ANALYSIS ORCHESTRATOR
# =====================================================================


def build_not_performed_machine_analysis(
    *,
    machining_parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Explicitly represent CNC workflow results when no CNC machine profile is selected."""

    ops = (machining_parameters or {}).get("operations") or []
    orig_t = sum(
        float(op["estimated_cutting_time"]["value"])
        for op in ops
        if op.get("estimated_cutting_time") and op["estimated_cutting_time"].get("value") is not None
    )
    return {
        "machine_id": None,
        "machine_name": None,
        "machine_type": None,
        "profile_completeness": "not_selected",
        "machine_data_source": "none",
        "validation_status": "not_evaluated",
        "configured_checks_passed": None,
        "working_envelope": {
            "check_name": "working_envelope",
            "status": "not_evaluated",
            "explanation": "No CNC machine profile selected; working envelope validation was not performed.",
        },
        "spindle_validation": {"status": "not_evaluated", "operation_checks": []},
        "feed_validation": {"status": "not_evaluated", "operation_checks": []},
        "tooling_validation": {"status": "not_evaluated", "operation_checks": []},
        "power_validation": {"status": "not_evaluated", "operation_checks": []},
        "torque_validation": {"status": "not_evaluated", "operation_checks": []},
        "original_theoretical_cutting_time_sec": round(orig_t, 2),
        "machine_constrained_cutting_time_sec": None,
        "time_comparison": {
            "original_theoretical_cutting_time_sec": round(orig_t, 2),
            "machine_constrained_cutting_time_sec": None,
            "delta_sec": None,
            "note": "Select a CNC machine profile to evaluate machine constraints and machine-constrained cutting time.",
        },
        "operations": [],
        "warnings": [],
        "assumptions": [
            "No CNC machine profile was selected; missing machine selection does NOT imply unrestricted machine capability."
        ],
        "unavailable_checks": ["all_machine_checks_not_selected"],
    }


def evaluate_machine_capabilities(
    *,
    machine_profile: dict[str, Any] | None,
    part_dimensions_mm: dict[str, float] | None,
    stock_analysis: dict[str, Any] | None,
    machining_parameters: dict[str, Any] | None,
    machining_time_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Validate finished part, raw stock, and Phase 6.3 operation parameters against a selected CNC machine profile.
    """

    if machine_profile is None:
        return build_not_performed_machine_analysis(machining_parameters=machining_parameters)

    validated_machine = validate_machine_profile(machine_profile, allow_existing_id=True)
    completeness = validated_machine["completeness"]
    src = validated_machine["data_source"]

    env_check = validate_working_envelope(
        validated_machine,
        part_dimensions_mm,
        stock_analysis=stock_analysis,
    )

    ops = (machining_parameters or {}).get("operations") or []
    op_evaluations: list[dict[str, Any]] = []
    warnings: list[str] = []
    unavailable_checks: list[str] = []
    assumptions: list[str] = [
        f"Evaluated against machine '{validated_machine['machine_name']}' ({validated_machine['machine_id']}, source: {src}).",
        "Machine envelope check validates axis-aligned part/stock travel bounds only; it does not verify fixturing, chuck jaw clearance, tool collision, or G-code.",
    ]

    if not completeness["is_complete"]:
        warnings.append(
            f"Machine profile '{validated_machine['machine_name']}' is incomplete (missing: {', '.join(completeness['missing_specifications'])}). Missing specifications are not treated as unlimited."
        )

    if env_check["status"] in {"constraint_exceeded", "manual_review_required"}:
        warnings.append(env_check["explanation"])
    elif env_check["status"] == "incomplete_data":
        unavailable_checks.append("working_envelope")

    any_constraint_exceeded = env_check["status"] == "constraint_exceeded"
    any_manual_review = env_check["status"] == "manual_review_required"
    any_incomplete = env_check["status"] == "incomplete_data" or not completeness["is_complete"]

    orig_total_cutting_sec = 0.0
    constrained_total_cutting_sec = 0.0
    any_time_missing = False
    any_param_adjusted = False

    for op in ops:
        op_id = op.get("operation_id")
        op_type = op.get("operation_type") or "unknown"
        op_fam = op.get("operation_family") or "unsupported"
        tool = op.get("tool")
        rpm_val = (op.get("spindle_speed") or {}).get("value")
        vf_val = (op.get("feed_rate") or {}).get("value")
        mrr_val = (op.get("material_removal_rate") or {}).get("value")
        kc_entry = op.get("specific_cutting_energy") or {}
        kc_val = kc_entry.get("value")
        kc_src = kc_entry.get("source")
        orig_t = (op.get("estimated_cutting_time") or {}).get("value")

        tooling_check = validate_tooling_compatibility(
            validated_machine,
            operation_type=op_type,
            operation_family=op_fam,
            tool_spec=tool,
        )
        spindle_check = validate_spindle_rpm(
            validated_machine,
            rpm_val,
            tool_spec=tool,
        )
        feed_check = validate_feed_rate(
            validated_machine,
            vf_val,
            operation_type=op_type,
            axis_label=op.get("axis_label"),
        )
        power_check, torque_check = validate_cutting_power_and_torque(
            validated_machine,
            mrr_mm3_per_min=mrr_val,
            spindle_rpm=rpm_val,
            specific_cutting_energy_n_per_mm2=kc_val,
            energy_source=kc_src,
        )

        limited_candidate = calculate_machine_limited_operation_parameters(
            op,
            machine_profile=validated_machine,
            spindle_check=spindle_check,
            feed_check=feed_check,
            tooling_check=tooling_check,
        )

        checks_for_op = (tooling_check, spindle_check, feed_check, power_check, torque_check)
        for chk in checks_for_op:
            if chk["status"] == "constraint_exceeded":
                any_constraint_exceeded = True
                warnings.append(f"{op_id} ({op_type}): {chk['explanation']}")
            elif chk["status"] == "manual_review_required":
                any_manual_review = True
                warnings.append(f"{op_id} ({op_type}): {chk['explanation']}")
            elif chk["status"] == "incomplete_data":
                any_incomplete = True
                label = f"{op_id}:{chk['check_name']}"
                if label not in unavailable_checks:
                    unavailable_checks.append(label)

        if orig_t is not None:
            orig_total_cutting_sec += float(orig_t)
            if limited_candidate and limited_candidate.get("adjusted") and limited_candidate.get("theoretical_cutting_time_sec") is not None:
                any_param_adjusted = True
                constrained_total_cutting_sec += float(limited_candidate["theoretical_cutting_time_sec"])
            else:
                constrained_total_cutting_sec += float(orig_t)
        else:
            any_time_missing = True

        op_statuses = [c["status"] for c in checks_for_op]
        if "constraint_exceeded" in op_statuses:
            op_overall = "constraint_exceeded"
        elif "manual_review_required" in op_statuses:
            op_overall = "manual_review_required"
        elif "incomplete_data" in op_statuses:
            op_overall = "incomplete_data"
        else:
            op_overall = "passed"

        op_evaluations.append(
            {
                "operation_id": op_id,
                "feature_id": op.get("feature_id"),
                "operation_type": op_type,
                "operation_family": op_fam,
                "axis_label": op.get("axis_label"),
                "overall_status": op_overall,
                "original_parameters": {
                    "cutting_speed_m_per_min": (op.get("cutting_speed") or {}).get("value"),
                    "spindle_speed_rpm": rpm_val,
                    "feed_rate_mm_per_min": vf_val,
                    "feed_per_tooth_mm": (op.get("feed_per_tooth") or {}).get("value"),
                    "feed_per_revolution_mm": (op.get("feed_per_revolution") or {}).get("value"),
                    "material_removal_rate_mm3_per_min": mrr_val,
                    "theoretical_cutting_time_sec": orig_t,
                    "data_source": op.get("data_source"),
                },
                "machine_limited_parameters": limited_candidate,
                "tooling_validation": tooling_check,
                "spindle_validation": spindle_check,
                "feed_validation": feed_check,
                "power_validation": power_check,
                "torque_validation": torque_check,
            }
        )

    if any_constraint_exceeded:
        overall_status = "constraint_exceeded"
    elif any_manual_review:
        overall_status = "manual_review_required"
    elif any_incomplete:
        overall_status = "incomplete_data"
    else:
        overall_status = "passed"

    configured_checks_passed = not any_constraint_exceeded and not any_manual_review

    orig_total_rounded = round(orig_total_cutting_sec, 2)
    constrained_rounded = (
        round(constrained_total_cutting_sec, 2)
        if not any_time_missing or constrained_total_cutting_sec > 0
        else None
    )
    delta_sec = (
        round(constrained_rounded - orig_total_rounded, 2)
        if constrained_rounded is not None
        else None
    )

    tb = (machining_time_result or {}).get("time_breakdown") or {}
    heuristic_cycle_sec = tb.get("cycle_time_per_part_sec")

    def _agg_domain_status(key: str) -> dict[str, Any]:
        checks = [op_ev[key] for op_ev in op_evaluations]
        statuses = [c["status"] for c in checks]
        if not statuses:
            st = "not_evaluated"
        elif "constraint_exceeded" in statuses:
            st = "constraint_exceeded"
        elif "manual_review_required" in statuses:
            st = "manual_review_required"
        elif "incomplete_data" in statuses:
            st = "incomplete_data"
        else:
            st = "passed"
        return {
            "status": st,
            "operation_checks": checks,
        }

    warnings = list(dict.fromkeys(warnings))
    assumptions.append(
        "Time comparisons distinguish heuristic PRAGMA cycle time, Phase 6.3 unconstrained theoretical cutting time, "
        "and machine-constrained theoretical cutting time; none represent validated client production cycle times."
    )

    return {
        "machine_id": validated_machine["machine_id"],
        "machine_name": validated_machine["machine_name"],
        "manufacturer": validated_machine.get("manufacturer"),
        "model": validated_machine.get("model"),
        "machine_type": validated_machine["machine_type"],
        "machine_type_label": MACHINE_TYPE_LABELS.get(validated_machine["machine_type"], validated_machine["machine_type"]),
        "profile_completeness": completeness["configuration_status"],
        "missing_machine_specifications": completeness["missing_specifications"],
        "machine_data_source": src,
        "validation_status": overall_status,
        "configured_checks_passed": configured_checks_passed,
        "working_envelope": env_check,
        "spindle_validation": _agg_domain_status("spindle_validation"),
        "feed_validation": _agg_domain_status("feed_validation"),
        "tooling_validation": _agg_domain_status("tooling_validation"),
        "power_validation": _agg_domain_status("power_validation"),
        "torque_validation": _agg_domain_status("torque_validation"),
        "original_theoretical_cutting_time_sec": orig_total_rounded,
        "machine_constrained_cutting_time_sec": constrained_rounded,
        "time_comparison": {
            "heuristic_cycle_time_per_part_sec": heuristic_cycle_sec,
            "original_theoretical_cutting_time_sec": orig_total_rounded,
            "machine_constrained_cutting_time_sec": constrained_rounded,
            "delta_sec": delta_sec,
            "parameters_adjusted_for_machine": any_param_adjusted,
            "note": (
                f"Machine RPM/feed constraints added {delta_sec} s to theoretical active cutting time."
                if delta_sec is not None and delta_sec > 0.01
                else "No upper RPM/feed clamping altered theoretical active cutting time."
            ),
        },
        "operations": op_evaluations,
        "warnings": warnings,
        "assumptions": assumptions,
        "unavailable_checks": unavailable_checks,
    }
