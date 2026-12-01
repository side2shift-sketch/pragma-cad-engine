from pathlib import Path

import cadquery as cq

from app.manufacturing.cnc.cost import estimate_cnc_cost, validate_quantity
from app.manufacturing.cnc.operations import (
    interpret_part_features,
    validate_interpretation_config,
)
from app.manufacturing.cnc.timing import (
    estimate_cnc_machining_time,
    validate_material,
)


def _deduplicate_preserve_order(items):
    """Deduplicate string lists while preserving first-seen order."""

    seen = set()
    unique = []
    for item in items:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def load_step_shape(file_path):
    """Validate and load a STEP/STP CAD file into a CadQuery shape."""

    path = Path(file_path)

    if path.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("Only STEP (.step, .stp) files are supported.")

    if not path.exists():
        raise FileNotFoundError(f"STEP file not found: {path}")

    imported = cq.importers.importStep(str(path))
    shape = imported.val()

    if shape is None:
        raise ValueError("STEP file contains no usable geometry.")

    solids = shape.Solids()
    faces = shape.Faces()
    if not solids or not faces:
        raise ValueError("STEP file contains no usable 3D solid geometry.")

    return shape


def extract_step_geometry_summary(shape, file_name=None):
    """Extract normalized geometry and topology measurements from a CadQuery shape."""

    bbox = shape.BoundingBox()
    solids = shape.Solids()
    faces = shape.Faces()
    edges = shape.Edges()
    vertices = shape.Vertices()
    center = shape.Center()

    surface_types = [face.geomType() for face in faces]
    planar_faces = surface_types.count("PLANE")
    cylindrical_faces = surface_types.count("CYLINDER")
    other_faces = len(faces) - planar_faces - cylindrical_faces

    summary = {
        "engine": "CadQuery",
        "geometry_type": "STEP",
        "valid": bool(shape.isValid()),
        "solid_count": len(solids),
        "dimensions_mm": {
            "x": round(bbox.xlen, 3),
            "y": round(bbox.ylen, 3),
            "z": round(bbox.zlen, 3),
        },
        "volume_mm3": round(shape.Volume(), 3),
        "surface_area_mm2": round(shape.Area(), 3),
        "center_of_mass_mm": {
            "x": round(center.x, 3),
            "y": round(center.y, 3),
            "z": round(center.z, 3),
        },
        "topology": {
            "face_count": len(faces),
            "edge_count": len(edges),
            "vertex_count": len(vertices),
            "planar_face_count": planar_faces,
            "cylindrical_face_count": cylindrical_faces,
            "other_face_count": other_faces,
        },
    }

    if file_name is not None:
        summary["file_name"] = file_name

    return summary


def analyze_step_geometry_and_features(
    file_path,
    interpretation_config=None,
):
    """Load a STEP file once and run geometry + cylindrical feature interpretation."""

    validate_interpretation_config(interpretation_config)
    path = Path(file_path)
    shape = load_step_shape(path)

    geometry = extract_step_geometry_summary(shape, file_name=path.name)
    interpretation = interpret_part_features(
        shape,
        config=interpretation_config,
    )

    return {
        "geometry": geometry,
        "feature_interpretation": interpretation,
    }


def run_cnc_pipeline(
    file_path,
    material="aluminum_6061",
    quantity=1,
    interpretation_config=None,
    time_settings=None,
    cost_settings=None,
):
    """
    Execute the complete CNC manufacturing intelligence pipeline on a STEP file:
    import -> geometry analysis -> feature interpretation -> machining time -> cost.
    """

    material_key, _ = validate_material(material)
    qty = validate_quantity(quantity)
    validate_interpretation_config(interpretation_config)

    path = Path(file_path)
    shape = load_step_shape(path)

    geometry = extract_step_geometry_summary(shape, file_name=path.name)
    interpretation = interpret_part_features(
        shape,
        config=interpretation_config,
    )
    machining_time = estimate_cnc_machining_time(
        interpretation_result=interpretation,
        part_geometry=geometry,
        material=material_key,
        settings=time_settings,
    )
    cost_estimate = estimate_cnc_cost(
        machining_time_result=machining_time,
        quantity=qty,
        settings=cost_settings,
    )

    extra_warnings = []
    if geometry["solid_count"] > 1:
        extra_warnings.append(
            f"STEP file contains {geometry['solid_count']} separate solids; "
            "single-part CNC analysis assumes one machined body."
        )

    warnings = _deduplicate_preserve_order(
        extra_warnings
        + list(interpretation.get("part_uncertainties") or [])
        + list(cost_estimate.get("uncertainties") or [])
    )

    return {
        "geometry": geometry,
        "feature_interpretation": interpretation,
        "machining_time": machining_time,
        "cost_estimate": cost_estimate,
        "warnings": warnings,
    }


