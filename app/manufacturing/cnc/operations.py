import math
import time
from pathlib import Path

import cadquery as cq

from app.manufacturing.cnc.features import (
    ShapeFeatureIndex,
    analyze_cylindrical_candidate,
    get_cylinder_axis,
    get_coordinate,
    get_shared_edges,
    is_circular_bottom_face,
)

MAX_CNC_FACES = 25000
MAX_CNC_CYLINDRICAL_FACES = 5000
MAX_FEATURE_RECOGNITION_SEC = 60.0


DEFAULT_INTERPRETATION_CONFIG = {
    "min_drill_diameter_mm": 1.0,
    "max_standard_drill_diameter_mm": 25.0,
    "deep_hole_ld_ratio": 3.0,
    "extreme_ld_ratio": 8.0,
    "circularity_tolerance": 0.05,
    "axis_alignment_tolerance": 0.02,
    "boss_base_area_ratio_threshold": 1.5,
}


def validate_interpretation_config(config=None):
    """
    Validate CNC feature interpretation configuration thresholds.

    Rules match Pragma's strict numeric configuration validation:
    reject unknown keys, booleans, non-numeric, non-finite, and invalid bounds.
    """

    validated = DEFAULT_INTERPRETATION_CONFIG.copy()

    if config is None:
        return validated

    if not isinstance(config, dict):
        raise ValueError("Configuration must be a dictionary.")

    unknown_keys = set(config) - set(DEFAULT_INTERPRETATION_CONFIG)
    if unknown_keys:
        unknown = ", ".join(sorted(unknown_keys))
        raise ValueError(f"Unknown configuration setting(s): {unknown}")

    validated.update(config)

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

    if validated["min_drill_diameter_mm"] <= 0:
        raise ValueError("Setting 'min_drill_diameter_mm' must be positive.")

    if (
        validated["max_standard_drill_diameter_mm"]
        <= validated["min_drill_diameter_mm"]
    ):
        raise ValueError(
            "Setting 'max_standard_drill_diameter_mm' must exceed "
            "'min_drill_diameter_mm'."
        )

    if validated["deep_hole_ld_ratio"] <= 0:
        raise ValueError("Setting 'deep_hole_ld_ratio' must be positive.")

    if validated["extreme_ld_ratio"] < validated["deep_hole_ld_ratio"]:
        raise ValueError(
            "Setting 'extreme_ld_ratio' must be >= 'deep_hole_ld_ratio'."
        )

    if not (0 < validated["circularity_tolerance"] < 1):
        raise ValueError(
            "Setting 'circularity_tolerance' must be between 0 and 1."
        )

    if not (0 <= validated["axis_alignment_tolerance"] < 1):
        raise ValueError(
            "Setting 'axis_alignment_tolerance' must be in [0, 1)."
        )

    if validated["boss_base_area_ratio_threshold"] < 1.0:
        raise ValueError(
            "Setting 'boss_base_area_ratio_threshold' must be >= 1.0."
        )

    return validated


def _normalize_vector(vec):
    """Normalize a 3D {x, y, z} dict to unit length, or return None."""

    if not vec:
        return None

    x = float(vec["x"])
    y = float(vec["y"])
    z = float(vec["z"])
    norm = math.sqrt(x * x + y * y + z * z)

    if norm <= 1e-9:
        return None

    return {
        "x": round(x / norm, 6),
        "y": round(y / norm, 6),
        "z": round(z / norm, 6),
    }


def _extract_axis_info(candidate):
    """Extract normalized axis direction and origin from candidate metadata."""

    axis_info = candidate.get("axis") or {}
    direction = _normalize_vector(axis_info.get("direction"))
    origin = axis_info.get("origin")

    boundaries = candidate.get("boundaries") or []

    if direction is None and len(boundaries) >= 2:
        c0 = boundaries[0]["center"]
        c1 = boundaries[-1]["center"]
        direction = _normalize_vector(
            {
                "x": c1["x"] - c0["x"],
                "y": c1["y"] - c0["y"],
                "z": c1["z"] - c0["z"],
            }
        )

    if origin is None and boundaries:
        origin = boundaries[0]["center"]

    return origin, direction


def _classify_axis_label(direction, tolerance):
    """Map a unit axis vector to a canonical axis label ('X', 'Y', 'Z', 'angled')."""

    if direction is None:
        return "unknown"

    axes = {
        "X": (1.0, 0.0, 0.0),
        "Y": (0.0, 1.0, 0.0),
        "Z": (0.0, 0.0, 1.0),
    }

    for label, unit in axes.items():
        dot_abs = abs(
            direction["x"] * unit[0]
            + direction["y"] * unit[1]
            + direction["z"] * unit[2]
        )
        if abs(1.0 - dot_abs) <= tolerance:
            return label

    return "angled"


def _extract_feature_length(candidate):
    """
    Determine local cylindrical feature length without relying on global part bounds.

    Prefers circular boundary projection span, falling back to face vertex span.
    """

    boundaries = candidate.get("boundaries") or []
    if len(boundaries) >= 2:
        span = abs(boundaries[-1]["projection"] - boundaries[0]["projection"])
        if span > 1e-6:
            return float(span)

    axial_evidence = candidate.get("axial_evidence") or {}
    cylinder_length = axial_evidence.get("cylinder_length")
    if cylinder_length is not None and cylinder_length > 1e-6:
        return float(cylinder_length)

    return None


def _extract_center_position(candidate):
    """Compute the midpoint of the cylindrical feature from its circular boundaries."""

    boundaries = candidate.get("boundaries") or []
    if boundaries:
        count = len(boundaries)
        return {
            "x": round(sum(b["center"]["x"] for b in boundaries) / count, 3),
            "y": round(sum(b["center"]["y"] for b in boundaries) / count, 3),
            "z": round(sum(b["center"]["z"] for b in boundaries) / count, 3),
        }

    axis_info = candidate.get("axis") or {}
    origin = axis_info.get("origin")
    if origin:
        return {
            "x": round(float(origin["x"]), 3),
            "y": round(float(origin["y"]), 3),
            "z": round(float(origin["z"]), 3),
        }

    return None


