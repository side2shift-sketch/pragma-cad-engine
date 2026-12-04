import math
from pathlib import Path

import cadquery as cq

from app.manufacturing.cnc.operations import (
    interpret_part_features,
    validate_interpretation_config,
)


MATERIAL_MACHINABILITY_PRESETS = {
    "aluminum_6061": {
        "label": "Aluminum 6061-T6",
        "machinability_factor": 1.0,
    },
    "brass_360": {
        "label": "Free-Machining Brass C360",
        "machinability_factor": 1.15,
    },
    "mild_steel": {
        "label": "Mild / Carbon Steel (1018/A36)",
        "machinability_factor": 0.45,
    },
    "stainless_steel_304": {
        "label": "Stainless Steel 304",
        "machinability_factor": 0.30,
    },
    "acetal_pom": {
        "label": "Acetal / Delrin (POM)",
        "machinability_factor": 1.40,
    },
}


DEFAULT_MACHINING_TIME_SETTINGS = {
    "stock_allowance_per_side_mm": 2.0,
    "base_job_setup_min": 10.0,
    "setup_time_per_orientation_min": 15.0,
    "tool_change_time_sec": 15.0,
    "rapid_approach_overhead_factor": 0.15,
    "base_milling_mrr_cm3_per_min": 18.0,
    "base_turning_mrr_cm3_per_min": 25.0,
    "base_drill_feed_mm_per_min": 180.0,
    "base_boring_feed_mm_per_min": 80.0,
    "base_profile_feed_mm_per_min": 350.0,
    "facing_stepover_mm": 20.0,
    "facing_feed_mm_per_min": 600.0,
    "facing_passes": 1,
    "additional_process_time_per_part_sec": 0.0,
    "uncertainty_low_factor": 0.80,
    "uncertainty_high_factor": 1.35,
}


def validate_material(material):
    """Validate and resolve a CNC material machinability preset."""

    if not isinstance(material, str) or not material.strip():
        raise ValueError("Material must be a non-empty string.")

    key = material.strip().lower()
    if key not in MATERIAL_MACHINABILITY_PRESETS:
        supported = ", ".join(sorted(MATERIAL_MACHINABILITY_PRESETS))
        raise ValueError(
            f"Unsupported material '{material}'. Supported materials: {supported}"
        )

    return key, MATERIAL_MACHINABILITY_PRESETS[key]


def validate_machining_time_settings(settings=None):
    """Validate heuristic CNC machining time configuration parameters."""

    validated = DEFAULT_MACHINING_TIME_SETTINGS.copy()

    if settings is None:
        return validated

    if not isinstance(settings, dict):
        raise ValueError("Settings must be a dictionary.")

    unknown_keys = set(settings) - set(DEFAULT_MACHINING_TIME_SETTINGS)
    if unknown_keys:
        unknown = ", ".join(sorted(unknown_keys))
        raise ValueError(f"Unknown configuration setting(s): {unknown}")

    validated.update(settings)

    for key, value in validated.items():
        if isinstance(value, bool):
            raise ValueError(
                f"Setting '{key}' must be numeric, not boolean."
            )
        if not isinstance(value, (int, float)):
            raise ValueError(f"Setting '{key}' must be numeric.")
        if not math.isfinite(value):
            raise ValueError(f"Setting '{key}' must be a finite number.")
        if value < 0:
            raise ValueError(f"Setting '{key}' cannot be negative.")
        validated[key] = float(value)

    positive_required = (
        "base_milling_mrr_cm3_per_min",
        "base_turning_mrr_cm3_per_min",
        "base_drill_feed_mm_per_min",
        "base_boring_feed_mm_per_min",
        "base_profile_feed_mm_per_min",
        "facing_stepover_mm",
        "facing_feed_mm_per_min",
    )
    for key in positive_required:
        if validated[key] <= 0:
            raise ValueError(f"Setting '{key}' must be positive.")

    if not (0 < validated["uncertainty_low_factor"] <= 1.0):
        raise ValueError(
            "Setting 'uncertainty_low_factor' must be in (0, 1]."
        )

    if validated["uncertainty_high_factor"] < 1.0:
        raise ValueError(
            "Setting 'uncertainty_high_factor' must be >= 1.0."
        )

    validated["facing_passes"] = int(round(validated["facing_passes"]))
    return validated


