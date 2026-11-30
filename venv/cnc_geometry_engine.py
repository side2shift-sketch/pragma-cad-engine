
import cadquery as cq
from pathlib import Path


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

    # Validate file extension
    if path.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("Only STEP (.step, .stp) files are supported")

    # Validate file existence
    if not path.exists():
        raise FileNotFoundError(f"STEP file not found: {path}")

    # Import STEP geometry
    imported = cq.importers.importStep(str(path))
    shape = imported.val()

    if shape is None:
        raise ValueError("STEP file contains no usable geometry")

    # Bounding box
    bbox = shape.BoundingBox()

    # Solid information
    solids = shape.Solids()

    # Geometry properties
    volume = shape.Volume()
    surface_area = shape.Area()
    center = shape.Center()

    # Topology
    faces = shape.Faces()
    edges = shape.Edges()
    vertices = shape.Vertices()

    # Surface classification
    surface_types = [face.geomType() for face in faces]

    planar_faces = surface_types.count("PLANE")
    cylindrical_faces = surface_types.count("CYLINDER")

    other_faces = len(faces) - planar_faces - cylindrical_faces

    # Extract cylindrical features
    cylindrical_features = []

    for face in faces:
        if face.geomType() != "CYLINDER":
            continue

        surface = face._geomAdaptor()

        radius = surface.Radius()

        # Extract trimmed cylindrical face bounds
        u_min, u_max, v_min, v_max = face.uvBounds()

        # Axial length from trimmed face parameter bounds
        cylinder_length = abs(v_max - v_min)

        # Face orientation
        orientation = str(face.wrapped.Orientation())

        # Candidate classification
        feature_class = classify_cylindrical_face(orientation)

        # Cylinder axis information
        axis = surface.Axis()

        axis_location = axis.Location()
        axis_direction = axis.Direction()

        cylindrical_features.append({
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
        })

    return {
        "engine": "CadQuery",
        "file_name": path.name,
        "geometry_type": "STEP",
        "valid": shape.isValid(),
        "solid_count": len(solids),

        "dimensions_mm": {
            "x": round(bbox.xlen, 3),
            "y": round(bbox.ylen, 3),
            "z": round(bbox.zlen, 3),
        },

        "volume_mm3": round(volume, 3),
        "surface_area_mm2": round(surface_area, 3),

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

        "cylindrical_features": cylindrical_features,
    }