def _analyze_circularity(candidate, config):
    """Assess whether circular boundary edges represent full 360-degree loops."""

    boundaries = candidate.get("boundaries") or []
    radius = float(candidate.get("radius", 0.0))

    uv_bounds = candidate.get("uv_bounds")
    uv_angular_span = None
    if uv_bounds and "u_min" in uv_bounds and "u_max" in uv_bounds:
        u_span = abs(float(uv_bounds["u_max"]) - float(uv_bounds["u_min"]))
        uv_angular_span = round(min(360.0, max(0.0, math.degrees(u_span))), 1)

    if not boundaries or radius <= 0.0:
        return {
            "boundary_count": len(boundaries),
            "is_full_cylinder": False,
            "angular_span_deg": uv_angular_span,
            "circumference_ratios": [],
        }

    ratios = []
    for boundary in boundaries:
        expected_circumference = 2.0 * math.pi * float(
            boundary.get("radius") or radius
        )
        if expected_circumference <= 1e-9:
            continue
        ratios.append(float(boundary["length"]) / expected_circumference)

    if not ratios:
        return {
            "boundary_count": len(boundaries),
            "is_full_cylinder": False,
            "angular_span_deg": None,
            "circumference_ratios": [],
        }

    tol = config["circularity_tolerance"]
    is_full = len(boundaries) >= 2 and all(
        abs(ratio - 1.0) <= tol for ratio in ratios
    )
    min_ratio = min(ratios)
    angular_span_deg = round(min(360.0, max(0.0, min_ratio * 360.0)), 1)

    return {
        "boundary_count": len(boundaries),
        "is_full_cylinder": is_full,
        "angular_span_deg": angular_span_deg,
        "circumference_ratios": [round(r, 4) for r in ratios],
    }


def _evaluate_boss_neighbors(candidate, config):
    """
    Inspect planar neighbors of a boss candidate to distinguish a boss on a
    prismatic/polygonal mounting face (milling) from an axisymmetric stepped
    shaft or flange (turning).
    """

    adjacency = candidate.get("adjacency") or {}
    planar_faces = adjacency.get("planar_faces") or []
    radius = float(candidate.get("radius", 0.0))
    expected_cap_area = math.pi * radius * radius

    circular_cap_faces = 0
    larger_base_faces = 0
    polygonal_base_faces = 0

    for face in planar_faces:
        if is_circular_bottom_face(face, radius):
            circular_cap_faces += 1
        elif (
            expected_cap_area > 0
            and face.get("area", 0.0)
            > expected_cap_area * config["boss_base_area_ratio_threshold"]
        ):
            larger_base_faces += 1
            if face.get("edge_count", 0) > 2:
                polygonal_base_faces += 1

    return {
        "planar_neighbor_count": len(planar_faces),
        "circular_cap_face_count": circular_cap_faces,
        "larger_base_face_count": larger_base_faces,
        "polygonal_base_face_count": polygonal_base_faces,
        "mounted_on_polygonal_face": polygonal_base_faces > 0,
        "mounted_on_larger_face": larger_base_faces > 0,
    }


def _analyze_adjacency_evidence(candidate):
    """Extract neighbor surface evidence (cones, cylinders, planar faces)."""

    adjacency = candidate.get("adjacency") or {}
    adjacent_faces = adjacency.get("adjacent_faces") or []
    planar_faces = adjacency.get("planar_faces") or []

    cone_faces = []
    cylindrical_neighbors = []

    for face in adjacent_faces:
        stype = face.get("surface_type")
        if stype == "CONE":
            circle_count = face.get("circle_count")
            if circle_count is None:
                # Fallback when raw adjacency dict has no circle_count:
                # closed drill-tip cone typically has 2 edges (circle + seam),
                # open chamfer/countersink frustum has >= 3 (2 circles + seam).
                circle_count = 1 if face.get("edge_count", 0) <= 2 else 2
            cone_faces.append({**face, "inferred_circle_count": circle_count})
        elif stype == "CYLINDER":
            cylindrical_neighbors.append(face)

    closed_tip_cones = [
        c for c in cone_faces if c["inferred_circle_count"] == 1
    ]
    chamfer_cones = [
        c for c in cone_faces if c["inferred_circle_count"] >= 2
    ]

    return {
        "planar_faces": planar_faces,
        "planar_count": len(planar_faces),
        "cone_faces": cone_faces,
        "closed_tip_cones": closed_tip_cones,
        "chamfer_cones": chamfer_cones,
        "cylindrical_neighbors": cylindrical_neighbors,
        "has_cylindrical_neighbor": len(cylindrical_neighbors) > 0,
    }


def _compute_confidence(
    base_score,
    circularity,
    feature_length,
    axis_direction,
    ld_ratio,
    config,
    is_intersecting_hole=False,
):
    """Compute a bounded heuristic confidence score and label with factors."""

    score = base_score
    factors = []

    if is_intersecting_hole:
        score -= 0.20
        factors.append(
            "Cylindrical boundary is interrupted by an intersecting cylinder "
            "(likely a cross-hole)."
        )
    elif not circularity["is_full_cylinder"]:
        score -= 0.40
        factors.append(
            "Incomplete or partial circular boundary loops reduce confidence."
        )

    if feature_length is None:
        score -= 0.15
        factors.append("Local axial feature length could not be determined.")

    if axis_direction is None:
        score -= 0.10
        factors.append("Feature axis direction could not be determined.")

    if ld_ratio is not None and ld_ratio > config["extreme_ld_ratio"]:
        score -= 0.10
        factors.append(
            f"High aspect ratio (L/D = {ld_ratio:.2f}) introduces process uncertainty."
        )

    score = round(max(0.10, min(0.95, score)), 2)

    if score >= 0.75:
        level = "high"
    elif score >= 0.50:
        level = "medium"
    else:
        level = "low"

    return {
        "level": level,
        "score": score,
        "factors": factors,
    }