def _estimate_feature_machining_time(
    feature,
    feature_lookup,
    machinability_factor,
    cfg,
):
    """Estimate cutting and secondary-operation time (minutes) for one feature."""

    geom = feature["geometry_for_next_stage"]
    interp = feature["manufacturing_interpretation"]
    ops = feature["operations"]

    diameter = float(geom["diameter_mm"])
    radius = float(geom["radius_mm"])
    axial_length = geom.get("axial_length_mm")
    ld_ratio = geom.get("length_to_diameter_ratio")
    primary_op = ops["primary_operation"]
    secondary_ops = ops.get("secondary_operations") or []

    notes = []
    requires_manual_review = False

    if axial_length is None or axial_length <= 0:
        effective_length = max(diameter * 1.5, 5.0)
        notes.append(
            "Axial length missing; using fallback 1.5x diameter estimate."
        )
    else:
        effective_length = float(axial_length)

    if ld_ratio is None and diameter > 0:
        ld_ratio = effective_length / diameter

    drill_feed = cfg["base_drill_feed_mm_per_min"] * machinability_factor
    boring_feed = cfg["base_boring_feed_mm_per_min"] * machinability_factor
    profile_feed = cfg["base_profile_feed_mm_per_min"] * machinability_factor
    milling_mrr = cfg["base_milling_mrr_cm3_per_min"] * machinability_factor
    turning_mrr = cfg["base_turning_mrr_cm3_per_min"] * machinability_factor

    primary_time_min = 0.0
    secondary_time_min = 0.0
    estimated_removed_cm3 = 0.0

    if primary_op in {"drilling", "micro_drilling"}:
        feed = drill_feed * (0.4 if primary_op == "micro_drilling" else 1.0)
        peck_multiplier = 1.0
        if ld_ratio is not None and ld_ratio > 3.0:
            peck_multiplier = min(2.5, 1.0 + 0.15 * (ld_ratio - 3.0))
            notes.append(
                f"Applied {peck_multiplier:.2f}x peck-drilling factor for L/D={ld_ratio:.2f}."
            )
        drill_travel = effective_length + 0.3 * diameter
        primary_time_min = (drill_travel / feed) * peck_multiplier
        estimated_removed_cm3 = (
            math.pi * radius * radius * effective_length
        ) / 1000.0

    elif primary_op == "counterboring":
        paired_id = interp.get("paired_with_feature")
        pilot_radius = 0.0
        if paired_id and paired_id in feature_lookup:
            pilot_radius = float(
                feature_lookup[paired_id]["geometry_for_next_stage"][
                    "radius_mm"
                ]
            )
        annular_area = max(0.0, math.pi * (radius * radius - pilot_radius * pilot_radius))
        estimated_removed_cm3 = (annular_area * effective_length) / 1000.0
        primary_time_min = (
            estimated_removed_cm3 / max(0.1, milling_mrr * 0.6)
        ) + 0.15

    elif primary_op in {"boring", "helical_milling"}:
        estimated_removed_cm3 = (
            math.pi * radius * radius * effective_length
        ) / 1000.0
        if interp.get("drilling_assessment") == "pilot_or_pre_drill":
            pilot_travel = effective_length + 0.3 * diameter
            pilot_time = pilot_travel / (drill_feed * 0.8)
            finish_passes = 2
            finish_time = (effective_length / boring_feed) * finish_passes
            primary_time_min = pilot_time + finish_time
            notes.append("Includes pilot-drill + multi-pass boring/helical time.")
        else:
            primary_time_min = (effective_length / boring_feed) * 2.0

    elif primary_op in {"profile_milling", "contour_milling"}:
        span_deg = geom.get("angular_span_deg")
        fraction = (
            min(1.0, max(0.05, float(span_deg) / 360.0))
            if span_deg is not None
            else 0.25
        )
        tool_offset = 4.0 if interp.get("feature_family") == "boss" else 0.0
        path_per_pass = fraction * 2.0 * math.pi * (radius + tool_offset)
        axial_passes = max(1, math.ceil(effective_length / 4.0)) + 1
        primary_time_min = (path_per_pass * axial_passes) / profile_feed

    elif primary_op == "turning":
        # Roughing radial stock allowance + 2 longitudinal finish passes
        radial_stock_mm = 2.0
        removed_mm3 = (
            math.pi
            * ((radius + radial_stock_mm) ** 2 - radius * radius)
            * effective_length
        )
        estimated_removed_cm3 = removed_mm3 / 1000.0
        rough_time = estimated_removed_cm3 / turning_mrr
        finish_feed = 120.0 * machinability_factor
        finish_time = (effective_length / finish_feed) * 2.0
        primary_time_min = rough_time + finish_time

    else:
        requires_manual_review = True
        notes.append(
            f"Operation '{primary_op}' requires manual CAM review; cutting time set to 0."
        )

    # Secondary operations
    if "flat_bottom_end_milling" in secondary_ops:
        floor_area_mm2 = math.pi * radius * radius
        secondary_time_min += (floor_area_mm2 / 1000.0) / max(
            0.1, milling_mrr * 0.4
        ) + 0.15

    if "chamfering_or_countersinking" in secondary_ops:
        secondary_time_min += 0.10 + 0.01 * diameter

    if "cross_hole_deburring" in secondary_ops:
        secondary_time_min += 0.25

    total_feature_min = primary_time_min + secondary_time_min

    return {
        "feature_id": feature["feature_id"],
        "feature_type": interp["feature_type"],
        "primary_operation": primary_op,
        "secondary_operations": secondary_ops,
        "primary_time_sec": round(primary_time_min * 60.0, 2),
        "secondary_time_sec": round(secondary_time_min * 60.0, 2),
        "total_time_sec": round(total_feature_min * 60.0, 2),
        "estimated_removed_volume_cm3": round(estimated_removed_cm3, 3),
        "requires_manual_review": requires_manual_review,
        "confidence_level": feature["confidence"]["level"],
        "notes": notes,
    }


