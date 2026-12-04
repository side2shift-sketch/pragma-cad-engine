from pathlib import Path

from app.manufacturing.cnc.engine import extract_step_geometry_summary, load_step_shape


def classify_cylindrical_face(orientation: str) -> str:
    """
    Candidate classification based on face orientation.

    This is a heuristic and is not yet a universal feature-recognition rule.
    """

    if orientation.endswith("REVERSED"):
        return "internal_cylindrical_candidate"

    if orientation.endswith("FORWARD"):
        return "external_cylindrical_candidate"

    return "unclassified"


def analyze_step_file(file_path: str) -> dict:
    """
    Analyze a STEP CAD file and extract geometry, topology,
    and cylindrical feature information.
    """

    path = Path(file_path)
    shape = load_step_shape(path)
    summary = extract_step_geometry_summary(shape, file_name=path.name)

    cylindrical_features = []
    for face in shape.Faces():
        if face.geomType() != "CYLINDER":
            continue

        surface = face._geomAdaptor()
        radius = surface.Radius()
        u_min, u_max, v_min, v_max = face.uvBounds()
        cylinder_length = abs(v_max - v_min)
        orientation = str(face.wrapped.Orientation())
        feature_class = classify_cylindrical_face(orientation)

        axis = surface.Axis()
        axis_location = axis.Location()
        axis_direction = axis.Direction()

        cylindrical_features.append(
            {
                "type": "cylindrical_surface",
                "candidate_classification": feature_class,
                "orientation": orientation,
                "radius_mm": round(radius, 3),
                "diameter_mm": round(radius * 2, 3),
                "axial_length_mm": round(cylinder_length, 3),
                "surface_area_mm2": round(face.Area(), 3),
                "axis_location_mm": {
                    "x": round(axis_location.X(), 3),
                    "y": round(axis_location.Y(), 3),
                    "z": round(axis_location.Z(), 3),
                },
                "axis_direction": {
                    "x": round(axis_direction.X(), 3),
                    "y": round(axis_direction.Y(), 3),
                    "z": round(axis_direction.Z(), 3),
                },
                "uv_bounds": {
                    "u_min": round(u_min, 3),
                    "u_max": round(u_max, 3),
                    "v_min": round(v_min, 3),
                    "v_max": round(v_max, 3),
                },
            }
        )

    summary["cylindrical_features"] = cylindrical_features
    return summary