def _interpret_hole(
    classification,
    diameter,
    ld_ratio,
    circularity,
    adjacency_evidence,
    config,
    stepped_bore_role=None,
):
    """Interpret hole candidates including conical-bottom, chamfered, cross-hole, and counterbore cases."""

    is_blind = classification == "blind_hole_candidate"
    has_closed_tip_cone = bool(adjacency_evidence["closed_tip_cones"])
    has_chamfer_cone = bool(adjacency_evidence["chamfer_cones"])
    has_cyl_neighbor = adjacency_evidence["has_cylindrical_neighbor"]

    uncertainties = [
        "Dimensional tolerances and surface finish (Ra) are absent from STEP "
        "geometry; reaming or boring may be required for tight fits.",
        "Workpiece material is unspecified; cutting tool selection and speeds "
        "depend on material machinability.",
    ]

    if stepped_bore_role and stepped_bore_role.get("role") == "counterbore":
        paired_id = stepped_bore_role["paired_feature_id"]
        pilot_d = stepped_bore_role["pilot_diameter_mm"]
        uncertainties.append(
            f"Terminates on a flat annular shoulder around coaxial pilot hole "
            f"{paired_id} ({pilot_d:.2f} mm diameter); drill the pilot hole "
            "before counterboring or helical milling."
        )
        return {
            "feature_family": "hole",
            "feature_type": "counterbore",
            "bottom_type": "annular_shoulder",
            "primary_operation": "counterboring",
            "secondary_operations": ["helical_milling"],
            "candidate_operations": [
                "counterboring",
                "end_milling",
                "helical_milling",
                "boring",
            ],
            "drilling_assessment": "not_typical",
            "boring_assessment": "conditional_on_tolerance",
            "milling_vs_turning": "hole_making",
            "base_confidence": 0.85,
            "is_intersecting_hole": False,
            "paired_with_feature": paired_id,
            "uncertainties": uncertainties,
        }

    if (
        has_cyl_neighbor
        and circularity["boundary_count"] >= 1
        and (not circularity["is_full_cylinder"] or circularity["boundary_count"] != 2)
    ):
        uncertainties.insert(
            0,
            "Internal cylindrical surface intersects another cylinder (likely a "
            "cross-hole); drilling sequence and cross-hole deburring require review.",
        )
        oversized = diameter > config["max_standard_drill_diameter_mm"]
        return {
            "feature_family": "hole",
            "feature_type": "intersecting_hole_segment",
            "bottom_type": "open_through" if not is_blind else "flat_planar",
            "primary_operation": "boring" if oversized else "drilling",
            "secondary_operations": ["cross_hole_deburring"],
            "candidate_operations": (
                ["boring", "helical_milling", "drilling"]
                if oversized
                else ["drilling", "boring", "helical_milling"]
            ),
            "drilling_assessment": (
                "pilot_or_pre_drill" if oversized else "primary"
            ),
            "boring_assessment": (
                "recommended_for_size"
                if oversized
                else "conditional_on_tolerance"
            ),
            "milling_vs_turning": "hole_making",
            "base_confidence": 0.85,
            "is_intersecting_hole": True,
            "uncertainties": uncertainties,
        }

    if not circularity["is_full_cylinder"]:
        hole_type = "blind_hole" if is_blind else "through_hole"
        bottom_type = "flat_planar" if is_blind else "open_through"
        uncertainties.insert(
            0,
            "Cylindrical surface does not span a full 360-degree loop; feature "
            "may be a fillet, curved slot end, or interrupted bore rather than "
            "a standard drilled hole.",
        )
        return {
            "feature_family": "curved_internal_surface",
            "feature_type": f"partial_{hole_type}_candidate",
            "bottom_type": bottom_type,
            "primary_operation": "contour_milling",
            "secondary_operations": [],
            "candidate_operations": ["contour_milling", "pocket_milling"],
            "drilling_assessment": "not_typical",
            "boring_assessment": "uncertain",
            "milling_vs_turning": "milling",
            "base_confidence": 0.85,
            "is_intersecting_hole": False,
            "uncertainties": uncertainties,
        }

    if has_closed_tip_cone:
        hole_type = "conical_bottom_blind_hole"
        bottom_type = "conical"
        is_flat_blind = False
        base_conf = 0.80
        uncertainties.append(
            "Adjacent closed conical face matches a drill-tip bottom; standard "
            "twist drilling produces a conical point (included angle should be "
            "verified against tool geometry)."
        )
    elif is_blind:
        hole_type = "blind_hole"
        bottom_type = "flat_planar"
        is_flat_blind = True
        base_conf = 0.85
        uncertainties.append(
            "CAD geometry shows a flat planar bottom; standard twist drills "
            "leave a conical point unless followed by flat-bottom end milling "
            "or helical/pocket milling."
        )
    elif has_chamfer_cone:
        hole_type = "chamfered_through_hole"
        bottom_type = "open_through"
        is_flat_blind = False
        base_conf = 0.80
        uncertainties.append(
            "Adjacent conical transition indicates a chamfered or countersunk "
            "hole edge; secondary chamfering/countersinking is required."
        )
    else:
        hole_type = "through_hole"
        bottom_type = "open_through"
        is_flat_blind = False
        base_conf = 0.85

    if ld_ratio is not None and ld_ratio > config["deep_hole_ld_ratio"]:
        uncertainties.append(
            f"Length-to-diameter ratio is {ld_ratio:.2f} (> "
            f"{config['deep_hole_ld_ratio']:.1f}); peck drilling or deep-hole "
            "chip evacuation strategy should be evaluated."
        )

    if diameter < config["min_drill_diameter_mm"]:
        uncertainties.append(
            f"Diameter ({diameter:.2f} mm) is below standard twist drill threshold "
            f"({config['min_drill_diameter_mm']:.2f} mm); micro-drilling or EDM "
            "may be required."
        )
        secondary = ["flat_bottom_end_milling"] if is_flat_blind else []
        if has_chamfer_cone:
            secondary.append("chamfering_or_countersinking")
        return {
            "feature_family": "hole",
            "feature_type": hole_type,
            "bottom_type": bottom_type,
            "primary_operation": "micro_drilling",
            "secondary_operations": secondary,
            "candidate_operations": ["micro_drilling", "edm_drilling"],
            "drilling_assessment": "micro_drilling",
            "boring_assessment": "not_typical",
            "milling_vs_turning": "hole_making",
            "base_confidence": min(base_conf, 0.75),
            "is_intersecting_hole": False,
            "uncertainties": uncertainties,
        }

    if diameter <= config["max_standard_drill_diameter_mm"]:
        secondary = ["reaming", "boring"]
        candidates = ["drilling", "reaming", "boring", "helical_milling"]
        if is_flat_blind:
            secondary.insert(0, "flat_bottom_end_milling")
            candidates.insert(1, "end_milling")
        if has_chamfer_cone:
            secondary.insert(0, "chamfering_or_countersinking")

        return {
            "feature_family": "hole",
            "feature_type": hole_type,
            "bottom_type": bottom_type,
            "primary_operation": "drilling",
            "secondary_operations": secondary,
            "candidate_operations": candidates,
            "drilling_assessment": "primary",
            "boring_assessment": "conditional_on_tolerance",
            "milling_vs_turning": "hole_making",
            "base_confidence": base_conf,
            "is_intersecting_hole": False,
            "uncertainties": uncertainties,
        }

    # Large-diameter holes (> max_standard_drill_diameter_mm)
    uncertainties.append(
        f"Diameter ({diameter:.2f} mm) exceeds standard single-pass twist "
        f"drill threshold ({config['max_standard_drill_diameter_mm']:.2f} mm); "
        "pilot drilling plus boring or helical interpolation milling is typical."
    )

    if is_flat_blind:
        primary = "helical_milling"
        candidates = ["helical_milling", "boring", "drilling"]
    else:
        primary = "boring"
        candidates = ["boring", "helical_milling", "drilling"]

    secondary = ["flat_bottom_end_milling"] if is_flat_blind else []
    if has_chamfer_cone:
        secondary.append("chamfering_or_countersinking")

    return {
        "feature_family": "hole",
        "feature_type": hole_type,
        "bottom_type": bottom_type,
        "primary_operation": primary,
        "secondary_operations": secondary,
        "candidate_operations": candidates,
        "drilling_assessment": "pilot_or_pre_drill",
        "boring_assessment": "recommended_for_size",
        "milling_vs_turning": "hole_making",
        "base_confidence": base_conf,
        "is_intersecting_hole": False,
        "uncertainties": uncertainties,
    }