def _estimate_distinct_tool_count(interpreted_features, has_bulk_milling):
    """Estimate distinct tool changes required across interpreted operations."""

    tools = set()
    if has_bulk_milling:
        tools.add(("facing_or_roughing_mill", None))

    for feat in interpreted_features:
        op = feat["operations"]["primary_operation"]
        sec_ops = feat["operations"].get("secondary_operations") or []
        d = round(float(feat["geometry_for_next_stage"]["diameter_mm"]), 1)

        if op in {"drilling", "micro_drilling"}:
            tools.add((op, d))
        elif op in {"counterboring", "boring", "helical_milling"}:
            tools.add((op, round(d, 0)))
        elif op in {"profile_milling", "contour_milling"}:
            tools.add(("end_mill_profile", None))
        elif op == "turning":
            tools.add(("turning_insert", None))

        if "flat_bottom_end_milling" in sec_ops:
            tools.add(("end_mill_flat_bottom", None))
        if "chamfering_or_countersinking" in sec_ops:
            tools.add(("chamfer_mill", None))

    return max(1, len(tools))


def _estimate_stock_and_bulk_removal(
    part_summary,
    part_geometry,
    interpreted_features,
    feature_estimates,
    machinability_factor,
    cfg,
):
    """Estimate stock bounding envelope, top facing, and net bulk roughing time."""

    dims = (
        (part_geometry or {}).get("dimensions_mm")
        or part_summary.get("dimensions_mm")
        or {}
    )
    dx = float(dims.get("x", 0.0))
    dy = float(dims.get("y", 0.0))
    dz = float(dims.get("z", 0.0))

    allowance = cfg["stock_allowance_per_side_mm"]
    stock_x = dx + 2.0 * allowance
    stock_y = dy + 2.0 * allowance
    stock_z = dz + 2.0 * allowance

    is_coaxial_turning = bool(
        part_summary.get("is_coaxial_part")
        and interpreted_features
        and any(
            f["manufacturing_interpretation"]["milling_vs_turning"]
            == "turning"
            for f in interpreted_features
        )
        and all(
            f["manufacturing_interpretation"]["milling_vs_turning"]
            in {"turning", "hole_making"}
            for f in interpreted_features
        )
    )

    # Stock facing time (on non-turning parts with positive XY extents)
    facing_time_min = 0.0
    if not is_coaxial_turning and stock_x > 0 and stock_y > 0 and cfg["facing_passes"] > 0:
        passes_across_y = max(1, math.ceil(stock_y / cfg["facing_stepover_mm"]))
        facing_path_mm = passes_across_y * (stock_x + 10.0) * cfg["facing_passes"]
        facing_feed = cfg["facing_feed_mm_per_min"] * machinability_factor
        facing_time_min = facing_path_mm / facing_feed

    part_volume_mm3 = (part_geometry or {}).get("volume_mm3")
    bulk_roughing_time_min = 0.0
    stock_volume_cm3 = round((stock_x * stock_y * stock_z) / 1000.0, 3)
    net_bulk_removed_cm3 = None

    if part_volume_mm3 is not None and part_volume_mm3 > 0:
        part_volume_cm3 = float(part_volume_mm3) / 1000.0
        total_removed_cm3 = max(0.0, stock_volume_cm3 - part_volume_cm3)
        feature_removed_cm3 = sum(
            item["estimated_removed_volume_cm3"] for item in feature_estimates
        )
        net_bulk_removed_cm3 = round(
            max(0.0, total_removed_cm3 - feature_removed_cm3), 3
        )
        mrr = (
            cfg["base_turning_mrr_cm3_per_min"]
            if is_coaxial_turning
            else cfg["base_milling_mrr_cm3_per_min"]
        ) * machinability_factor
        bulk_roughing_time_min = net_bulk_removed_cm3 / mrr

    return {
        "stock_dimensions_mm": {
            "x": round(stock_x, 3),
            "y": round(stock_y, 3),
            "z": round(stock_z, 3),
        },
        "stock_volume_cm3": stock_volume_cm3,
        "part_volume_cm3": (
            round(float(part_volume_mm3) / 1000.0, 3)
            if part_volume_mm3 is not None
            else None
        ),
        "net_bulk_removed_cm3": net_bulk_removed_cm3,
        "facing_time_sec": round(facing_time_min * 60.0, 2),
        "bulk_roughing_time_sec": round(bulk_roughing_time_min * 60.0, 2),
        "has_bulk_milling": not is_coaxial_turning,
    }


