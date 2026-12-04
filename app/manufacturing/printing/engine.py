from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.manufacturing.printing.analysis import (
    analyze_topology,
    assess_mesh_quality,
    assess_printability,
    extract_stl_geometry,
    load_stl_mesh_from_path,
)
from app.manufacturing.printing.cost import (
    DEFAULT_SETTINGS as DEFAULT_PRINTING_COST_SETTINGS,
    estimate_cost,
    validate_settings as validate_printing_cost_settings,
)
from app.manufacturing.printing.slicer import (
    MATERIAL_PROFILE,
    PRINTER_PROFILE,
    PRINT_PROFILE,
    PRUSA_SLICER,
    slice_stl,
)


PRINTING_MATERIALS: dict[str, dict[str, Any]] = {
    "pla_generic": {
        "label": "PLA (Generic FFF)",
        "filament_price_per_gram": 1.50,
        "density_g_per_cm3": 1.24,
        "slicer_profile": MATERIAL_PROFILE,
        "notes": "Baseline rigid prototyping polymer (matches Phase 1 default ₹1.50/g).",
    },
    "petg_generic": {
        "label": "PETG (Functional Polymer)",
        "filament_price_per_gram": 1.80,
        "density_g_per_cm3": 1.27,
        "slicer_profile": MATERIAL_PROFILE,
        "notes": "Tougher functional polymer; priced at ₹1.80/g using baseline FFF slice profile.",
    },
    "abs_generic": {
        "label": "ABS (Thermal Polymer)",
        "filament_price_per_gram": 1.95,
        "density_g_per_cm3": 1.04,
        "slicer_profile": MATERIAL_PROFILE,
        "notes": "Higher-temperature polymer; enclosure recommended; priced at ₹1.95/g.",
    },
}

PRINTER_ENVELOPE_PRESETS: dict[str, dict[str, Any]] = {
    "default_unconfigured": {
        "label": "Default Slicer Profile (No Envelope Limit)",
        "build_volume_mm": None,
    },
    "desktop_fff_250": {
        "label": "Desktop FFF (250 × 210 × 210 mm)",
        "build_volume_mm": {"x": 250.0, "y": 210.0, "z": 210.0},
    },
    "large_format_300": {
        "label": "Large-Format FFF (300 × 300 × 300 mm)",
        "build_volume_mm": {"x": 300.0, "y": 300.0, "z": 300.0},
    },
}


def validate_printing_material(material: str) -> tuple[str, dict[str, Any]]:
    """Validate and resolve a 3D printing polymer material preset."""

    if not isinstance(material, str) or not material.strip():
        raise ValueError("Printing material must be a non-empty string.")
    key = material.strip().lower()
    if key not in PRINTING_MATERIALS:
        supported = ", ".join(sorted(PRINTING_MATERIALS))
        raise ValueError(
            f"Unsupported 3D printing material '{material}'. Supported materials: {supported}"
        )
    return key, PRINTING_MATERIALS[key]


def validate_printer_profile(printer_profile: str | None) -> tuple[str, dict[str, Any]]:
    """Validate and resolve an optional printer envelope preset."""

    if printer_profile is None or not str(printer_profile).strip():
        return "default_unconfigured", PRINTER_ENVELOPE_PRESETS["default_unconfigured"]
    key = str(printer_profile).strip().lower()
    if key not in PRINTER_ENVELOPE_PRESETS:
        supported = ", ".join(sorted(PRINTER_ENVELOPE_PRESETS))
        raise ValueError(
            f"Unsupported printer_profile '{printer_profile}'. Supported profiles: {supported}"
        )
    return key, PRINTER_ENVELOPE_PRESETS[key]


def validate_printing_quantity(quantity: int) -> int:
    """Validate 3D printing batch quantity as a positive integer."""

    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ValueError("Quantity must be an integer, not boolean or float.")
    if quantity < 1:
        raise ValueError("Quantity must be at least 1.")
    return quantity


def get_printing_capabilities() -> dict[str, Any]:
    """Report supported formats, materials, printer envelopes, and slicer readiness."""

    return {
        "process": "3d_printing",
        "supported_formats": ["STL"],
        "slicer_available": PRUSA_SLICER.exists(),
        "slicer_presets": {
            "printer_profile": PRINTER_PROFILE,
            "print_profile": PRINT_PROFILE,
            "material_profile": MATERIAL_PROFILE,
        },
        "materials": PRINTING_MATERIALS,
        "printer_profiles": PRINTER_ENVELOPE_PRESETS,
        "default_cost_settings": DEFAULT_PRINTING_COST_SETTINGS.copy(),
    }