def _interpret_boss(candidate, circularity, part_context, config):
    """Interpret boss candidates, distinguishing milling vs turning candidacy."""

    boss_evidence = _evaluate_boss_neighbors(candidate, config)
    uncertainties = [
        "Dimensional tolerances, surface finish, and fillet/root transitions "
        "are not fully captured by cylindrical surface interpretation alone.",
        "Stock geometry and fixturing are unspecified; final process selection "
        "depends on raw stock form and machine availability.",
    ]

    if not circularity["is_full_cylinder"]:
        uncertainties.insert(
            0,
            "External cylindrical surface spans less than 360 degrees; likely "
            "an external corner radius, fillet, or partial curved wall rather "
            "than a full cylindrical boss.",
        )
        return {
            "feature_family": "curved_external_surface",
            "feature_type": "partial_external_cylinder",
            "bottom_type": "not_applicable",
            "primary_operation": "profile_milling",
            "secondary_operations": [],
            "candidate_operations": ["profile_milling", "contour_milling"],
            "drilling_assessment": "not_applicable",
            "boring_assessment": "not_applicable",
            "milling_vs_turning": "milling",
            "base_confidence": 0.85,
            "uncertainties": uncertainties,
        }

    is_coaxial_part = (
        part_context.get("is_coaxial_part") if part_context else None
    )
    is_multi_axis = (
        part_context.get("multi_setup_required") if part_context else None
    )

    if (
        boss_evidence["mounted_on_polygonal_face"]
        or is_multi_axis
        or is_coaxial_part is False
    ):
        reason = (
            "Boss sits on a non-circular/polygonal planar base face"
            if boss_evidence["mounted_on_polygonal_face"]
            else "Part contains non-coaxial or multi-axis features"
        )
        uncertainties.append(
            f"{reason}, favoring CNC milling unless produced on a mill-turn center."
        )
        return {
            "feature_family": "boss",
            "feature_type": "prismatic_boss",
            "bottom_type": "not_applicable",
            "primary_operation": "profile_milling",
            "secondary_operations": ["facing"],
            "candidate_operations": [
                "profile_milling",
                "pocket_clearing",
                "turning",
            ],
            "drilling_assessment": "not_applicable",
            "boring_assessment": "not_applicable",
            "milling_vs_turning": "milling",
            "base_confidence": 0.85,
            "uncertainties": uncertainties,
        }

    if is_coaxial_part is True and not boss_evidence["mounted_on_polygonal_face"]:
        uncertainties.append(
            "All detected cylindrical features are coaxial with circular/annular "
            "planar boundaries; turning is viable if overall blank/part geometry "
            "is rotationally symmetric."
        )
        return {
            "feature_family": "boss",
            "feature_type": "coaxial_boss_or_shaft_step",
            "bottom_type": "not_applicable",
            "primary_operation": "turning",
            "secondary_operations": ["facing"],
            "candidate_operations": ["turning", "profile_milling"],
            "drilling_assessment": "not_applicable",
            "boring_assessment": "not_applicable",
            "milling_vs_turning": "turning",
            "base_confidence": 0.85,
            "uncertainties": uncertainties,
        }

    if boss_evidence["mounted_on_larger_face"]:
        uncertainties.append(
            "Boss rises from a larger planar face; CNC profile milling is "
            "typical unless part is turned from bar/disc stock."
        )
        return {
            "feature_family": "boss",
            "feature_type": "cylindrical_boss",
            "bottom_type": "not_applicable",
            "primary_operation": "profile_milling",
            "secondary_operations": ["facing"],
            "candidate_operations": ["profile_milling", "turning"],
            "drilling_assessment": "not_applicable",
            "boring_assessment": "not_applicable",
            "milling_vs_turning": "milling",
            "base_confidence": 0.80,
            "uncertainties": uncertainties,
        }

    uncertainties.append(
        "Local planar neighbors are consistent with either a turned shaft step "
        "or a milled boss; global part symmetry is needed to disambiguate "
        "turning vs milling."
    )
    return {
        "feature_family": "boss",
        "feature_type": "cylindrical_boss",
        "bottom_type": "not_applicable",
        "primary_operation": "turning",
        "secondary_operations": ["facing"],
        "candidate_operations": ["turning", "profile_milling"],
        "drilling_assessment": "not_applicable",
        "boring_assessment": "not_applicable",
        "milling_vs_turning": "turning_or_milling",
        "base_confidence": 0.80,
        "uncertainties": uncertainties,
    }