def estimate_cnc_machining_time(
    interpretation_result,
    part_geometry=None,
    material="aluminum_6061",
    settings=None,
):
    """
    Estimate preliminary CNC machining time from interpreted cylindrical features
    and optional STEP part geometry.

    Returns an itemized breakdown separating setup time, tool-change overhead,
    bulk stock removal, and per-feature cutting times, along with explicit
    uncertainty bounds. This is a heuristic estimate, not a CAM toolpath simulation.
    """

    if not isinstance(interpretation_result, dict):
        raise ValueError("interpretation_result must be a dictionary.")

    for required_key in ("part_summary", "interpreted_features"):
        if required_key not in interpretation_result:
            raise ValueError(
                f"Missing required interpretation field: {required_key}"
            )

    material_key, material_info = validate_material(material)
    cfg = validate_machining_time_settings(settings)

    part_summary = interpretation_result["part_summary"]
    interpreted_features = interpretation_result["interpreted_features"]
    machinability = material_info["machinability_factor"]

    feature_lookup = {
        feat["feature_id"]: feat
        for feat in interpreted_features
        if feat.get("feature_id")
    }

    feature_estimates = [
        _estimate_feature_machining_time(
            feature=feat,
            feature_lookup=feature_lookup,
            machinability_factor=machinability,
            cfg=cfg,
        )
        for feat in interpreted_features
    ]

    bulk_info = _estimate_stock_and_bulk_removal(
        part_summary=part_summary,
        part_geometry=part_geometry,
        interpreted_features=interpreted_features,
        feature_estimates=feature_estimates,
        machinability_factor=machinability,
        cfg=cfg,
    )

    setup_count = max(1, int(part_summary.get("distinct_axis_count") or 1))
    setup_time_sec = (
        cfg["base_job_setup_min"]
        + setup_count * cfg["setup_time_per_orientation_min"]
    ) * 60.0

    distinct_tools = _estimate_distinct_tool_count(
        interpreted_features=interpreted_features,
        has_bulk_milling=bulk_info["has_bulk_milling"],
    )
    tool_change_time_sec = distinct_tools * cfg["tool_change_time_sec"]

    feature_cutting_sec = sum(item["total_time_sec"] for item in feature_estimates)
    operation_machining_time_sec = {}
    for item in feature_estimates:
        op_name = item["primary_operation"]
        operation_machining_time_sec[op_name] = round(
            operation_machining_time_sec.get(op_name, 0.0) + item["total_time_sec"],
            2,
        )

    total_cutting_sec = (
        feature_cutting_sec
        + bulk_info["facing_time_sec"]
        + bulk_info["bulk_roughing_time_sec"]
    )
    rapid_overhead_sec = (
        total_cutting_sec * cfg["rapid_approach_overhead_factor"]
    )
    additional_process_sec = float(cfg["additional_process_time_per_part_sec"])

    cycle_time_sec = (
        total_cutting_sec
        + rapid_overhead_sec
        + tool_change_time_sec
        + additional_process_sec
    )
    total_with_setup_sec = cycle_time_sec + setup_time_sec

    parameter_provenance = {
        key: ("configured" if (settings and key in settings and settings[key] is not None) else "default")
        for key in cfg
    }
    time_assumptions = [
        f"Material machinability factor {machinability:.2f} applied to cutting feeds and MRR ({material_info['label']}).",
        f"Job setup = {cfg['base_job_setup_min']:.1f} min base + {setup_count} axis orientation(s) × {cfg['setup_time_per_orientation_min']:.1f} min.",
        f"Tool-change allowance = {distinct_tools} distinct tool(s) × {cfg['tool_change_time_sec']:.1f} s.",
        f"Rapid/approach positioning overhead = {cfg['rapid_approach_overhead_factor'] * 100:.0f}% of total cutting time.",
        f"Stock billet allowance = {cfg['stock_allowance_per_side_mm']:.1f} mm per side.",
    ]
    if additional_process_sec > 0:
        time_assumptions.append(
            f"Additional per-part process allowance = {additional_process_sec:.1f} s."
        )

    # Widen upper uncertainty bound when unmodeled or low-confidence factors exist
    uncertainties = list(interpretation_result.get("part_uncertainties") or [])
    high_factor = cfg["uncertainty_high_factor"]
    low_factor = cfg["uncertainty_low_factor"]

    if bulk_info["part_volume_cm3"] is None:
        high_factor += 0.15
        uncertainties.append(
            "Part solid volume not provided; bulk stock roughing time is omitted "
            "from nominal cutting time."
        )

    manual_review_count = sum(
        1 for item in feature_estimates if item["requires_manual_review"]
    )
    if manual_review_count > 0:
        high_factor += 0.20
        uncertainties.append(
            f"{manual_review_count} feature(s) require manual CAM review and are "
            "excluded from nominal feature cutting time."
        )

    low_conf_count = sum(
        1 for item in feature_estimates if item["confidence_level"] == "low"
    )
    if low_conf_count > 0:
        high_factor += 0.10
        uncertainties.append(
            f"{low_conf_count} feature(s) have low interpretation confidence; "
            "upper time estimate bound widened."
        )

    uncertainties.append(
        "Time estimate is heuristic (MRR/feed-based) without CAM toolpath "
        "simulation, machine acceleration limits, or fixture collision checks."
    )

    return {
        "estimation_mode": "preliminary_heuristic",
        "material": {
            "key": material_key,
            "label": material_info["label"],
            "machinability_factor": machinability,
        },
        "setup_summary": {
            "setup_count": setup_count,
            "distinct_tool_count": distinct_tools,
            "setup_time_sec": round(setup_time_sec, 2),
            "setup_time_min": round(setup_time_sec / 60.0, 2),
            "tool_change_time_sec": round(tool_change_time_sec, 2),
        },
        "stock_and_bulk_summary": bulk_info,
        "feature_estimates": feature_estimates,
        "time_breakdown": {
            "feature_cutting_time_sec": round(feature_cutting_sec, 2),
            "facing_time_sec": bulk_info["facing_time_sec"],
            "bulk_roughing_time_sec": bulk_info["bulk_roughing_time_sec"],
            "total_cutting_time_sec": round(total_cutting_sec, 2),
            "rapid_and_positioning_time_sec": round(rapid_overhead_sec, 2),
            "tool_change_time_sec": round(tool_change_time_sec, 2),
            "additional_process_time_sec": round(additional_process_sec, 2),
            "operation_machining_time_sec": operation_machining_time_sec,
            "cycle_time_per_part_sec": round(cycle_time_sec, 2),
            "cycle_time_per_part_min": round(cycle_time_sec / 60.0, 2),
            "setup_time_sec": round(setup_time_sec, 2),
            "total_time_with_setup_sec": round(total_with_setup_sec, 2),
            "total_time_with_setup_min": round(total_with_setup_sec / 60.0, 2),
        },
        "time_model": {
            "estimation_basis": "preliminary_heuristic_mrr_and_feed",
            "units": "seconds",
            "parameter_provenance": parameter_provenance,
            "assumptions": time_assumptions,
        },
        "uncertainty_range": {
            "low_factor": round(low_factor, 2),
            "high_factor": round(high_factor, 2),
            "cycle_time_per_part_sec_range": [
                round(cycle_time_sec * low_factor, 2),
                round(cycle_time_sec * high_factor, 2),
            ],
            "total_time_with_setup_sec_range": [
                round(total_with_setup_sec * low_factor, 2),
                round(total_with_setup_sec * high_factor, 2),
            ],
        },
        "uncertainties": uncertainties,
        "settings_used": cfg,
    }