def run_printing_workflow(
    stl_path: str | Path,
    *,
    material: str = "pla_generic",
    quantity: int = 1,
    printer_profile: str | None = None,
    cost_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Execute the dedicated 3D Printing analysis workflow on an STL file:
    mesh analysis -> topology & printability -> PrusaSlicer -> unit & batch cost.
    """

    mat_key, mat_info = validate_printing_material(material)
    qty = validate_printing_quantity(quantity)
    prof_key, prof_info = validate_printer_profile(printer_profile)

    path = Path(stl_path)
    if path.suffix.lower() != ".stl":
        raise ValueError("3D Printing workflow supports STL (.stl) files only.")

    mesh = load_stl_mesh_from_path(path)
    geometry = extract_stl_geometry(mesh)
    topology = analyze_topology(mesh)
    quality_assessment = assess_mesh_quality(topology)
    printability = assess_printability(
        geometry=geometry,
        topology=topology,
        quality_assessment=quality_assessment,
        build_volume_mm=prof_info["build_volume_mm"],
    )

    merged_cost_settings = dict(cost_settings or {})
    if "filament_price_per_gram" not in merged_cost_settings:
        merged_cost_settings["filament_price_per_gram"] = mat_info[
            "filament_price_per_gram"
        ]
    validated_cost_settings = validate_printing_cost_settings(merged_cost_settings)

    warnings = list(quality_assessment.get("issues") or [])
    if printability["envelope_check"]["fits"] is False:
        warnings.append(
            f"Part dimensions exceed configured '{prof_info['label']}' build envelope."
        )

    limitations = [
        "PrusaSlicer executes using the configured 'Pragma Generic FFF' slice presets; material selection adjusts filament pricing.",
        "Overhang support removal effort, anisotropic strength, and layer cosmetic finish are not separately scored.",
    ]
    if qty > 1:
        limitations.append(
            "Batch cost and print time scale Phase 1's single-part estimate linearly without build-plate nesting or bulk filament discounts."
        )

    with TemporaryDirectory(prefix="pragma_3dp_") as gcode_dir:
        gcode_path = Path(gcode_dir) / "output.gcode"
        slicer_result = slice_stl(path, gcode_path)

    mfg_data = slicer_result["manufacturing_data"]
    unit_cost = estimate_cost(mfg_data, settings=validated_cost_settings)
    unit_cb = unit_cost["cost_breakdown"]
    unit_time_sec = unit_cost["manufacturing"]["print_time_seconds"]
    unit_weight_g = float(mfg_data["filament_weight_g"])

    return {
        "process": "3d_printing",
        "engine": slicer_result["engine"],
        "status": "success",
        "geometry": geometry,
        "topology": topology,
        "quality_assessment": quality_assessment,
        "printability": printability,
        "material_compatibility": {
            "compatible": True,
            "material_key": mat_key,
            "material_label": mat_info["label"],
            "slicer_profile": mat_info["slicer_profile"],
            "printer_profile": {
                "key": prof_key,
                "label": prof_info["label"],
                "build_volume_mm": prof_info["build_volume_mm"],
            },
            "notes": mat_info["notes"],
        },
        "material_consumption": {
            "filament_length_mm": mfg_data.get("filament_length_mm"),
            "filament_volume_cm3": mfg_data.get("filament_volume_cm3"),
            "unit_filament_weight_g": round(unit_weight_g, 3),
            "total_filament_weight_g": round(unit_weight_g * qty, 3),
        },
        "estimated_print_time": {
            "unit_print_time_text": mfg_data.get("print_time"),
            "unit_print_time_sec": unit_time_sec,
            "total_print_time_sec": unit_time_sec * qty,
            "unit_print_time_hours": unit_cost["manufacturing"]["print_time_hours"],
        },
        "cost_estimate": {
            "currency": unit_cost["currency"],
            "quantity": qty,
            "unit_cost_breakdown": unit_cb,
            "unit_production_cost": unit_cb["production_cost"],
            "unit_selling_price": unit_cb["selling_price"],
            "batch_production_cost": round(unit_cb["production_cost"] * qty, 2),
            "batch_selling_price": round(unit_cb["selling_price"] * qty, 2),
            "pricing_model": unit_cost.get("pricing_model"),
            "settings_used": unit_cost["settings_used"],
        },
        "manufacturing_data": mfg_data,
        "unit_cost_result": unit_cost,
        "warnings": warnings,
        "limitations": limitations,
    }