def _interpret_partial_or_ambiguous(
    classification,
    circularity,
    adjacency,
):
    """Interpret less-constrained or unclassified cylindrical candidates."""

    planar_count = adjacency.get("planar_face_count", 0)

    if classification == "external_cylindrical_candidate":
        milling_vs_turning = (
            "turning_or_milling" if circularity["is_full_cylinder"] else "milling"
        )
        primary = (
            "turning" if circularity["is_full_cylinder"] else "profile_milling"
        )
        return {
            "feature_family": (
                "external_cylinder"
                if circularity["is_full_cylinder"]
                else "curved_external_surface"
            ),
            "feature_type": classification,
            "bottom_type": "not_applicable",
            "primary_operation": primary,
            "secondary_operations": [],
            "candidate_operations": (
                ["turning", "profile_milling"]
                if circularity["is_full_cylinder"]
                else ["profile_milling", "contour_milling"]
            ),
            "drilling_assessment": "not_applicable",
            "boring_assessment": "not_applicable",
            "milling_vs_turning": milling_vs_turning,
            "base_confidence": 0.55,
            "uncertainties": [
                f"External cylindrical face has only {planar_count} adjacent "
                "planar face(s); end boundaries may be filleted, chamfered, or "
                "intersecting non-planar geometry."
            ],
        }

    if classification == "internal_cylindrical_candidate":
        return {
            "feature_family": "internal_cylinder",
            "feature_type": classification,
            "bottom_type": "non_planar_or_unknown",
            "primary_operation": "boring",
            "secondary_operations": [],
            "candidate_operations": ["boring", "drilling", "helical_milling"],
            "drilling_assessment": "uncertain",
            "boring_assessment": "uncertain",
            "milling_vs_turning": "hole_making",
            "base_confidence": 0.55,
            "uncertainties": [
                "Internal cylindrical face has no adjacent planar faces; it may "
                "intersect another cylindrical surface (cross-hole), chamfer, "
                "or curved wall."
            ],
        }

    return {
        "feature_family": "unclassified_cylinder",
        "feature_type": classification,
        "bottom_type": "non_planar_or_unknown",
        "primary_operation": "manual_review_required",
        "secondary_operations": [],
        "candidate_operations": ["drilling", "boring", "profile_milling"],
        "drilling_assessment": "uncertain",
        "boring_assessment": "uncertain",
        "milling_vs_turning": "uncertain",
        "base_confidence": 0.30,
        "uncertainties": [
            f"Feature classification '{classification}' with {planar_count} "
            "planar neighbor(s) is geometrically ambiguous (e.g., conical "
            "drill-tip bottom, intersecting bore, or partial surface)."
        ],
    }


def interpret_cylindrical_feature(
    candidate,
    part_context=None,
    config=None,
    feature_id=None,
):
    """
    Interpret one recognized cylindrical feature candidate in manufacturing terms.

    Consumes output from `cnc_feature_recognition.analyze_cylindrical_candidate`
    without relying on global part bounds for classification.
    """

    if not isinstance(candidate, dict):
        raise ValueError("Candidate must be a dictionary.")

    for required_key in ("classification", "radius", "diameter"):
        if required_key not in candidate:
            raise ValueError(f"Missing required candidate field: {required_key}")

    cfg = validate_interpretation_config(config)

    classification = candidate["classification"]
    radius = float(candidate["radius"])
    diameter = float(candidate["diameter"])

    origin, axis_direction = _extract_axis_info(candidate)
    axis_label = _classify_axis_label(
        axis_direction,
        cfg["axis_alignment_tolerance"],
    )
    feature_length = _extract_feature_length(candidate)
    center_position = _extract_center_position(candidate)
    circularity = _analyze_circularity(candidate, cfg)

    if not math.isfinite(radius) or not math.isfinite(diameter) or radius <= 1e-6 or diameter <= 1e-6:
        interp = {
            "feature_family": "degenerate_cylinder",
            "feature_type": "invalid_or_zero_radius_surface",
            "bottom_type": "unknown",
            "primary_operation": "manual_review_required",
            "secondary_operations": [],
            "candidate_operations": [],
            "drilling_assessment": "unsupported",
            "boring_assessment": "unsupported",
            "milling_vs_turning": "uncertain",
            "base_confidence": 0.15,
            "uncertainties": [
                "Cylindrical face has invalid or near-zero radius; marked unsupported for automated operation inference."
            ],
        }
        ld_ratio = None
    else:
        ld_ratio = (
            round(feature_length / diameter, 3)
            if feature_length is not None and diameter > 0
            else None
        )

        adjacency_evidence = _analyze_adjacency_evidence(candidate)
        is_internal = "REVERSED" in candidate.get("orientation", "").upper()
        has_hole_context = (
            classification in {"through_hole_candidate", "blind_hole_candidate"}
            or (
                is_internal
                and (
                    bool(adjacency_evidence["cone_faces"])
                    or adjacency_evidence["has_cylindrical_neighbor"]
                    or bool(candidate.get("stepped_bore_role"))
                )
            )
        )

        if has_hole_context:
            interp = _interpret_hole(
                classification=classification,
                diameter=diameter,
                ld_ratio=ld_ratio,
                circularity=circularity,
                adjacency_evidence=adjacency_evidence,
                config=cfg,
                stepped_bore_role=candidate.get("stepped_bore_role"),
            )
        elif classification == "boss_candidate":
            interp = _interpret_boss(
                candidate=candidate,
                circularity=circularity,
                part_context=part_context,
                config=cfg,
            )
        else:
            interp = _interpret_partial_or_ambiguous(
                classification=classification,
                circularity=circularity,
                adjacency=candidate.get("adjacency") or {},
            )

    confidence = _compute_confidence(
        base_score=interp["base_confidence"],
        circularity=circularity,
        feature_length=feature_length,
        axis_direction=axis_direction,
        ld_ratio=ld_ratio,
        config=cfg,
        is_intersecting_hole=interp.get("is_intersecting_hole", False),
    )

    if interp["primary_operation"] == "manual_review_required":
        classification_status = "unsupported"
    elif confidence["level"] == "low" or (
        interp["drilling_assessment"] == "uncertain"
        and interp["boring_assessment"] == "uncertain"
    ):
        classification_status = "uncertain"
    else:
        classification_status = "inferred"

    missing_inputs = [
        "workpiece_material",
        "dimensional_tolerance",
        "surface_finish_ra",
    ]
    if interp["feature_family"] == "hole":
        missing_inputs.append("thread_specification")

    manufacturing_interp = {
        "feature_family": interp["feature_family"],
        "feature_type": interp["feature_type"],
        "classification_status": classification_status,
        "milling_vs_turning": interp["milling_vs_turning"],
        "drilling_assessment": interp["drilling_assessment"],
        "boring_assessment": interp["boring_assessment"],
    }
    if candidate.get("coaxial_seam_group_id"):
        manufacturing_interp["coaxial_seam_group_id"] = candidate[
            "coaxial_seam_group_id"
        ]
    if interp.get("paired_with_feature"):
        manufacturing_interp["paired_with_feature"] = interp[
            "paired_with_feature"
        ]

    result = {
        "feature_id": feature_id,
        "geometric_classification": classification,
        "manufacturing_interpretation": manufacturing_interp,
        "operations": {
            "primary_operation": interp["primary_operation"],
            "secondary_operations": interp["secondary_operations"],
            "candidate_operations": interp["candidate_operations"],
        },
        "geometry_for_next_stage": {
            "radius_mm": round(radius, 3),
            "diameter_mm": round(diameter, 3),
            "axial_length_mm": (
                round(feature_length, 3)
                if feature_length is not None
                else None
            ),
            "length_to_diameter_ratio": ld_ratio,
            "axis_label": axis_label,
            "axis_direction": axis_direction,
            "center_position_mm": center_position,
            "bottom_type": interp["bottom_type"],
            "is_full_cylinder": circularity["is_full_cylinder"],
            "angular_span_deg": circularity["angular_span_deg"],
            "boundary_count": circularity["boundary_count"],
            "missing_manufacturing_inputs": missing_inputs,
        },
        "confidence": confidence,
        "uncertainties": interp["uncertainties"],
    }

    if origin is not None:
        result["geometry_for_next_stage"]["axis_origin_mm"] = {
            "x": round(float(origin["x"]), 3),
            "y": round(float(origin["y"]), 3),
            "z": round(float(origin["z"]), 3),
        }

    return result


