import math
from typing import Any


LEGACY_STOCK_TYPE = "legacy_bounding_box"

STOCK_TYPE_SPECS: dict[str, dict[str, Any]] = {
    "automatic": {
        "key": "automatic",
        "label": "Automatic Stock Selection",
        "description": (
            "Selects a round bar with allowance for coaxial turned parts or a "
            "rectangular billet with allowance for prismatic parts."
        ),
        "required_dimensions_mm": [],
        "formula_description": "Coaxial: pi * (D/2)^2 * L; Prismatic: L * W * H",
    },
    "rectangular_bar": {
        "key": "rectangular_bar",
        "label": "Rectangular Bar / Billet",
        "description": "Explicit rectangular bar or billet stock blank (mm).",
        "required_dimensions_mm": ["length_mm", "width_mm", "height_mm"],
        "formula_description": "V = length_mm * width_mm * height_mm",
    },
    "round_bar": {
        "key": "round_bar",
        "label": "Round Bar",
        "description": "Cylindrical bar stock defined by diameter and length (mm).",
        "required_dimensions_mm": ["diameter_mm", "length_mm"],
        "formula_description": "V = pi * (diameter_mm / 2)^2 * length_mm",
    },
    "plate": {
        "key": "plate",
        "label": "Plate",
        "description": "Flat rolled or milled plate stock defined by length, width, and thickness (mm).",
        "required_dimensions_mm": ["length_mm", "width_mm", "thickness_mm"],
        "formula_description": "V = length_mm * width_mm * thickness_mm",
    },
    "square_bar": {
        "key": "square_bar",
        "label": "Square Bar",
        "description": "Square cross-section bar defined by side length and bar length (mm).",
        "required_dimensions_mm": ["side_mm", "length_mm"],
        "formula_description": "V = side_mm^2 * length_mm",
    },
    "custom_rectangular": {
        "key": "custom_rectangular",
        "label": "Custom Rectangular Stock",
        "description": "Manually specified rectangular blank dimensions (mm).",
        "required_dimensions_mm": ["length_mm", "width_mm", "height_mm"],
        "formula_description": "V = length_mm * width_mm * height_mm",
    },
}

EXPLICIT_STOCK_TYPES = {
    "rectangular_bar",
    "round_bar",
    "plate",
    "square_bar",
    "custom_rectangular",
}

ALL_VALID_STOCK_TYPES = set(STOCK_TYPE_SPECS)


