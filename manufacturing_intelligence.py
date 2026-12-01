import math
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import cadquery as cq
import numpy as np
import trimesh

ROOT_DIR = Path(__file__).resolve().parent
VENV_APP_DIR = ROOT_DIR / "venv"
if str(VENV_APP_DIR) not in sys.path:
    sys.path.insert(0, str(VENV_APP_DIR))

from cost_engine import estimate_cost, parse_print_time  # noqa: E402
from slicer_engine import slice_stl  # noqa: E402

from cnc_cost_engine import CNC_MATERIAL_RATES, validate_quantity  # noqa: E402
from cnc_machining_time import validate_material  # noqa: E402
from cnc_pipeline import load_step_shape, run_cnc_pipeline  # noqa: E402
from shop_profiles import get_shop_profile  # noqa: E402


METAL_MATERIALS = {
    "aluminum_6061",
    "brass_360",
    "mild_steel",
    "stainless_steel_304",
}

POLYMER_MATERIALS = {
    "acetal_pom",
}

VALID_APPLICATION_INTENTS = {"end_use", "prototype"}

DEFAULT_INTELLIGENCE_CONFIG: dict[str, Any] = {
    "printer_build_volume_mm": None,
    "cnc_max_envelope_mm": None,
    "low_volume_threshold": 10,
    "medium_volume_threshold": 100,
    "suitability_disqualification_threshold": 40.0,
    "weight_suitability": 0.55,
    "weight_cost": 0.30,
    "weight_time": 0.15,
}


def validate_application_intent(application_intent: str) -> str:
    """Validate requested part application intent ('end_use' or 'prototype')."""

    if not isinstance(application_intent, str) or not application_intent.strip():
        raise ValueError("application_intent must be a non-empty string.")
    intent = application_intent.strip().lower()
    if intent not in VALID_APPLICATION_INTENTS:
        supported = ", ".join(sorted(VALID_APPLICATION_INTENTS))
        raise ValueError(
            f"Unsupported application_intent '{application_intent}'. "
            f"Supported values: {supported}"
        )
    return intent


def _validate_envelope_dict(value: Any, name: str) -> dict[str, float] | None:
    """Validate an optional 3D build-envelope dict {'x': ..., 'y': ..., 'z': ...}."""

    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"Setting '{name}' must be a dictionary or None.")
    required = {"x", "y", "z"}
    if set(value) != required:
        raise ValueError(
            f"Setting '{name}' must contain exact keys x, y, z."
        )
    parsed = {}
    for axis in ("x", "y", "z"):
        val = value[axis]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"Setting '{name}.{axis}' must be numeric.")
        if not math.isfinite(val) or val <= 0:
            raise ValueError(
                f"Setting '{name}.{axis}' must be a positive finite number."
            )
        parsed[axis] = float(val)
    return parsed