def _are_axes_collinear(origin_a, dir_a, origin_b, dir_b, tol=0.02):
    """Check whether two 3D axes lie on the same geometric line."""

    if origin_a is None or origin_b is None or dir_a is None or dir_b is None:
        return False

    dot_dir = abs(
        dir_a["x"] * dir_b["x"]
        + dir_a["y"] * dir_b["y"]
        + dir_a["z"] * dir_b["z"]
    )
    if abs(1.0 - dot_dir) > tol:
        return False

    vx = origin_b["x"] - origin_a["x"]
    vy = origin_b["y"] - origin_a["y"]
    vz = origin_b["z"] - origin_a["z"]

    # Cross product magnitude = perpendicular distance between parallel lines
    cx = vy * dir_a["z"] - vz * dir_a["y"]
    cy = vz * dir_a["x"] - vx * dir_a["z"]
    cz = vx * dir_a["y"] - vy * dir_a["x"]
    perp_dist = math.sqrt(cx * cx + cy * cy + cz * cz)

    return perp_dist <= 0.1


def _build_part_context(shape, enriched_candidates, cfg, shape_index=None):
    """Summarize part-level cylindrical axis and topology context."""

    if shape_index is not None:
        planar_count = shape_index.surface_counts["PLANE"]
        cylindrical_count = shape_index.surface_counts["CYLINDER"]
        other_count = shape_index.surface_counts["OTHER"]
    else:
        faces = shape.Faces()
        surface_types = [face.geomType() for face in faces]
        planar_count = surface_types.count("PLANE")
        cylindrical_count = surface_types.count("CYLINDER")
        other_count = len(faces) - planar_count - cylindrical_count

    axis_entries = []
    axis_labels = []

    for candidate in enriched_candidates:
        origin, direction = _extract_axis_info(candidate)
        label = _classify_axis_label(
            direction,
            cfg["axis_alignment_tolerance"],
        )
        if label != "unknown" and label not in axis_labels:
            axis_labels.append(label)
        if direction is not None:
            axis_entries.append((origin, direction))

    is_coaxial = False
    if axis_entries and len(axis_entries) == len(enriched_candidates):
        ref_origin, ref_dir = axis_entries[0]
        is_coaxial = all(
            _are_axes_collinear(
                ref_origin,
                ref_dir,
                origin,
                direction,
                tol=cfg["axis_alignment_tolerance"],
            )
            for origin, direction in axis_entries[1:]
        )

    distinct_axis_directions = []
    for _, direction in axis_entries:
        if not any(
            abs(
                1.0
                - abs(
                    direction["x"] * existing["x"]
                    + direction["y"] * existing["y"]
                    + direction["z"] * existing["z"]
                )
            )
            <= cfg["axis_alignment_tolerance"]
            for existing in distinct_axis_directions
        ):
            distinct_axis_directions.append(direction)

    bbox = shape.BoundingBox()

    return {
        "dimensions_mm": {
            "x": round(bbox.xlen, 3),
            "y": round(bbox.ylen, 3),
            "z": round(bbox.zlen, 3),
        },
        "planar_face_count": planar_count,
        "cylindrical_face_count": cylindrical_count,
        "other_face_count": other_count,
        "distinct_axis_labels": axis_labels,
        "distinct_axis_count": len(distinct_axis_directions),
        "multi_setup_required": len(distinct_axis_directions) > 1,
        "is_coaxial_part": is_coaxial,
    }


def _enrich_cone_neighbors(shape, cyl_face, candidate):
    """Attach exact circle edge counts to adjacent CONE face records."""

    adjacent_faces = candidate.get("adjacency", {}).get("adjacent_faces") or []
    cone_records = [
        face for face in adjacent_faces if face.get("surface_type") == "CONE"
    ]
    if not cone_records:
        return

    cone_shapes = [
        face
        for face in shape.Faces()
        if face.geomType() == "CONE" and get_shared_edges(cyl_face, face)
    ]
    if len(cone_shapes) == len(cone_records):
        for record, cone_face in zip(cone_records, cone_shapes):
            record["circle_count"] = sum(
                1 for edge in cone_face.Edges() if edge.geomType() == "CIRCLE"
            )