def estimate_cnc_time_from_shape(
    shape,
    material="aluminum_6061",
    settings=None,
    interpretation_config=None,
):
    """Interpret a CadQuery shape and estimate its preliminary CNC machining time."""

    if shape is None or not hasattr(shape, "Faces"):
        raise ValueError("A valid CadQuery shape is required.")

    validate_interpretation_config(interpretation_config)
    interpretation = interpret_part_features(
        shape,
        config=interpretation_config,
    )

    bbox = shape.BoundingBox()
    part_geometry = {
        "dimensions_mm": {
            "x": round(bbox.xlen, 3),
            "y": round(bbox.ylen, 3),
            "z": round(bbox.zlen, 3),
        },
        "volume_mm3": round(shape.Volume(), 3),
        "surface_area_mm2": round(shape.Area(), 3),
    }

    return estimate_cnc_machining_time(
        interpretation_result=interpretation,
        part_geometry=part_geometry,
        material=material,
        settings=settings,
    )


def estimate_cnc_time_from_step(
    file_path,
    material="aluminum_6061",
    settings=None,
    interpretation_config=None,
):
    """Load a STEP/STP file and estimate its preliminary CNC machining time."""

    path = Path(file_path)

    if path.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("Only STEP (.step, .stp) files are supported")

    if not path.exists():
        raise FileNotFoundError(f"STEP file not found: {path}")

    imported = cq.importers.importStep(str(path))
    shape = imported.val()

    if shape is None:
        raise ValueError("STEP file contains no usable geometry")

    result = estimate_cnc_time_from_shape(
        shape,
        material=material,
        settings=settings,
        interpretation_config=interpretation_config,
    )
    result["file_name"] = path.name
    return result
