from pathlib import Path

import cadquery as cq

from cnc_cost_engine import estimate_cnc_cost, validate_quantity
from cnc_feature_interpretation import (
    interpret_part_features,
    validate_interpretation_config,
)
from cnc_machining_time import (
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