def _project_point_dict(point, origin, direction):
    """Project a {x, y, z} point onto an axis defined by origin and direction."""

    return (
        (point["x"] - origin["x"]) * direction["x"]
        + (point["y"] - origin["y"]) * direction["y"]
        + (point["z"] - origin["z"]) * direction["z"]
    )


def _has_matching_annular_shoulder(cand_a, cand_b, expected_area):
    """Check whether both candidates neighbor a matching annular shoulder plane."""

    tol = max(0.05, expected_area * 0.05)

    def _matches(cand):
        for pface in cand.get("adjacency", {}).get("planar_faces") or []:
            if (
                pface.get("edge_count", 0) == 2
                and abs(pface.get("area", 0.0) - expected_area) <= tol
            ):
                return True
        return False

    return _matches(cand_a) and _matches(cand_b)


def _annotate_stepped_bores(enriched_candidates, cfg):
    """
    Detect coaxial internal cylinder pairs meeting at an annular shoulder
    (counterbores / stepped bores) and annotate the larger-diameter step.
    """

    eligible = []
    for idx, cand in enumerate(enriched_candidates):
        if "REVERSED" not in cand.get("orientation", "").upper():
            continue
        if not _analyze_circularity(cand, cfg)["is_full_cylinder"]:
            continue
        origin, direction = _extract_axis_info(cand)
        if origin is None or direction is None:
            continue
        boundaries = cand.get("boundaries") or []
        proj = [_project_point_dict(b["center"], origin, direction) for b in boundaries]
        if not proj:
            continue
        eligible.append(
            {
                "idx": idx,
                "cand": cand,
                "radius": float(cand["radius"]),
                "origin": origin,
                "direction": direction,
                "min_proj": min(proj),
                "max_proj": max(proj),
            }
        )

    for entry_a in eligible:
        cand_a = entry_a["cand"]
        origin_a, dir_a = entry_a["origin"], entry_a["direction"]
        r_a = entry_a["radius"]
        min_a, max_a = entry_a["min_proj"], entry_a["max_proj"]

        for entry_b in eligible:
            if entry_a["idx"] == entry_b["idx"]:
                continue
            r_b = entry_b["radius"]
            if r_a <= r_b + 0.05:
                continue

            if not _are_axes_collinear(
                origin_a,
                dir_a,
                entry_b["origin"],
                entry_b["direction"],
                tol=cfg["axis_alignment_tolerance"],
            ):
                continue

            boundaries_b = entry_b["cand"].get("boundaries") or []
            proj_b = [
                _project_point_dict(b["center"], origin_a, dir_a)
                for b in boundaries_b
            ]
            min_b, max_b = min(proj_b), max(proj_b)

            touches_shoulder = (
                abs(max_a - min_b) <= 0.05 or abs(max_b - min_a) <= 0.05
            )
            if not touches_shoulder:
                continue

            annular_area = math.pi * (r_a * r_a - r_b * r_b)
            if _has_matching_annular_shoulder(cand_a, entry_b["cand"], annular_area):
                cand_a["stepped_bore_role"] = {
                    "role": "counterbore",
                    "paired_feature_id": f"cyl_{entry_b['idx'] + 1}",
                    "pilot_diameter_mm": round(r_b * 2.0, 3),
                }
                break


def _annotate_coaxial_seams(enriched_candidates, cfg):
    """
    Detect seam-split cylindrical surface patches sharing the same collinear axis,
    radius, and axial span so seam duplication is surfaced without hiding surfaces.
    """

    partial_entries = []
    for idx, cand in enumerate(enriched_candidates):
        circ = _analyze_circularity(cand, cfg)
        if circ["is_full_cylinder"]:
            continue
        origin, direction = _extract_axis_info(cand)
        boundaries = cand.get("boundaries") or []
        if origin is None or direction is None or not boundaries:
            continue
        proj = [_project_point_dict(b["center"], origin, direction) for b in boundaries]
        partial_entries.append(
            {
                "idx": idx,
                "cand": cand,
                "radius": float(cand["radius"]),
                "orientation": cand.get("orientation", ""),
                "origin": origin,
                "direction": direction,
                "min_proj": min(proj),
                "max_proj": max(proj),
            }
        )

    group_counter = 0
    for i, entry_a in enumerate(partial_entries):
        if "coaxial_seam_group_id" in entry_a["cand"]:
            continue
        matches = [entry_a]
        for entry_b in partial_entries[i + 1 :]:
            if entry_b["orientation"] != entry_a["orientation"]:
                continue
            if abs(entry_a["radius"] - entry_b["radius"]) > 0.02:
                continue
            if not _are_axes_collinear(
                entry_a["origin"],
                entry_a["direction"],
                entry_b["origin"],
                entry_b["direction"],
                tol=cfg["axis_alignment_tolerance"],
            ):
                continue
            pb = [
                _project_point_dict(b["center"], entry_a["origin"], entry_a["direction"])
                for b in entry_b["cand"].get("boundaries") or []
            ]
            if (
                abs(entry_a["min_proj"] - min(pb)) <= 0.05
                and abs(entry_a["max_proj"] - max(pb)) <= 0.05
            ):
                matches.append(entry_b)

        if len(matches) > 1:
            group_counter += 1
            gid = f"seam_group_{group_counter}"
            for item in matches:
                item["cand"]["coaxial_seam_group_id"] = gid

    return group_counter