def _validate_positive_finite_dimension(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Stock dimension '{field_name}' must be a numeric value in mm.")
    val = float(value)
    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(
            f"Stock dimension '{field_name}' must be a positive finite number (> 0 mm)."
        )
    return round(val, 4)


def validate_stock_spec(
    stock_type: str | None = None,
    stock_dimensions: dict[str, Any] | None = None,
) -> tuple[str | None, dict[str, float]]:
    """
    Validate stock type and explicit stock dimensions (all dimensions in mm).

    Returns `(normalized_stock_type, validated_dimensions_mm)`.
    `stock_type=None` preserves legacy combined bounding-box fallback behavior.
    """

    if stock_type is None:
        if stock_dimensions:
            raise ValueError(
                "Select an explicit 'stock_type' when supplying 'stock_dimensions'."
            )
        return None, {}

    if not isinstance(stock_type, str) or not stock_type.strip():
        raise ValueError("'stock_type' must be a non-empty string or null.")

    normalized_type = stock_type.strip().lower()
    if normalized_type not in ALL_VALID_STOCK_TYPES:
        supported = ", ".join(sorted(ALL_VALID_STOCK_TYPES))
        raise ValueError(
            f"Unsupported stock_type '{stock_type}'. Supported values: {supported}"
        )

    if normalized_type == "automatic":
        if stock_dimensions:
            raise ValueError(
                "'stock_dimensions' must not be provided when stock_type is 'automatic'."
            )
        return normalized_type, {}

    required_fields = STOCK_TYPE_SPECS[normalized_type]["required_dimensions_mm"]
    if not isinstance(stock_dimensions, dict):
        req_text = ", ".join(required_fields)
        raise ValueError(
            f"Stock type '{normalized_type}' requires 'stock_dimensions' with keys: {req_text} (in mm)."
        )

    missing = [f for f in required_fields if f not in stock_dimensions or stock_dimensions[f] is None]
    if missing:
        raise ValueError(
            f"Missing required stock dimension(s) for '{normalized_type}': {', '.join(missing)} (mm)."
        )

    unknown = set(stock_dimensions) - set(required_fields)
    if unknown:
        raise ValueError(
            f"Unexpected stock dimension(s) for '{normalized_type}': {', '.join(sorted(unknown))}."
        )

    validated = {
        field: _validate_positive_finite_dimension(stock_dimensions[field], field)
        for field in required_fields
    }
    return normalized_type, validated


def calculate_stock_volume_cm3(
    stock_type: str,
    dimensions_mm: dict[str, float],
) -> float:
    """
    Compute geometric volume in cm^3 from validated mm stock dimensions.
    All inputs are mm; outputs are cm^3 (1 cm^3 = 1000 mm^3).
    """

    if stock_type in {"rectangular_bar", "custom_rectangular"}:
        vol_mm3 = (
            dimensions_mm["length_mm"]
            * dimensions_mm["width_mm"]
            * dimensions_mm["height_mm"]
        )
    elif stock_type == "round_bar":
        radius_mm = dimensions_mm["diameter_mm"] / 2.0
        vol_mm3 = math.pi * (radius_mm * radius_mm) * dimensions_mm["length_mm"]
    elif stock_type == "plate":
        vol_mm3 = (
            dimensions_mm["length_mm"]
            * dimensions_mm["width_mm"]
            * dimensions_mm["thickness_mm"]
        )
    elif stock_type == "square_bar":
        side = dimensions_mm["side_mm"]
        vol_mm3 = (side * side) * dimensions_mm["length_mm"]
    else:
        raise ValueError(f"Unsupported stock geometry calculation for '{stock_type}'.")

    vol_cm3 = vol_mm3 / 1000.0
    if not math.isfinite(vol_cm3) or vol_cm3 <= 0.0:
        raise ValueError("Computed stock volume must be positive and finite.")
    return round(vol_cm3, 3)


def _check_rectangular_fit(
    part_dims_mm: dict[str, float],
    stock_dims_mm: dict[str, float],
    keys: tuple[str, str, str],
) -> tuple[bool, str, str]:
    px = float(part_dims_mm["x"])
    py = float(part_dims_mm["y"])
    pz = float(part_dims_mm["z"])
    sx = float(stock_dims_mm[keys[0]])
    sy = float(stock_dims_mm[keys[1]])
    sz = float(stock_dims_mm[keys[2]])

    if px <= sx + 1e-6 and py <= sy + 1e-6 and pz <= sz + 1e-6:
        return (
            True,
            "direct_axis_aligned",
            "Finished part fits inside selected stock in CAD native X/Y/Z axis alignment.",
        )

    part_sorted = sorted((px, py, pz))
    stock_sorted = sorted((sx, sy, sz))
    if all(p <= s + 1e-6 for p, s in zip(part_sorted, stock_sorted)):
        return (
            True,
            "orthogonal_90deg_reorientation_required",
            "Finished part fits inside selected stock only after 90-degree orthogonal "
            "reorientation of part axes relative to stock faces; dimensions were not altered.",
        )

    return (
        False,
        "incompatible_dimensions",
        f"Part bounding box ({px:.3f} x {py:.3f} x {pz:.3f} mm) exceeds selected "
        f"stock blank ({sx:.3f} x {sy:.3f} x {sz:.3f} mm) in all orthogonal orientations.",
    )


def _check_square_bar_fit(
    part_dims_mm: dict[str, float],
    side_mm: float,
    length_mm: float,
) -> tuple[bool, str, str]:
    px = float(part_dims_mm["x"])
    py = float(part_dims_mm["y"])
    pz = float(part_dims_mm["z"])

    candidates = [
        ("z_along_bar_length", pz, px, py),
        ("x_along_bar_length", px, py, pz),
        ("y_along_bar_length", py, px, pz),
    ]
    for label, axial, c1, c2 in candidates:
        if axial <= length_mm + 1e-6 and c1 <= side_mm + 1e-6 and c2 <= side_mm + 1e-6:
            return (
                True,
                f"square_bar_{label}",
                f"Part fits inside {side_mm:.3f} x {side_mm:.3f} x {length_mm:.3f} mm "
                f"square bar with assumption '{label.replace('_', ' ')}'.",
            )

    return (
        False,
        "incompatible_dimensions",
        f"Part bounding box ({px:.3f} x {py:.3f} x {pz:.3f} mm) cannot fit inside "
        f"square bar ({side_mm:.3f} x {side_mm:.3f} x {length_mm:.3f} mm).",
    )


def _check_round_bar_fit(
    part_dims_mm: dict[str, float],
    diameter_mm: float,
    length_mm: float,
    *,
    is_coaxial_part: bool = False,
) -> tuple[bool, str, str]:
    px = float(part_dims_mm["x"])
    py = float(part_dims_mm["y"])
    pz = float(part_dims_mm["z"])

    candidates = [
        ("z_along_bar_axis", pz, px, py),
        ("x_along_bar_axis", px, py, pz),
        ("y_along_bar_axis", py, px, pz),
    ]
    for label, axial, c1, c2 in candidates:
        if axial > length_mm + 1e-6:
            continue
        if is_coaxial_part and abs(c1 - c2) <= max(0.5, 0.02 * max(c1, c2)):
            # For coaxial cylindrical bodies aligned on this axis, OD equals cross-section width.
            required_dia = max(c1, c2)
            note_kind = "coaxial OD envelope"
        else:
            # Conservative enclosing cylinder around a rectangular cross-section.
            required_dia = math.hypot(c1, c2)
            note_kind = "rectangular bounding cross-section diagonal"

        if required_dia <= diameter_mm + 1e-6:
            return (
                True,
                f"round_bar_{label}",
                f"Part fits inside Ø{diameter_mm:.3f} x {length_mm:.3f} mm round bar "
                f"under '{label.replace('_', ' ')}' assumption (required {note_kind}: "
                f"{required_dia:.3f} mm).",
            )

    min_diag = min(math.hypot(px, py), math.hypot(py, pz), math.hypot(px, pz))
    return (
        False,
        "incompatible_dimensions",
        f"Part bounding box ({px:.3f} x {py:.3f} x {pz:.3f} mm) cannot fit inside "
        f"Ø{diameter_mm:.3f} x {length_mm:.3f} mm round bar (minimum enclosing diameter "
        f"check requires >= {min_diag:.3f} mm unless coaxial cylindrical alignment applies).",
    )


def validate_stock_compatibility(
    *,
    stock_type: str,
    stock_dimensions_mm: dict[str, float],
    stock_volume_cm3: float,
    part_dimensions_mm: dict[str, float],
    part_volume_cm3: float | None,
    is_coaxial_part: bool = False,
) -> tuple[bool, str, str]:
    """
    Validate that the selected raw stock blank geometrically contains the finished part.
    Does not mutate, rotate, or resize user-provided stock dimensions.
    """

    if not part_dimensions_mm or not all(
        axis in part_dimensions_mm and float(part_dimensions_mm[axis]) > 0
        for axis in ("x", "y", "z")
    ):
        raise ValueError("Finished part dimensions are missing or invalid for stock check.")

    if part_volume_cm3 is not None and part_volume_cm3 > stock_volume_cm3 + 1e-4:
        raise ValueError(
            f"Selected {stock_type} volume ({stock_volume_cm3:.3f} cm^3) is smaller than "
            f"finished part volume ({part_volume_cm3:.3f} cm^3)."
        )

    if stock_type in {"rectangular_bar", "custom_rectangular"}:
        fits, orientation_assumption, msg = _check_rectangular_fit(
            part_dimensions_mm,
            stock_dimensions_mm,
            ("length_mm", "width_mm", "height_mm"),
        )
    elif stock_type == "plate":
        fits, orientation_assumption, msg = _check_rectangular_fit(
            part_dimensions_mm,
            stock_dimensions_mm,
            ("length_mm", "width_mm", "thickness_mm"),
        )
    elif stock_type == "square_bar":
        fits, orientation_assumption, msg = _check_square_bar_fit(
            part_dimensions_mm,
            stock_dimensions_mm["side_mm"],
            stock_dimensions_mm["length_mm"],
        )
    elif stock_type == "round_bar":
        fits, orientation_assumption, msg = _check_round_bar_fit(
            part_dimensions_mm,
            stock_dimensions_mm["diameter_mm"],
            stock_dimensions_mm["length_mm"],
            is_coaxial_part=is_coaxial_part,
        )
    else:
        raise ValueError(f"Unsupported stock_type for compatibility check: {stock_type}")

    if not fits:
        raise ValueError(msg)

    return fits, orientation_assumption, msg


def resolve_stock_model(
    *,
    part_geometry: dict[str, Any],
    interpretation_result: dict[str, Any],
    machining_time_result: dict[str, Any],
    stock_type: str | None = None,
    stock_dimensions: dict[str, Any] | None = None,
    allow_multi_solid_override: bool = False,
) -> dict[str, Any]:
    """
    Resolve raw stock geometry, CAD compatibility, geometric utilization, and waste.

    Distinguishes:
    - Single-solid explicit stock blank -> exact selected stock volume & geometric waste.
    - Single-solid `automatic` -> safe coaxial round bar or rectangular billet with allowance.
    - Unspecified (`stock_type=None`) -> preserved legacy combined bounding-box allowance mode.
    - Multi-solid assembly (`solid_count > 1`) -> restricts single-blank subtraction and
      marks per-part stock requirements as pending.
    """

    solid_count = int((part_geometry or {}).get("solid_count") or 1)
    is_assembly = bool((part_geometry or {}).get("is_assembly")) or solid_count > 1
    dims = (part_geometry or {}).get("dimensions_mm") or {}
    part_vol_mm3 = (part_geometry or {}).get("volume_mm3")
    finished_part_volume_cm3 = (
        round(float(part_vol_mm3) / 1000.0, 3) if part_vol_mm3 is not None else None
    )

    part_summary = (interpretation_result or {}).get("part_summary") or {}
    stock_and_bulk = (machining_time_result or {}).get("stock_and_bulk_summary") or {}
    time_settings = (machining_time_result or {}).get("settings_used") or {}
    allowance_mm = float(time_settings.get("stock_allowance_per_side_mm", 2.0))
    has_bulk_milling = bool(stock_and_bulk.get("has_bulk_milling", True))
    is_coaxial = bool(part_summary.get("is_coaxial_part")) and not has_bulk_milling

    normalized_type, validated_dims = validate_stock_spec(stock_type, stock_dimensions)

    common_assumptions = [
        "Material utilization and theoretical waste are geometric volume comparisons only; "
        "actual production scrap varies with kerf, fixturing/chucking allowance, face skim, and CAM strategy.",
    ]

    # Multi-solid assembly protection: do not silently treat assembly envelope as a valid single blank
    if is_assembly and not allow_multi_solid_override:
        if normalized_type in EXPLICIT_STOCK_TYPES:
            raise ValueError(
                f"Multi-solid STEP assembly ({solid_count} solids) cannot be validated or "
                "subtracted against a single raw stock blank; per-part stock estimation is "
                "pending until individual body manufacturing quotes are supported."
            )

        # Preserve legacy combined envelope fallback only as an explicit non-physical indicator
        # when stock_type is omitted or automatic so existing workflows remain non-breaking.
        fallback_dims = dict(stock_and_bulk.get("stock_dimensions_mm") or {})
        fallback_vol_cm3 = float(stock_and_bulk.get("stock_volume_cm3") or 0.0)
        return {
            "stock_type": normalized_type or LEGACY_STOCK_TYPE,
            "stock_dimensions_mm": fallback_dims,
            "stock_volume_cm3": fallback_vol_cm3,
            "finished_part_volume_cm3": finished_part_volume_cm3,
            "material_utilization_percent": None,
            "theoretical_waste_volume_cm3": None,
            "theoretical_waste_percent": None,
            "calculation_method": "legacy_combined_assembly_envelope_fallback",
            "orientation_assumption": "multi_solid_combined_bounding_box_not_single_workpiece",
            "per_part_stock_status": "pending_individual_part_support",
            "validation_status": "assembly_restriction_pending_per_part",
            "validation_messages": [
                f"STEP file contains {solid_count} separate solids. Combined bounding box "
                "does not represent a single machinable workpiece; per-part stock and waste "
                "requirements are pending individual solid support."
            ],
            "assumptions": [
                f"Legacy combined bounding-box allowance (+{allowance_mm:.1f} mm/side) retained "
                "only as an indicative procurement fallback for multi-solid input.",
                *common_assumptions,
            ],
            "is_legacy_default": True,
        }

    # Explicit user-selected stock blank
    if normalized_type in EXPLICIT_STOCK_TYPES:
        stock_vol_cm3 = calculate_stock_volume_cm3(normalized_type, validated_dims)
        _, orientation_assumption, compat_msg = validate_stock_compatibility(
            stock_type=normalized_type,
            stock_dimensions_mm=validated_dims,
            stock_volume_cm3=stock_vol_cm3,
            part_dimensions_mm=dims,
            part_volume_cm3=finished_part_volume_cm3,
            is_coaxial_part=is_coaxial,
        )
        util_pct, waste_cm3, waste_pct = _compute_utilization_and_waste(
            finished_part_volume_cm3, stock_vol_cm3
        )
        return {
            "stock_type": normalized_type,
            "stock_dimensions_mm": validated_dims,
            "stock_volume_cm3": stock_vol_cm3,
            "finished_part_volume_cm3": finished_part_volume_cm3,
            "material_utilization_percent": util_pct,
            "theoretical_waste_volume_cm3": waste_cm3,
            "theoretical_waste_percent": waste_pct,
            "calculation_method": f"explicit_{normalized_type}_formula",
            "orientation_assumption": orientation_assumption,
            "per_part_stock_status": "not_applicable_single_solid",
            "validation_status": "valid",
            "validation_messages": [compat_msg],
            "assumptions": [
                f"Volume formula used: {STOCK_TYPE_SPECS[normalized_type]['formula_description']} (mm -> cm^3).",
                compat_msg,
                *common_assumptions,
            ],
            "is_legacy_default": False,
        }

    # Automatic safe stock selection (explicitly selected)
    if normalized_type == "automatic":
        dx = float(dims.get("x", 0.0))
        dy = float(dims.get("y", 0.0))
        dz = float(dims.get("z", 0.0))
        if is_coaxial and dx > 0 and dy > 0 and dz > 0:
            # Align cylinder axis along whichever axis spans the distinct length, defaulting Z
            sorted_axes = sorted((dx, dy, dz))
            # If XY are equal (common Z-axis coaxial), OD = max(dx, dy), L = dz
            if abs(dx - dy) <= max(0.5, 0.02 * max(dx, dy)):
                od = max(dx, dy)
                ln = dz
            elif abs(dy - dz) <= max(0.5, 0.02 * max(dy, dz)):
                od = max(dy, dz)
                ln = dx
            elif abs(dx - dz) <= max(0.5, 0.02 * max(dx, dz)):
                od = max(dx, dz)
                ln = dy
            else:
                od = sorted_axes[1]
                ln = sorted_axes[2]

            auto_type = "round_bar"
            auto_dims = {
                "diameter_mm": round(od + 2.0 * allowance_mm, 3),
                "length_mm": round(ln + 2.0 * allowance_mm, 3),
            }
            auto_vol_cm3 = calculate_stock_volume_cm3(auto_type, auto_dims)
            orientation_note = "automatic_coaxial_round_bar_with_allowance"
            method_desc = (
                f"Automatic mode detected a coaxial turned part and selected a safe "
                f"round bar (+{allowance_mm:.1f} mm radial/axial allowance per side)."
            )
        else:
            auto_type = "rectangular_bar"
            auto_dims = {
                "length_mm": round(dx + 2.0 * allowance_mm, 3),
                "width_mm": round(dy + 2.0 * allowance_mm, 3),
                "height_mm": round(dz + 2.0 * allowance_mm, 3),
            }
            auto_vol_cm3 = calculate_stock_volume_cm3(auto_type, auto_dims)
            orientation_note = "automatic_prismatic_rectangular_bar_with_allowance"
            method_desc = (
                f"Automatic mode selected a safe rectangular billet sized to part bounding box "
                f"+{allowance_mm:.1f} mm allowance per side."
            )

        util_pct, waste_cm3, waste_pct = _compute_utilization_and_waste(
            finished_part_volume_cm3, auto_vol_cm3
        )
        return {
            "stock_type": auto_type,
            "stock_selected_mode": "automatic",
            "stock_dimensions_mm": auto_dims,
            "stock_volume_cm3": auto_vol_cm3,
            "finished_part_volume_cm3": finished_part_volume_cm3,
            "material_utilization_percent": util_pct,
            "theoretical_waste_volume_cm3": waste_cm3,
            "theoretical_waste_percent": waste_pct,
            "calculation_method": f"automatic_{auto_type}_with_allowance",
            "orientation_assumption": orientation_note,
            "per_part_stock_status": "not_applicable_single_solid",
            "validation_status": "valid",
            "validation_messages": [method_desc],
            "assumptions": [
                method_desc,
                f"Volume formula used: {STOCK_TYPE_SPECS[auto_type]['formula_description']} (mm -> cm^3).",
                *common_assumptions,
            ],
            "is_legacy_default": False,
        }

    # Unspecified (`stock_type=None`): preserve exact legacy bounding-box behavior explicitly labeled
    legacy_dims = dict(stock_and_bulk.get("stock_dimensions_mm") or {})
    legacy_vol_cm3 = float(stock_and_bulk.get("stock_volume_cm3") or 0.0)
    util_pct, waste_cm3, waste_pct = _compute_utilization_and_waste(
        finished_part_volume_cm3, legacy_vol_cm3
    )
    legacy_msg = (
        f"No stock form was specified; preserved legacy bounding-box envelope (+{allowance_mm:.1f} mm "
        "per side) as default procurement estimate. Specify a stock form (round bar, plate, "
        "square/rectangular billet) for physical blank accuracy."
    )
    return {
        "stock_type": LEGACY_STOCK_TYPE,
        "stock_dimensions_mm": legacy_dims,
        "stock_volume_cm3": legacy_vol_cm3,
        "finished_part_volume_cm3": finished_part_volume_cm3,
        "material_utilization_percent": util_pct,
        "theoretical_waste_volume_cm3": waste_cm3,
        "theoretical_waste_percent": waste_pct,
        "calculation_method": "legacy_bounding_box_allowance",
        "orientation_assumption": "axis_aligned_bounding_box_plus_allowance",
        "per_part_stock_status": "not_applicable_single_solid",
        "validation_status": "legacy_default_assumption",
        "validation_messages": [legacy_msg],
        "assumptions": [
            legacy_msg,
            *common_assumptions,
        ],
        "is_legacy_default": True,
    }


def _compute_utilization_and_waste(
    finished_part_volume_cm3: float | None,
    stock_volume_cm3: float,
) -> tuple[float | None, float | None, float | None]:
    if finished_part_volume_cm3 is None or stock_volume_cm3 <= 0.0:
        return None, None, None
    util_pct = round((finished_part_volume_cm3 / stock_volume_cm3) * 100.0, 2)
    waste_cm3 = round(max(0.0, stock_volume_cm3 - finished_part_volume_cm3), 3)
    waste_pct = round(
        max(0.0, ((stock_volume_cm3 - finished_part_volume_cm3) / stock_volume_cm3) * 100.0),
        2,
    )
    return util_pct, waste_cm3, waste_pct