def get_cnc_capabilities() -> dict:
    """Report supported CAD formats, CNC materials, shop profiles, and defaults."""

    from app.core.shop_profiles import list_shop_profiles
    from app.manufacturing.cnc.cost import CNC_MATERIAL_RATES, DEFAULT_CNC_COST_SETTINGS
    from app.manufacturing.cnc.timing import (
        DEFAULT_MACHINING_TIME_SETTINGS,
        MATERIAL_MACHINABILITY_PRESETS,
    )

    materials = {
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
        "process": "cnc_machining",
        "supported_formats": ["STEP", "STP"],
        "cad_kernel_available": True,
        "materials": materials,
        "shop_profiles": list_shop_profiles(),
        "default_time_settings": DEFAULT_MACHINING_TIME_SETTINGS.copy(),
        "default_cost_settings": DEFAULT_CNC_COST_SETTINGS.copy(),
    }


def run_cnc_workflow(
    file_path,
    *,
    material: str = "aluminum_6061",
    quantity: int = 1,
    shop_profile: str | None = None,
    interpretation_config=None,
    time_settings=None,
    cost_settings=None,
):
    """
    Execute the dedicated CNC Machining workflow on a STEP/STP CAD file,
    optionally applying a calibrated shop profile.
    """

    from app.core.shop_profiles import get_shop_profile

    profile = get_shop_profile(shop_profile) if shop_profile else None
    merged_time = dict(profile["time_settings"]) if profile else {}
    if time_settings:
        merged_time.update(time_settings)

    merged_cost = dict(profile["cost_settings"]) if profile else {}
    if cost_settings:
        merged_cost.update(cost_settings)

    pipeline = run_cnc_pipeline(
        file_path,
        material=material,
        quantity=quantity,
        interpretation_config=interpretation_config,
        time_settings=merged_time or None,
        cost_settings=merged_cost or None,
    )

    geometry = pipeline["geometry"]
    interp = pipeline["feature_interpretation"]
    timing = pipeline["machining_time"]
    cost = pipeline["cost_estimate"]

    limitations = [
        "Feature recognition and operation inference currently interpret cylindrical surfaces (holes, counterbores, bosses, fillets); arbitrary freeform surfacing is not decomposed.",
        "Machining time and cost use heuristic MRR/feed rates and baseline shop rates without CAM toolpaths or supplier quotes.",
    ]

    if profile:
        dims = geometry["dimensions_mm"]
        env = profile["cnc_max_envelope_mm"]
        fits = all(
            p <= e + 1e-6
            for p, e in zip(
                sorted([dims["x"], dims["y"], dims["z"]]),
                sorted([env["x"], env["y"], env["z"]]),
            )
        )
        envelope_check = {
            "status": "checked",
            "fits": fits,
            "part_dimensions_mm": dims,
            "cnc_max_envelope_mm": env,
        }
        if not fits:
            pipeline["warnings"].append(
                f"Part dimensions exceed configured '{profile['label']}' CNC machine envelope."
            )
    else:
        envelope_check = {"status": "not_configured", "fits": None}

    return {
        "process": "cnc_machining",
        "engine": "Pragma CNC Engine",
        "status": "success",
        "shop_profile": (
            {"key": profile["key"], "label": profile["label"]}
            if profile
            else None
        ),
        "envelope_check": envelope_check,
        "geometry": geometry,
        "feature_interpretation": interp,
        "machining_time": timing,
        "cost_estimate": cost,
        "warnings": pipeline["warnings"],
        "limitations": limitations,
    }