def interpret_part_features(shape, config=None):
    """
    Recognize and interpret all cylindrical machining features in a CadQuery shape.
    """

    if shape is None or not hasattr(shape, "Faces"):
        raise ValueError("A valid CadQuery shape is required.")

    cfg = validate_interpretation_config(config)
    start_time = time.perf_counter()

    shape_index = ShapeFeatureIndex(shape)
    face_count = len(shape_index.faces)
    if face_count > MAX_CNC_FACES:
        raise ValueError(
            f"CAD model has {face_count} B-Rep faces, exceeding the CNC analysis limit of {MAX_CNC_FACES}."
        )

    cylindrical_faces = shape_index.cylindrical_faces
    if len(cylindrical_faces) > MAX_CNC_CYLINDRICAL_FACES:
        raise ValueError(
            f"CAD model has {len(cylindrical_faces)} cylindrical faces, exceeding the CNC analysis limit of {MAX_CNC_CYLINDRICAL_FACES}."
        )

    enriched_candidates = []
    for face in cylindrical_faces:
        if (time.perf_counter() - start_time) > MAX_FEATURE_RECOGNITION_SEC:
            raise TimeoutError(
                f"CNC feature analysis exceeded the {int(MAX_FEATURE_RECOGNITION_SEC)}s processing budget on a high-complexity CAD model."
            )
        candidate = analyze_cylindrical_candidate(
            shape, face, shape_index=shape_index
        )
        origin, direction = get_cylinder_axis(face)
        u_min, u_max, v_min, v_max = face.uvBounds()
        candidate["uv_bounds"] = {
            "u_min": float(u_min),
            "u_max": float(u_max),
            "v_min": float(v_min),
            "v_max": float(v_max),
        }
        candidate["axis"] = {
            "origin": {
                "x": get_coordinate(origin, "x"),
                "y": get_coordinate(origin, "y"),
                "z": get_coordinate(origin, "z"),
            },
            "direction": _normalize_vector(
                {
                    "x": get_coordinate(direction, "x"),
                    "y": get_coordinate(direction, "y"),
                    "z": get_coordinate(direction, "z"),
                }
            ),
        }
        enriched_candidates.append(candidate)

    _annotate_stepped_bores(enriched_candidates, cfg)
    seam_group_count = _annotate_coaxial_seams(enriched_candidates, cfg)
    part_context = _build_part_context(
        shape, enriched_candidates, cfg, shape_index=shape_index
    )

    interpreted_features = [
        interpret_cylindrical_feature(
            candidate,
            part_context=part_context,
            config=cfg,
            feature_id=f"cyl_{index}",
        )
        for index, candidate in enumerate(enriched_candidates, start=1)
    ]

    primary_op_counts = {}
    for feat in interpreted_features:
        op = feat["operations"]["primary_operation"]
        primary_op_counts[op] = primary_op_counts.get(op, 0) + 1

    coaxial_split_face_count = sum(
        1 for cand in enriched_candidates if cand.get("coaxial_seam_group_id")
    )

    part_uncertainties = []
    if part_context["other_face_count"] > 0:
        part_uncertainties.append(
            f"Part contains {part_context['other_face_count']} non-planar, "
            "non-cylindrical face(s) (e.g., fillets, chamfers, cones, or "
            "freeform surfaces) not yet interpreted."
        )
    if coaxial_split_face_count > 0:
        part_uncertainties.append(
            f"Detected {coaxial_split_face_count} coaxial seam-split cylindrical surface(s) across "
            f"{seam_group_count} group(s); individual CAD patches may represent parts of the same cylinder."
        )
    if part_context["multi_setup_required"]:
        part_uncertainties.append(
            f"Cylindrical features span {part_context['distinct_axis_count']} "
            f"distinct axis orientations ({', '.join(part_context['distinct_axis_labels'])}); "
            "multiple setups or 4/5-axis indexing will likely be required."
        )
    if not interpreted_features:
        part_uncertainties.append(
            "No cylindrical features detected; prismatic/planar milling "
            "interpretation is required for time and cost estimation."
        )
    else:
        part_uncertainties.append(
            "Planar stock facing, outer contour milling, and pocket features "
            "are not yet interpreted by this cylindrical feature layer."
        )

    confidence_scores = [
        feat["confidence"]["score"] for feat in interpreted_features
    ]
    avg_confidence = (
        round(sum(confidence_scores) / len(confidence_scores), 2)
        if confidence_scores
        else None
    )

    return {
        "part_summary": {
            **part_context,
            "cylindrical_feature_count": len(interpreted_features),
            "coaxial_split_face_count": coaxial_split_face_count,
            "coaxial_seam_group_count": seam_group_count,
            "average_confidence_score": avg_confidence,
        },
        "interpreted_features": interpreted_features,
        "operation_summary": {
            "primary_operation_counts": primary_op_counts,
            "inferred_operation_count": sum(
                1
                for f in interpreted_features
                if f["manufacturing_interpretation"]["classification_status"] == "inferred"
            ),
            "uncertain_feature_count": sum(
                1
                for f in interpreted_features
                if f["manufacturing_interpretation"]["classification_status"] == "uncertain"
            ),
            "unsupported_feature_count": sum(
                1
                for f in interpreted_features
                if f["manufacturing_interpretation"]["classification_status"] == "unsupported"
            ),
            "drilling_candidate_count": sum(
                1
                for f in interpreted_features
                if f["manufacturing_interpretation"]["drilling_assessment"]
                in {"primary", "pilot_or_pre_drill", "micro_drilling"}
            ),
            "boring_candidate_count": sum(
                1
                for f in interpreted_features
                if f["manufacturing_interpretation"]["boring_assessment"]
                == "recommended_for_size"
                or "boring" in f["operations"]["candidate_operations"]
            ),
            "milling_boss_count": sum(
                1
                for f in interpreted_features
                if f["manufacturing_interpretation"]["feature_family"] == "boss"
                and f["manufacturing_interpretation"]["milling_vs_turning"]
                == "milling"
            ),
            "turning_candidate_count": sum(
                1
                for f in interpreted_features
                if "turning"
                in f["manufacturing_interpretation"]["milling_vs_turning"]
            ),
            "counterbore_count": sum(
                1
                for f in interpreted_features
                if f["manufacturing_interpretation"]["feature_type"]
                == "counterbore"
            ),
            "intersecting_hole_count": sum(
                1
                for f in interpreted_features
                if f["manufacturing_interpretation"]["feature_type"]
                == "intersecting_hole_segment"
            ),
        },
        "part_uncertainties": part_uncertainties,
        "config_used": cfg,
    }


def interpret_step_features(file_path, config=None):
    """Load a STEP/STP CAD file and interpret its cylindrical machining features."""

    path = Path(file_path)

    if path.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("Only STEP (.step, .stp) files are supported")

    if not path.exists():
        raise FileNotFoundError(f"STEP file not found: {path}")

    imported = cq.importers.importStep(str(path))
    shape = imported.val()

    if shape is None:
        raise ValueError("STEP file contains no usable geometry")

    result = interpret_part_features(shape, config=config)
    result["file_name"] = path.name
    return result