def validate_intelligence_config(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate Manufacturing Intelligence decision and threshold configuration."""

    validated = DEFAULT_INTELLIGENCE_CONFIG.copy()
    if config is None:
        return validated

    if not isinstance(config, dict):
        raise ValueError("Configuration must be a dictionary.")

    unknown_keys = set(config) - set(DEFAULT_INTELLIGENCE_CONFIG)
    if unknown_keys:
        unknown = ", ".join(sorted(unknown_keys))
        raise ValueError(f"Unknown configuration setting(s): {unknown}")

    validated.update(config)

    validated["printer_build_volume_mm"] = _validate_envelope_dict(
        validated["printer_build_volume_mm"],
        "printer_build_volume_mm",
    )
    validated["cnc_max_envelope_mm"] = _validate_envelope_dict(
        validated["cnc_max_envelope_mm"],
        "cnc_max_envelope_mm",
    )

    for key in (
        "low_volume_threshold",
        "medium_volume_threshold",
        "suitability_disqualification_threshold",
        "weight_suitability",
        "weight_cost",
        "weight_time",
    ):
        val = validated[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"Setting '{key}' must be numeric.")
        if not math.isfinite(val) or val < 0:
            raise ValueError(
                f"Setting '{key}' must be a non-negative finite number."
            )
        validated[key] = float(val)

    validated["low_volume_threshold"] = int(validated["low_volume_threshold"])
    validated["medium_volume_threshold"] = int(validated["medium_volume_threshold"])

    if validated["low_volume_threshold"] < 1:
        raise ValueError("Setting 'low_volume_threshold' must be >= 1.")
    if validated["medium_volume_threshold"] < validated["low_volume_threshold"]:
        raise ValueError(
            "Setting 'medium_volume_threshold' must be >= 'low_volume_threshold'."
        )
    if validated["suitability_disqualification_threshold"] > 100:
        raise ValueError(
            "Setting 'suitability_disqualification_threshold' must be <= 100."
        )

    weight_sum = (
        validated["weight_suitability"]
        + validated["weight_cost"]
        + validated["weight_time"]
    )
    if weight_sum <= 0:
        raise ValueError("Decision weights must sum to a positive number.")

    return validated


def _check_envelope_fit(
    dimensions_mm: dict[str, float] | None,
    envelope_mm: dict[str, float] | None,
) -> dict[str, Any]:
    """Check whether part dimensions fit inside a configured machine envelope."""

    if envelope_mm is None:
        return {"status": "not_configured", "fits": None}
    if not dimensions_mm:
        return {"status": "dimensions_missing", "fits": None}

    part_sorted = sorted(float(dimensions_mm[a]) for a in ("x", "y", "z"))
    env_sorted = sorted(float(envelope_mm[a]) for a in ("x", "y", "z"))
    fits_oriented = all(p <= e + 1e-6 for p, e in zip(part_sorted, env_sorted))

    return {
        "status": "checked",
        "fits": fits_oriented,
        "part_dimensions_mm": dimensions_mm,
        "envelope_mm": envelope_mm,
    }


def _extract_printing_summary(
    printing_result: dict[str, Any] | None,
    quantity: int,
) -> dict[str, Any]:
    """Normalize Phase 1 3D printing output without inventing missing fields."""

    if not printing_result or printing_result.get("status") == "unavailable":
        return {
            "process": "3d_printing",
            "available": False,
            "unavailable_reason": (
                (printing_result or {}).get("reason")
                or "3D printing analysis was not provided."
            ),
        }

    contract = printing_result.get("manufacturing_result") or {}
    cost_est = (
        printing_result.get("cost_estimate")
        or contract.get("cost_estimate")
        or {}
    )
    mfg_data = (
        printing_result.get("manufacturing_data")
        or contract.get("manufacturing_data")
        or {}
    )

    cost_breakdown = cost_est.get("cost_breakdown")
    if not cost_breakdown or "selling_price" not in cost_breakdown:
        return {
            "process": "3d_printing",
            "available": False,
            "unavailable_reason": (
                "3D printing cost breakdown is missing or incomplete."
            ),
        }

    unit_production_cost = float(cost_breakdown["production_cost"])
    unit_selling_price = float(cost_breakdown["selling_price"])
    unit_base_cost = float(cost_breakdown["base_cost"])

    mfg_timing = cost_est.get("manufacturing") or {}
    unit_time_sec = mfg_timing.get("print_time_seconds")
    if unit_time_sec is None and mfg_data.get("print_time"):
        unit_time_sec = parse_print_time(mfg_data["print_time"])

    unit_weight_g = mfg_data.get("filament_weight_g")
    if unit_weight_g is None:
        unit_weight_g = mfg_timing.get("filament_weight_g")

    geometry = printing_result.get("geometry") or {}
    quality_assessment = printing_result.get("quality_assessment") or {}
    topology = printing_result.get("topology") or {}

    return {
        "process": "3d_printing",
        "available": True,
        "engine": printing_result.get("engine") or contract.get("engine") or "PrusaSlicer",
        "currency": cost_est.get("currency", "INR"),
        "quantity": quantity,
        "batch_scaling_model": "linear_unit_scaling",
        "unit_base_cost": round(unit_base_cost, 2),
        "unit_production_cost": round(unit_production_cost, 2),
        "unit_selling_price": round(unit_selling_price, 2),
        "batch_production_cost": round(unit_production_cost * quantity, 2),
        "batch_selling_price": round(unit_selling_price * quantity, 2),
        "setup_cost_total": 0.0,
        "setup_cost_per_part": 0.0,
        "unit_time_sec": (
            round(float(unit_time_sec), 2) if unit_time_sec is not None else None
        ),
        "setup_time_sec": 0.0,
        "total_time_sec": (
            round(float(unit_time_sec) * quantity, 2)
            if unit_time_sec is not None
            else None
        ),
        "unit_material_usage_g": (
            round(float(unit_weight_g), 3) if unit_weight_g is not None else None
        ),
        "total_material_usage_g": (
            round(float(unit_weight_g) * quantity, 3)
            if unit_weight_g is not None
            else None
        ),
        "dimensions_mm": geometry.get("dimensions_mm"),
        "volume_mm3": geometry.get("volume_mm3"),
        "mesh_quality": quality_assessment.get("quality"),
        "mesh_issues": list(quality_assessment.get("issues") or []),
        "is_watertight": topology.get("is_watertight"),
        "cost_breakdown_unit": cost_breakdown,
    }


def _extract_cnc_summary(
    cnc_result: dict[str, Any] | None,
    quantity: int,
) -> dict[str, Any]:
    """Normalize Phase 2 CNC machining output without inventing missing fields."""

    if not cnc_result or cnc_result.get("status") == "unavailable":
        return {
            "process": "cnc_machining",
            "available": False,
            "unavailable_reason": (
                (cnc_result or {}).get("reason")
                or "CNC machining analysis was not provided."
            ),
        }

    contract = cnc_result.get("manufacturing_result") or {}
    cost_est = (
        cnc_result.get("cost_estimate")
        or contract.get("cost_estimate")
        or {}
    )
    interpretation = cnc_result.get("feature_interpretation") or {}
    analysis = contract.get("analysis") or {}
    machining_time = cnc_result.get("machining_time") or {}
    mfg_data = contract.get("manufacturing_data") or {}

    cost_breakdown = cost_est.get("cost_breakdown")
    if not cost_breakdown or "selling_price" not in cost_breakdown:
        return {
            "process": "cnc_machining",
            "available": False,
            "unavailable_reason": (
                "CNC cost breakdown is missing or incomplete."
            ),
        }

    cnc_qty = int(cost_est.get("quantity") or mfg_data.get("quantity") or quantity)
    time_breakdown = (
        machining_time.get("time_breakdown")
        or mfg_data.get("time_breakdown")
        or {}
    )
    setup_summary = (
        machining_time.get("setup_summary")
        or mfg_data.get("setup_summary")
        or {}
    )
    stock_summary = (
        machining_time.get("stock_and_bulk_summary")
        or mfg_data.get("stock_and_bulk_summary")
        or {}
    )
    feature_estimates = (
        machining_time.get("feature_estimates")
        or mfg_data.get("feature_estimates")
        or []
    )

    part_summary = (
        interpretation.get("part_summary")
        or analysis.get("part_summary")
        or {}
    )
    op_summary = (
        interpretation.get("operation_summary")
        or analysis.get("operation_summary")
        or {}
    )
    geometry = (
        cnc_result.get("geometry")
        or analysis.get("geometry")
        or {}
    )

    unit_production_cost = float(cost_breakdown["production_cost"])
    unit_selling_price = float(cost_breakdown["selling_price"])
    batch_summary = cost_est.get("batch_summary") or {}
    batch_production_cost = float(
        batch_summary.get("total_production_cost", unit_production_cost * cnc_qty)
    )
    batch_selling_price = float(
        batch_summary.get("total_selling_price", unit_selling_price * cnc_qty)
    )

    unit_cycle_sec = float(time_breakdown.get("cycle_time_per_part_sec", 0.0))
    setup_time_sec = float(time_breakdown.get("setup_time_sec", 0.0))
    total_time_sec = round(setup_time_sec + unit_cycle_sec * cnc_qty, 2)

    setup_cost_per_part = float(cost_breakdown.get("setup_cost_per_part", 0.0))
    tooling_cost_per_part = float(cost_breakdown.get("tooling_cost_per_part", 0.0))

    mat_info = cost_est.get("material") or {}
    stock_mass_g = mat_info.get("stock_mass_g")

    manual_review_count = sum(
        1 for f in feature_estimates if f.get("requires_manual_review")
    )
    low_conf_count = sum(
        1 for f in feature_estimates if f.get("confidence_level") == "low"
    )

    return {
        "process": "cnc_machining",
        "available": True,
        "engine": cnc_result.get("engine") or contract.get("engine") or "Pragma CNC Engine",
        "estimation_mode": cost_est.get("estimation_mode", "preliminary_heuristic"),
        "currency": cost_est.get("currency", "INR"),
        "quantity": cnc_qty,
        "material": mat_info,
        "unit_base_cost": float(cost_breakdown["base_cost"]),
        "unit_production_cost": round(unit_production_cost, 2),
        "unit_selling_price": round(unit_selling_price, 2),
        "batch_production_cost": round(batch_production_cost, 2),
        "batch_selling_price": round(batch_selling_price, 2),
        "setup_cost_per_part": round(setup_cost_per_part, 2),
        "setup_cost_total": round(setup_cost_per_part * cnc_qty, 2),
        "tooling_cost_per_part": round(tooling_cost_per_part, 2),
        "unit_time_sec": round(unit_cycle_sec, 2),
        "setup_time_sec": round(setup_time_sec, 2),
        "total_time_sec": total_time_sec,
        "unit_material_usage_g": (
            round(float(stock_mass_g), 3) if stock_mass_g is not None else None
        ),
        "total_material_usage_g": (
            round(float(stock_mass_g) * cnc_qty, 3)
            if stock_mass_g is not None
            else None
        ),
        "finished_part_mass_g": mat_info.get("finished_part_mass_g"),
        "dimensions_mm": (
            geometry.get("dimensions_mm") or part_summary.get("dimensions_mm")
        ),
        "volume_mm3": geometry.get("volume_mm3"),
        "solid_count": geometry.get("solid_count", 1),
        "distinct_axis_count": part_summary.get("distinct_axis_count", 1),
        "multi_setup_required": bool(part_summary.get("multi_setup_required", False)),
        "is_coaxial_part": bool(part_summary.get("is_coaxial_part", False)),
        "cylindrical_feature_count": part_summary.get(
            "cylindrical_feature_count", len(feature_estimates)
        ),
        "other_face_count": part_summary.get("other_face_count", 0),
        "average_confidence_score": part_summary.get("average_confidence_score"),
        "distinct_tool_count": setup_summary.get("distinct_tool_count", 1),
        "has_bulk_milling": stock_summary.get("has_bulk_milling", True),
        "operations": list(
            (op_summary.get("primary_operation_counts") or {}).keys()
        ) or list(mfg_data.get("operations") or []),
        "manual_review_count": manual_review_count,
        "low_confidence_count": low_conf_count,
        "uncertainty_range": cost_est.get("uncertainty_range") or {},
        "cost_breakdown_unit": cost_breakdown,
        "settings_used": cost_est.get("settings_used") or {},
        "warnings": list(
            cnc_result.get("warnings")
            or contract.get("warnings")
            or cost_est.get("uncertainties")
            or []
        ),
    }


def _score_printing_suitability(
    printing: dict[str, Any],
    cnc: dict[str, Any],
    material_key: str,
    application_intent: str,
    quantity: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Rule-based suitability scoring for FDM 3D printing."""

    if not printing["available"]:
        return {
            "available": False,
            "feasible": False,
            "material_compatible": False,
            "score": 0.0,
            "rating": "unavailable",
            "envelope_check": {"status": "not_evaluated", "fits": None},
            "factors": [],
            "strengths": [],
            "limitations": [printing["unavailable_reason"]],
        }

    score = 75.0
    feasible = True
    factors = []
    strengths = []
    limitations = []

    def _apply(name: str, delta: float, detail: str):
        nonlocal score
        score += delta
        factors.append({"factor": name, "impact": delta, "detail": detail})
        if delta > 0:
            strengths.append(detail)
        elif delta < 0:
            limitations.append(detail)

    # 1. Material compatibility
    is_metal = material_key in METAL_MATERIALS
    if is_metal and application_intent == "end_use":
        material_compatible = False
        _apply(
            "material_compatibility",
            -45.0,
            f"Configured FFF 3D printing uses polymer filament and cannot produce end-use {material_key} metal parts.",
        )
    elif is_metal and application_intent == "prototype":
        material_compatible = True
        _apply(
            "prototype_material_substitution",
            5.0,
            f"Polymer FFF printing is suitable for form/fit prototyping ahead of {material_key} production.",
        )
    else:
        material_compatible = True
        _apply(
            "material_compatibility",
            5.0,
            "Polymer FFF printing is compatible with non-metallic part requirements.",
        )

    # 2. Envelope check (only if configured)
    dims = printing.get("dimensions_mm") or (cnc.get("dimensions_mm") if cnc.get("available") else None)
    env_check = _check_envelope_fit(dims, config["printer_build_volume_mm"])
    if env_check["status"] == "checked":
        if env_check["fits"]:
            _apply(
                "build_volume_fit",
                5.0,
                "Part fits within the configured 3D printer build envelope.",
            )
        else:
            feasible = False
            _apply(
                "build_volume_exceeded",
                -55.0,
                "Part dimensions exceed the configured 3D printer build envelope.",
            )

    # 3. Mesh quality (if available)
    mesh_quality = printing.get("mesh_quality")
    if mesh_quality == "good" and printing.get("is_watertight"):
        _apply(
            "mesh_topology",
            5.0,
            "Mesh is watertight with clean topology for slicing.",
        )
    elif mesh_quality == "needs_review":
        _apply(
            "mesh_topology_issues",
            -20.0,
            "Mesh quality requires review (" + "; ".join(printing.get("mesh_issues") or ["topology defects"]) + ").",
        )

    # 4. Quantity scaling
    if quantity <= config["low_volume_threshold"]:
        _apply(
            "low_volume_production",
            15.0,
            f"Quantity ({quantity}) is in the low-volume range where zero setup overhead favors 3D printing.",
        )
    elif quantity > config["medium_volume_threshold"]:
        _apply(
            "high_volume_scaling",
            -20.0,
            f"High quantity ({quantity}) scales linearly with print time and lacks batch setup amortization.",
        )

    # 5. Geometric complexity advantages (when CNC geometry is also available)
    if cnc.get("available"):
        if cnc["other_face_count"] > 0 or cnc["distinct_axis_count"] > 2:
            _apply(
                "geometric_complexity_advantage",
                10.0,
                "Additive fabrication avoids multi-setup fixturing on multi-axis or non-planar surfaces.",
            )

    # 6. Print duration check
    total_time = printing.get("total_time_sec")
    if total_time is not None and total_time > 86400:
        _apply(
            "extended_batch_print_time",
            -10.0,
            f"Total batch print time ({total_time / 3600:.1f} hours) is lengthy for single-printer execution.",
        )

    limitations.append(
        "Layer-by-layer FFF prints have anisotropic mechanical strength and coarser tolerances than machined parts."
    )

    clamped = round(max(0.0, min(100.0, score)), 1)
    rating = "high" if clamped >= 75 else ("medium" if clamped >= 50 else "low")

    return {
        "available": True,
        "feasible": feasible,
        "material_compatible": material_compatible,
        "score": clamped,
        "rating": rating,
        "envelope_check": env_check,
        "factors": factors,
        "strengths": strengths,
        "limitations": limitations,
    }


def _score_cnc_suitability(
    cnc: dict[str, Any],
    material_key: str,
    quantity: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Rule-based suitability scoring for CNC machining."""

    if not cnc["available"]:
        return {
            "available": False,
            "feasible": False,
            "material_compatible": False,
            "score": 0.0,
            "rating": "unavailable",
            "envelope_check": {"status": "not_evaluated", "fits": None},
            "factors": [],
            "strengths": [],
            "limitations": [cnc["unavailable_reason"]],
        }

    score = 75.0
    feasible = True
    factors = []
    strengths = []
    limitations = []

    def _apply(name: str, delta: float, detail: str):
        nonlocal score
        score += delta
        factors.append({"factor": name, "impact": delta, "detail": detail})
        if delta > 0:
            strengths.append(detail)
        elif delta < 0:
            limitations.append(detail)

    # 1. Envelope check (only if configured)
    env_check = _check_envelope_fit(
        cnc.get("dimensions_mm"),
        config["cnc_max_envelope_mm"],
    )
    if env_check["status"] == "checked":
        if env_check["fits"]:
            _apply(
                "cnc_envelope_fit",
                5.0,
                "Part fits within the configured CNC machining envelope.",
            )
        else:
            feasible = False
            _apply(
                "cnc_envelope_exceeded",
                -55.0,
                "Part dimensions exceed the configured CNC machining envelope.",
            )

    # 2. Material machinability
    _, mat_preset = validate_material(material_key)
    machinability = mat_preset["machinability_factor"]
    if machinability >= 0.8:
        _apply(
            "high_machinability",
            10.0,
            f"{mat_preset['label']} has high machinability (factor {machinability:.2f}).",
        )
    elif machinability < 0.5:
        _apply(
            "low_machinability",
            -5.0,
            f"{mat_preset['label']} has lower machinability (factor {machinability:.2f}), increasing cycle time and tool wear.",
        )

    # 3. Recognized features and confidence
    cyl_count = cnc["cylindrical_feature_count"]
    avg_conf = cnc.get("average_confidence_score")
    if cyl_count > 0 and avg_conf is not None and avg_conf >= 0.75:
        _apply(
            "recognized_machining_features",
            10.0,
            f"{cyl_count} cylindrical feature(s) interpreted with high confidence ({avg_conf:.2f}).",
        )
    elif cyl_count == 0:
        _apply(
            "no_cylindrical_features",
            -5.0,
            "No cylindrical features detected; CNC estimate covers bulk stock facing/roughing only.",
        )

    if cnc["is_coaxial_part"] and not cnc["has_bulk_milling"]:
        _apply(
            "axisymmetric_turning_fit",
            5.0,
            "Coaxial geometry aligns cleanly with single-setup turning.",
        )

    # 4. Multi-setup complexity
    axis_count = cnc["distinct_axis_count"]
    if axis_count == 2:
        _apply(
            "two_setup_orientation",
            -5.0,
            "Features span 2 axes, requiring refixturing or 2-setup machining.",
        )
    elif axis_count >= 3:
        _apply(
            "multi_setup_complexity",
            -15.0,
            f"Features span {axis_count} distinct axes, requiring multiple setups or multi-axis indexing.",
        )

    # 5. Feature ambiguity & unmodeled surfaces
    if cnc["manual_review_count"] > 0:
        _apply(
            "manual_review_features",
            -15.0,
            f"{cnc['manual_review_count']} feature(s) require manual CAM review.",
        )
    if cnc["low_confidence_count"] > 0:
        _apply(
            "low_confidence_features",
            -10.0,
            f"{cnc['low_confidence_count']} feature(s) have low interpretation confidence.",
        )
    if cnc["other_face_count"] > 0:
        _apply(
            "unmodeled_non_cylindrical_faces",
            -10.0,
            f"Part contains {cnc['other_face_count']} non-planar/non-cylindrical face(s) not modeled in feature time.",
        )
    if cnc["solid_count"] > 1:
        _apply(
            "multi_solid_step",
            -20.0,
            f"STEP file contains {cnc['solid_count']} separate solids; single-body machining assumption may not hold.",
        )

    # 6. Quantity scaling
    if quantity == 1:
        _apply(
            "single_unit_setup_burden",
            -10.0,
            "Single-unit batch absorbs full CNC setup and tooling cost.",
        )
    elif quantity > config["low_volume_threshold"]:
        _apply(
            "batch_amortization",
            15.0,
            f"Batch quantity ({quantity}) amortizes CNC setup and tooling costs effectively.",
        )

    clamped = round(max(0.0, min(100.0, score)), 1)
    rating = "high" if clamped >= 75 else ("medium" if clamped >= 50 else "low")

    return {
        "available": True,
        "feasible": feasible,
        "material_compatible": True,
        "score": clamped,
        "rating": rating,
        "envelope_check": env_check,
        "factors": factors,
        "strengths": strengths,
        "limitations": limitations,
    }


def _compute_cost_comparison(
    printing: dict[str, Any],
    cnc: dict[str, Any],
    quantity: int,
) -> dict[str, Any]:
    """Compare costs and calculate cost crossover quantity when mathematically valid."""

    if not printing["available"] or not cnc["available"]:
        return {
            "comparable": False,
            "reason": "Both processes must be analyzed to compute a cost comparison.",
            "cheaper_process": None,
            "crossover_analysis": {
                "calculable": False,
                "reason": "Requires cost outputs from both 3D printing and CNC machining.",
            },
        }

    p_unit = printing["unit_selling_price"]
    c_unit = cnc["unit_selling_price"]
    p_batch = printing["batch_selling_price"]
    c_batch = cnc["batch_selling_price"]

    cheaper = (
        "3d_printing"
        if p_batch < c_batch
        else ("cnc_machining" if c_batch < p_batch else "equal")
    )
    unit_diff = round(abs(c_unit - p_unit), 2)
    batch_diff = round(abs(c_batch - p_batch), 2)

    higher_unit = max(p_unit, c_unit)
    pct_diff_vs_higher = (
        round((unit_diff / higher_unit) * 100.0, 2) if higher_unit > 0 else None
    )

    # Exact crossover from Phase 2 fixed-vs-variable structure vs linear Phase 1 unit cost
    cnc_settings = cnc.get("settings_used") or {}
    overhead_pct = float(cnc_settings.get("overhead_percent", 15.0))
    profit_pct = float(cnc_settings.get("profit_margin_percent", 20.0))
    markup = (1.0 + overhead_pct / 100.0) * (1.0 + profit_pct / 100.0)

    setup_rate = float(cnc_settings.get("setup_rate_per_hour", 0.0))
    tooling_per_tool = float(cnc_settings.get("tooling_cost_per_tool", 0.0))
    if "setup_rate_per_hour" in cnc_settings:
        fixed_base = (cnc["setup_time_sec"] / 3600.0) * setup_rate + (
            cnc["distinct_tool_count"] * tooling_per_tool
        )
    else:
        fixed_base = (
            (cnc["setup_cost_total"] + cnc["tooling_cost_per_part"] * cnc["quantity"])
            / markup
            if markup > 0
            else 0.0
        )
    fixed_selling_total = round(fixed_base * markup, 2)
    # Recurring per-unit selling price component of CNC
    variable_unit_cnc = max(
        0.0,
        round(
            c_unit - (fixed_selling_total / max(1, cnc["quantity"])),
            4,
        ),
    )

    if variable_unit_cnc < p_unit and fixed_selling_total > 0:
        exact_q = fixed_selling_total / (p_unit - variable_unit_cnc)
        crossover_qty = math.ceil(exact_q)
        crossover = {
            "calculable": True,
            "crossover_quantity": crossover_qty,
            "exact_crossover_units": round(exact_q, 2),
            "cnc_fixed_setup_and_tooling_selling_inr": fixed_selling_total,
            "cnc_recurring_unit_selling_inr": round(variable_unit_cnc, 2),
            "printing_unit_selling_inr": p_unit,
            "note": (
                f"Assuming linear per-unit 3D printing cost (INR {p_unit:.2f}/unit), "
                f"CNC machining becomes more economical at quantity >= {crossover_qty}."
            ),
        }
    elif variable_unit_cnc < p_unit:
        crossover = {
            "calculable": True,
            "crossover_quantity": 1,
            "exact_crossover_units": 1.0,
            "cnc_fixed_setup_and_tooling_selling_inr": fixed_selling_total,
            "cnc_recurring_unit_selling_inr": round(variable_unit_cnc, 2),
            "printing_unit_selling_inr": p_unit,
            "note": "CNC machining is more economical starting from quantity 1.",
        }
    else:
        crossover = {
            "calculable": True,
            "crossover_quantity": None,
            "cnc_fixed_setup_and_tooling_selling_inr": fixed_selling_total,
            "cnc_recurring_unit_selling_inr": round(variable_unit_cnc, 2),
            "printing_unit_selling_inr": p_unit,
            "note": (
                f"CNC recurring unit cost (INR {variable_unit_cnc:.2f}/unit) is "
                f">= linear 3D printing unit cost (INR {p_unit:.2f}/unit); no cost "
                "crossover occurs under current rates."
            ),
        }

    return {
        "comparable": True,
        "currency": "INR",
        "quantity": quantity,
        "cheaper_process": cheaper,
        "unit_selling_price": {
            "3d_printing": p_unit,
            "cnc_machining": c_unit,
            "difference": unit_diff,
            "percentage_difference_vs_higher": pct_diff_vs_higher,
        },
        "batch_selling_price": {
            "3d_printing": p_batch,
            "cnc_machining": c_batch,
            "difference": batch_diff,
            "percentage_difference_vs_higher": pct_diff_vs_higher,
        },
        "cnc_unit_selling_price_range": cnc.get("uncertainty_range", {}).get(
            "unit_selling_price_range"
        ),
        "crossover_analysis": crossover,
    }


def _compute_time_comparison(
    printing: dict[str, Any],
    cnc: dict[str, Any],
    quantity: int,
) -> dict[str, Any]:
    """Compare unit cycle time and total batch production time."""

    if not printing["available"] or not cnc["available"]:
        return {
            "comparable": False,
            "reason": "Both processes must be analyzed to compute a time comparison.",
            "faster_process_total": None,
        }

    p_total = printing.get("total_time_sec")
    c_total = cnc.get("total_time_sec")
    if p_total is None or c_total is None:
        return {
            "comparable": False,
            "reason": "Print or machining time is missing.",
            "faster_process_total": None,
        }

    faster = (
        "3d_printing"
        if p_total < c_total
        else ("cnc_machining" if c_total < p_total else "equal")
    )
    diff_sec = round(abs(c_total - p_total), 2)
    higher = max(p_total, c_total)
    pct_diff = round((diff_sec / higher) * 100.0, 2) if higher > 0 else None

    return {
        "comparable": True,
        "quantity": quantity,
        "faster_process_total": faster,
        "unit_cycle_time_sec": {
            "3d_printing": printing["unit_time_sec"],
            "cnc_machining": cnc["unit_time_sec"],
        },
        "cnc_setup_time_sec": cnc["setup_time_sec"],
        "total_production_time_sec": {
            "3d_printing": p_total,
            "cnc_machining": c_total,
            "difference_sec": diff_sec,
            "percentage_difference_vs_slower": pct_diff,
        },
    }


def _build_recommendation(
    printing: dict[str, Any],
    cnc: dict[str, Any],
    suit_print: dict[str, Any],
    suit_cnc: dict[str, Any],
    cost_cmp: dict[str, Any],
    time_cmp: dict[str, Any],
    material_key: str,
    application_intent: str,
    quantity: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Generate an explainable manufacturing recommendation with confidence & sensitivity."""

    threshold = config["suitability_disqualification_threshold"]

    def _is_eligible(proc_summary: dict[str, Any], suit: dict[str, Any]) -> bool:
        return bool(
            proc_summary["available"]
            and suit["feasible"]
            and suit["material_compatible"]
            and suit["score"] >= threshold
        )

    eligible_print = _is_eligible(printing, suit_print)
    eligible_cnc = _is_eligible(cnc, suit_cnc)

    reasoning = []
    advantages = []
    tradeoffs = []
    sensitivity = []

    if not printing["available"] and not cnc["available"]:
        return {
            "process": "manual_engineering_review",
            "alternative_process": None,
            "confidence": "low",
            "composite_scores": {},
            "reasoning": [
                "Neither 3D printing nor CNC machining analysis produced usable results."
            ],
            "advantages": [],
            "tradeoffs": [
                printing.get("unavailable_reason", "3D printing unavailable"),
                cnc.get("unavailable_reason", "CNC machining unavailable"),
            ],
            "sensitivity_factors": [
                "Provide a valid STEP (.step/.stp) or STL (.stl) file with working slicer/geometry support."
            ],
        }

    # Case 1: Only one process was analyzed
    if printing["available"] != cnc["available"]:
        only_proc = "3d_printing" if printing["available"] else "cnc_machining"
        other_proc = "cnc_machining" if only_proc == "3d_printing" else "3d_printing"
        only_summary = printing if only_proc == "3d_printing" else cnc
        only_suit = suit_print if only_proc == "3d_printing" else suit_cnc
        other_summary = cnc if only_proc == "3d_printing" else printing

        reasoning.append(
            f"Only {only_proc} could be evaluated from the provided input "
            f"({other_proc} unavailable: {other_summary['unavailable_reason']})."
        )
        if not only_suit["feasible"] or not only_suit["material_compatible"]:
            recommended = "manual_engineering_review"
            reasoning.append(
                f"{only_proc} is not suitable for the requested configuration "
                f"(suitability score {only_suit['score']}/100)."
            )
            confidence = "low"
        else:
            recommended = only_proc
            reasoning.append(
                f"{only_proc} scored {only_suit['score']}/100 ({only_suit['rating']} suitability) "
                f"at an estimated INR {only_summary['unit_selling_price']:.2f}/unit."
            )
            confidence = "medium" if only_suit["score"] >= 70 else "low"

        advantages.extend(only_suit["strengths"])
        tradeoffs.extend(only_suit["limitations"])
        tradeoffs.append(
            f"Cross-process comparison could not be performed because {other_proc} data was unavailable."
        )
        sensitivity.append(
            f"Supplying analyzable data for {other_proc} could change the recommendation."
        )

        return {
            "process": recommended,
            "alternative_process": None,
            "confidence": confidence,
            "composite_scores": {only_proc: only_suit["score"]},
            "reasoning": reasoning,
            "advantages": advantages,
            "tradeoffs": tradeoffs,
            "sensitivity_factors": sensitivity,
        }

    # Case 2: Both processes available
    if eligible_cnc and not eligible_print:
        recommended = "cnc_machining"
        alternative = "3d_printing"
        reasoning.append(
            f"CNC machining is recommended because configured FFF 3D printing is unsuitable "
            f"for {application_intent} parts in {material_key} (suitability {suit_print['score']}/100 vs CNC {suit_cnc['score']}/100)."
        )
        if cost_cmp["cheaper_process"] == "3d_printing":
            reasoning.append(
                f"Although polymer 3D printing is lower in estimated cost "
                f"(INR {printing['batch_selling_price']:.2f} vs INR {cnc['batch_selling_price']:.2f}), "
                "price alone does not override material/process eligibility."
            )
            tradeoffs.append(
                f"3D printing could serve as a lower-cost plastic prototype option (INR {printing['unit_selling_price']:.2f}/unit) before CNC machining."
            )
        composite_scores = {
            "cnc_machining": suit_cnc["score"],
            "3d_printing": suit_print["score"],
        }
        confidence = (
            "high"
            if cnc["manual_review_count"] == 0
            and cnc["low_confidence_count"] == 0
            and suit_cnc["score"] >= 70
            else "medium"
        )

    elif eligible_print and not eligible_cnc:
        recommended = "3d_printing"
        alternative = "cnc_machining"
        reasoning.append(
            f"3D printing is recommended because CNC machining scored below the suitability threshold "
            f"({suit_cnc['score']}/100 vs 3D printing {suit_print['score']}/100)."
        )
        composite_scores = {
            "3d_printing": suit_print["score"],
            "cnc_machining": suit_cnc["score"],
        }
        confidence = "medium"

    elif not eligible_print and not eligible_cnc:
        recommended = "manual_engineering_review"
        alternative = None
        reasoning.append(
            "Neither 3D printing nor CNC machining met eligibility and suitability criteria."
        )
        composite_scores = {
            "3d_printing": suit_print["score"],
            "cnc_machining": suit_cnc["score"],
        }
        confidence = "low"

    else:
        # Both eligible -> weighted composite of suitability, cost, and time
        w_suit = config["weight_suitability"]
        w_cost = config["weight_cost"]
        w_time = config["weight_time"]
        w_total = w_suit + w_cost + w_time

        min_cost = min(printing["batch_selling_price"], cnc["batch_selling_price"])
        p_cost_score = (
            100.0 * (min_cost / printing["batch_selling_price"])
            if printing["batch_selling_price"] > 0
            else 100.0
        )
        c_cost_score = (
            100.0 * (min_cost / cnc["batch_selling_price"])
            if cnc["batch_selling_price"] > 0
            else 100.0
        )

        p_time = printing["total_time_sec"] or 1.0
        c_time = cnc["total_time_sec"] or 1.0
        min_time = min(p_time, c_time)
        p_time_score = 100.0 * (min_time / p_time)
        c_time_score = 100.0 * (min_time / c_time)

        comp_print = round(
            (w_suit * suit_print["score"] + w_cost * p_cost_score + w_time * p_time_score)
            / w_total,
            2,
        )
        comp_cnc = round(
            (w_suit * suit_cnc["score"] + w_cost * c_cost_score + w_time * c_time_score)
            / w_total,
            2,
        )
        composite_scores = {
            "3d_printing": comp_print,
            "cnc_machining": comp_cnc,
        }

        if comp_print >= comp_cnc:
            recommended = "3d_printing"
            alternative = "cnc_machining"
        else:
            recommended = "cnc_machining"
            alternative = "3d_printing"

        rec_suit = suit_print if recommended == "3d_printing" else suit_cnc
        alt_suit = suit_cnc if recommended == "3d_printing" else suit_print

        reasoning.append(
            f"{recommended} achieved a higher composite decision score "
            f"({composite_scores[recommended]:.1f} vs {composite_scores[alternative]:.1f}) "
            f"combining suitability ({rec_suit['score']}/100 vs {alt_suit['score']}/100), "
            "cost, and production time."
        )
        if cost_cmp["cheaper_process"] == recommended:
            reasoning.append(
                f"{recommended} is also lower in estimated cost for quantity {quantity} "
                f"(difference INR {cost_cmp['batch_selling_price']['difference']:.2f}, "
                f"{cost_cmp['batch_selling_price']['percentage_difference_vs_higher']:.1f}%)."
            )
        elif cost_cmp["cheaper_process"] == alternative:
            reasoning.append(
                f"Although {alternative} is lower in estimated batch cost by "
                f"INR {cost_cmp['batch_selling_price']['difference']:.2f}, "
                f"{recommended} won on overall suitability and production balance."
            )

        if time_cmp.get("comparable") and time_cmp["faster_process_total"] == recommended:
            reasoning.append(
                f"{recommended} has shorter estimated total production time "
                f"({time_cmp['total_production_time_sec'][recommended]:.1f}s vs "
                f"{time_cmp['total_production_time_sec'][alternative]:.1f}s)."
            )

        margin = abs(comp_print - comp_cnc)
        cnc_range = cost_cmp.get("cnc_unit_selling_price_range") or []
        price_overlaps = (
            len(cnc_range) == 2
            and cnc_range[0] <= printing["unit_selling_price"] <= cnc_range[1]
        )
        if margin < 5.0 or price_overlaps:
            confidence = "medium" if margin >= 2.0 else "low"
        elif cnc["manual_review_count"] > 0 or cnc["low_confidence_count"] > 0:
            confidence = "medium"
        else:
            confidence = "high"

    # Advantages and tradeoffs
    if recommended == "3d_printing":
        advantages.extend(suit_print["strengths"])
        tradeoffs.extend(suit_print["limitations"])
        tradeoffs.extend(
            [f"Alternative (CNC machining): {s}" for s in suit_cnc["strengths"][:2]]
        )
    elif recommended == "cnc_machining":
        advantages.extend(suit_cnc["strengths"])
        tradeoffs.extend(suit_cnc["limitations"])
        tradeoffs.extend(
            [f"Alternative (3D printing): {s}" for s in suit_print["strengths"][:2]]
        )

    # Sensitivity factors (objective 10)
    crossover = cost_cmp.get("crossover_analysis") or {}
    if crossover.get("calculable") and crossover.get("crossover_quantity"):
        sensitivity.append(
            f"Batch quantity: CNC machining crosses below linear 3D printing unit cost at quantity >= {crossover['crossover_quantity']}."
        )
    if material_key in METAL_MATERIALS and application_intent == "end_use":
        sensitivity.append(
            "Changing application_intent from 'end_use' to 'prototype' would make polymer 3D printing eligible at lower unit cost."
        )
    sensitivity.append(
        "Tight dimensional tolerances, surface finish (Ra), or thread specs (absent from CAD geometry) favor CNC machining."
    )
    if cnc["manual_review_count"] > 0 or cnc["low_confidence_count"] > 0:
        sensitivity.append(
            "Resolving ambiguous or low-confidence CNC CAD features during CAM review could shift machining time and cost."
        )

    return {
        "process": recommended,
        "alternative_process": alternative,
        "confidence": confidence,
        "composite_scores": composite_scores,
        "reasoning": reasoning,
        "advantages": advantages,
        "tradeoffs": tradeoffs,
        "sensitivity_factors": sensitivity,
    }


def compare_manufacturing_processes(
    printing_result: dict[str, Any] | None = None,
    cnc_result: dict[str, Any] | None = None,
    quantity: int = 1,
    material: str = "aluminum_6061",
    application_intent: str = "end_use",
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Compare Phase 1 (3D Printing) and Phase 2 (CNC Machining) outputs and produce
    an explainable Manufacturing Intelligence recommendation.
    """

    qty = validate_quantity(quantity)
    material_key, material_info = validate_material(material)
    intent = validate_application_intent(application_intent)
    cfg = validate_intelligence_config(config)

    printing_summary = _extract_printing_summary(printing_result, qty)
    cnc_summary = _extract_cnc_summary(cnc_result, qty)

    if cnc_summary["available"] and cnc_summary["quantity"] != qty:
        raise ValueError(
            f"CNC result quantity ({cnc_summary['quantity']}) does not match "
            f"requested comparison quantity ({qty})."
        )

    suit_print = _score_printing_suitability(
        printing=printing_summary,
        cnc=cnc_summary,
        material_key=material_key,
        application_intent=intent,
        quantity=qty,
        config=cfg,
    )
    suit_cnc = _score_cnc_suitability(
        cnc=cnc_summary,
        material_key=material_key,
        quantity=qty,
        config=cfg,
    )

    cost_cmp = _compute_cost_comparison(printing_summary, cnc_summary, qty)
    time_cmp = _compute_time_comparison(printing_summary, cnc_summary, qty)

    recommendation = _build_recommendation(
        printing=printing_summary,
        cnc=cnc_summary,
        suit_print=suit_print,
        suit_cnc=suit_cnc,
        cost_cmp=cost_cmp,
        time_cmp=time_cmp,
        material_key=material_key,
        application_intent=intent,
        quantity=qty,
        config=cfg,
    )

    processes = [
        {
            "process": "3d_printing",
            "available": printing_summary["available"],
            "suitability_score": suit_print["score"],
            "suitability_rating": suit_print["rating"],
            "material_compatible": suit_print["material_compatible"],
            "summary": printing_summary,
        },
        {
            "process": "cnc_machining",
            "available": cnc_summary["available"],
            "suitability_score": suit_cnc["score"],
            "suitability_rating": suit_cnc["rating"],
            "material_compatible": suit_cnc["material_compatible"],
            "summary": cnc_summary,
        },
    ]

    warnings = []
    uncertainties = [
        "All cost and time outputs are preliminary engineering estimates, not exact supplier quotations.",
    ]

    if printing_summary["available"]:
        if qty > 1:
            uncertainties.append(
                "3D printing batch cost and time scale Phase 1's single-unit estimate linearly without build-plate nesting or bulk filament discounts."
            )
        if printing_summary.get("mesh_issues"):
            warnings.extend(printing_summary["mesh_issues"])
    else:
        warnings.append(
            f"3D printing unavailable: {printing_summary['unavailable_reason']}"
        )

    if cnc_summary["available"]:
        uncertainties.extend(cnc_summary.get("warnings") or [])
    else:
        warnings.append(
            f"CNC machining unavailable: {cnc_summary['unavailable_reason']}"
        )

    # Deduplicate preserving order
    def _dedup(seq):
        seen = set()
        out = []
        for item in seq:
            if item not in seen:
                seen.add(item)
                out.append(item)
        return out

    return {
        "status": "success",
        "estimation_disclaimer": (
            "Preliminary heuristic comparison based on Phase 1 and Phase 2 outputs; "
            "not a binding supplier quotation."
        ),
        "quantity": qty,
        "material": {
            "key": material_key,
            "label": material_info["label"],
            "application_intent": intent,
        },
        "comparison": {
            "processes": processes,
            "cost_comparison": cost_cmp,
            "time_comparison": time_cmp,
        },
        "suitability": {
            "3d_printing": suit_print,
            "cnc_machining": suit_cnc,
        },
        "recommendation": recommendation,
        "warnings": _dedup(warnings),
        "uncertainties": _dedup(uncertainties),
        "config_used": cfg,
    }


def _analyze_stl_for_intelligence(stl_path: Path) -> dict[str, Any]:
    """Run Phase 1 STL geometry analysis, PrusaSlicer, and cost estimation."""

    from main import analyze_topology, assess_mesh_quality

    mesh = trimesh.load(
        str(stl_path),
        file_type="stl",
        force="mesh",
        process=False,
    )
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        raise ValueError("STL file does not contain valid 3D mesh geometry.")
    if not np.isfinite(mesh.vertices).all():
        raise ValueError("STL mesh contains invalid coordinates.")

    extents = mesh.extents
    geometry = {
        "dimensions_mm": {
            "x": round(float(extents[0]), 3),
            "y": round(float(extents[1]), 3),
            "z": round(float(extents[2]), 3),
        },
        "volume_mm3": round(abs(float(mesh.volume)), 3),
        "surface_area_mm2": round(float(mesh.area), 3),
        "vertices_original": len(mesh.vertices),
        "faces": len(mesh.faces),
    }
    topology = analyze_topology(mesh)
    quality_assessment = assess_mesh_quality(topology)

    with TemporaryDirectory(prefix="pragma_intel_print_") as gcode_dir:
        gcode_path = Path(gcode_dir) / "output.gcode"
        try:
            slicer_result = slice_stl(stl_path, gcode_path)
            cost_estimate = estimate_cost(slicer_result["manufacturing_data"])
        except Exception as exc:
            return {
                "status": "unavailable",
                "reason": f"PrusaSlicer execution failed or is unavailable: {exc}",
                "geometry": geometry,
                "topology": topology,
                "quality_assessment": quality_assessment,
            }

    return {
        "status": "success",
        "engine": slicer_result["engine"],
        "geometry": geometry,
        "topology": topology,
        "quality_assessment": quality_assessment,
        "manufacturing_data": slicer_result["manufacturing_data"],
        "cost_estimate": cost_estimate,
    }


def analyze_cad_intelligence(
    file_path: str | Path,
    material: str = "aluminum_6061",
    quantity: int = 1,
    application_intent: str = "end_use",
    config: dict[str, Any] | None = None,
    shop_profile: str | None = None,
) -> dict[str, Any]:
    """
    Run Phase 1 and/or Phase 2 engines on a CAD file (.step, .stp, .stl) and
    return a standardized Manufacturing Intelligence comparison.
    """

    qty = validate_quantity(quantity)
    material_key, _ = validate_material(material)
    intent = validate_application_intent(application_intent)

    profile = get_shop_profile(shop_profile) if shop_profile is not None else None
    merged_config: dict[str, Any] | None = config
    if profile is not None:
        merged_config = {**profile["intelligence_overrides"], **(config or {})}
    cfg = validate_intelligence_config(merged_config)

    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"CAD file not found: {path}")

    suffix = path.suffix.lower()
    if suffix not in {".step", ".stp", ".stl"}:
        raise ValueError("Only STEP (.step, .stp) and STL (.stl) files are supported.")

    if suffix in {".step", ".stp"}:
        cnc_result = run_cnc_pipeline(
            path,
            material=material_key,
            quantity=qty,
            time_settings=profile["time_settings"] if profile else None,
            cost_settings=profile["cost_settings"] if profile else None,
        )
        shape = load_step_shape(path)
        with TemporaryDirectory(prefix="pragma_intel_stl_") as temp_dir:
            stl_path = Path(temp_dir) / "tessellated.stl"
            cq.exporters.export(shape, str(stl_path))
            printing_result = _analyze_stl_for_intelligence(stl_path)
    else:
        printing_result = _analyze_stl_for_intelligence(path)
        cnc_result = {
            "status": "unavailable",
            "reason": (
                "CNC feature recognition and machining analysis require STEP "
                "(.step, .stp) B-Rep geometry; STL triangle meshes are unsupported."
            ),
        }

    result = compare_manufacturing_processes(
        printing_result=printing_result,
        cnc_result=cnc_result,
        quantity=qty,
        material=material_key,
        application_intent=intent,
        config=cfg,
    )
    result["input"] = {
        "filename": path.name,
        "format": "STEP" if suffix in {".step", ".stp"} else "STL",
        "material": material_key,
        "quantity": qty,
        "application_intent": intent,
    }
    if profile is not None:
        result["shop_profile"] = {
            "key": profile["key"],
            "label": profile["label"],
        }
    return result
