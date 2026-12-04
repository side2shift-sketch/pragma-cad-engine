import math

import cadquery as cq
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import (
    TopTools_IndexedDataMapOfShapeListOfShape,
    TopTools_IndexedMapOfShape,
)


TOLERANCE = 0.01
AREA_RELATIVE_TOLERANCE = 0.05
AREA_ABSOLUTE_TOLERANCE = 0.01
RADIUS_TOLERANCE = 0.01
AXIAL_TOLERANCE = 0.01


def get_coordinate(obj, axis):
    """Read coordinates from CadQuery vectors or OpenCascade objects."""

    lower = axis.lower()
    upper = axis.upper()

    if hasattr(obj, lower):
        value = getattr(obj, lower)
        return float(value() if callable(value) else value)

    if hasattr(obj, upper):
        value = getattr(obj, upper)
        return float(value() if callable(value) else value)

    raise AttributeError(f"Cannot read coordinate {axis} from {obj}")


def project_point(point, origin, direction):
    """Project a point onto an axis defined by origin and direction."""

    px = get_coordinate(point, "x") - get_coordinate(origin, "x")
    py = get_coordinate(point, "y") - get_coordinate(origin, "y")
    pz = get_coordinate(point, "z") - get_coordinate(origin, "z")

    dx = get_coordinate(direction, "x")
    dy = get_coordinate(direction, "y")
    dz = get_coordinate(direction, "z")

    return px * dx + py * dy + pz * dz


def _describe_edge(edge):
    """Extract geometric summary dictionary for a topological edge."""

    edge_type = edge.geomType()
    edge_detail = {
        "type": edge_type,
        "length": edge.Length(),
    }

    if edge_type == "CIRCLE":
        center = edge.Center()
        radius = edge.radius()
        edge_detail.update(
            {
                "radius": radius,
                "diameter": radius * 2.0,
                "center": {
                    "x": get_coordinate(center, "x"),
                    "y": get_coordinate(center, "y"),
                    "z": get_coordinate(center, "z"),
                },
            }
        )

    return edge_detail


class ShapeFeatureIndex:
    """
    Precomputed B-Rep topology index for O(1) face adjacency and vertex projection
    lookups across multi-face CAD assemblies.
    """

    def __init__(self, shape):
        self.shape = shape
        self.faces = shape.Faces()
        self.cylindrical_faces = []
        self.surface_counts = {"PLANE": 0, "CYLINDER": 0, "OTHER": 0}

        # Map OpenCascade TopoDS faces and edge -> incident faces in C++ once.
        self._face_map = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape.wrapped, TopAbs_FACE, self._face_map)

        self._edge_face_map = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(
            shape.wrapped, TopAbs_EDGE, TopAbs_FACE, self._edge_face_map
        )

        self._face_records = {}
        self._edge_details_cache = {}
        self.cone_circle_counts = {}

        for face in self.faces:
            fid = self._face_map.FindIndex(face.wrapped)
            geom_type = face.geomType()
            if geom_type == "PLANE":
                self.surface_counts["PLANE"] += 1
            elif geom_type == "CYLINDER":
                self.surface_counts["CYLINDER"] += 1
                self.cylindrical_faces.append(face)
            else:
                self.surface_counts["OTHER"] += 1

            face_edges = face.Edges()
            self._face_records[fid] = {
                "surface_type": geom_type,
                "area": face.Area(),
                "edge_count": len(face_edges),
            }
            if geom_type == "CONE":
                self.cone_circle_counts[fid] = sum(
                    1 for edge in face_edges if edge.geomType() == "CIRCLE"
                )

        # Deduplicate vertex coordinates once instead of re-traversing shape.Vertices()
        # per cylinder (turns O(C * V) OpenCascade bindings overhead into a single pass).
        seen_coords = set()
        vertex_coords = []
        for vertex in shape.Vertices():
            pt = vertex.Center()
            coord = (float(pt.x), float(pt.y), float(pt.z))
            if coord not in seen_coords:
                seen_coords.add(coord)
                vertex_coords.append(coord)
        self.vertex_coords = vertex_coords

    def get_face_id(self, face):
        """Return 1-based OpenCascade face map index for a CadQuery Face."""

        return self._face_map.FindIndex(face.wrapped)

    def get_edge_detail(self, edge):
        """Return cached geometric description dictionary for an edge."""

        eidx = self._edge_face_map.FindIndex(edge.wrapped)
        if eidx > 0 and eidx in self._edge_details_cache:
            return self._edge_details_cache[eidx]
        detail = _describe_edge(edge)
        if eidx > 0:
            self._edge_details_cache[eidx] = detail
        return detail

    def get_adjacent_faces_data(self, cylindrical_face):
        """
        Collect unique neighboring face records and shared edges for `cylindrical_face`
        using the precomputed edge-to-face incidence map.
        """

        cyl_fid = self.get_face_id(cylindrical_face)
        grouped = {}

        for edge in cylindrical_face.Edges():
            eidx = self._edge_face_map.FindIndex(edge.wrapped)
            if eidx <= 0:
                continue

            edge_detail = None
            incident_list = self._edge_face_map.FindFromIndex(eidx)
            for adj_topo in incident_list:
                adj_fid = self._face_map.FindIndex(adj_topo)
                if adj_fid <= 0 or adj_fid == cyl_fid:
                    continue
                if edge_detail is None:
                    edge_detail = self.get_edge_detail(edge)

                entry = grouped.get(adj_fid)
                if entry is None:
                    rec = self._face_records[adj_fid]
                    face_detail = {
                        "surface_type": rec["surface_type"],
                        "area": rec["area"],
                        "edge_count": rec["edge_count"],
                        "shared_edges": [edge_detail],
                        "classification": (
                            "planar_neighbor"
                            if rec["surface_type"] == "PLANE"
                            else "non_planar_neighbor"
                        ),
                    }
                    if rec["surface_type"] == "CONE":
                        face_detail["circle_count"] = self.cone_circle_counts.get(adj_fid, 0)
                    grouped[adj_fid] = face_detail
                else:
                    entry["shared_edges"].append(edge_detail)

        return list(grouped.values())


def get_cylinder_surface(face):
    """Extract a cylindrical surface, including trimmed surface wrappers."""

    surface = face._geomAdaptor()

    if hasattr(surface, "Radius") and hasattr(surface, "Axis"):
        return surface

    while hasattr(surface, "BasisSurface"):
        surface = surface.BasisSurface()

        if hasattr(surface, "Radius") and hasattr(surface, "Axis"):
            return surface

    if hasattr(surface, "Cylinder"):
        return surface.Cylinder()

    raise TypeError(
        f"Unable to extract cylindrical surface from {type(surface).__name__}"
    )


def get_cylinder_axis(face):
    """Extract cylinder axis origin and direction."""

    surface = get_cylinder_surface(face)
    axis = surface.Axis()

    return axis.Location(), axis.Direction()


def get_circular_boundaries(face, origin, direction):
    """Extract circular edges belonging to the cylindrical face."""

    boundaries = []

    for edge in face.Edges():
        if edge.geomType() != "CIRCLE":
            continue

        center = edge.Center()
        radius = edge.radius()

        boundaries.append(
            {
                "projection": project_point(center, origin, direction),
                "center": {
                    "x": get_coordinate(center, "x"),
                    "y": get_coordinate(center, "y"),
                    "z": get_coordinate(center, "z"),
                },
                "radius": radius,
                "diameter": radius * 2.0,
                "length": edge.Length(),
            }
        )

    boundaries.sort(key=lambda item: item["projection"])

    return boundaries


def get_shared_edges(face_a, face_b):
    """Find shared edges using OpenCascade edge identity."""

    shared = []

    for edge_a in face_a.Edges():
        for edge_b in face_b.Edges():
            if edge_a.wrapped.IsSame(edge_b.wrapped):
                shared.append(edge_a)
                break

    return shared


def analyze_local_adjacency(shape, cylindrical_face, shape_index=None):
    """Collect faces and edge evidence locally adjacent to a cylinder."""

    if shape_index is not None:
        adjacent_faces = shape_index.get_adjacent_faces_data(cylindrical_face)
    else:
        adjacent_faces = []
        for face in shape.Faces():
            if cylindrical_face.wrapped.IsSame(face.wrapped):
                continue

            shared_edges = get_shared_edges(cylindrical_face, face)
            if not shared_edges:
                continue

            edge_details = [_describe_edge(edge) for edge in shared_edges]
            face_detail = {
                "surface_type": face.geomType(),
                "area": face.Area(),
                "edge_count": len(face.Edges()),
                "shared_edges": edge_details,
                "classification": (
                    "planar_neighbor"
                    if face.geomType() == "PLANE"
                    else "non_planar_neighbor"
                ),
            }
            adjacent_faces.append(face_detail)

    planar_faces = [
        face for face in adjacent_faces
        if face["surface_type"] == "PLANE"
    ]

    circular_connections = sum(
        1
        for face in planar_faces
        for edge in face["shared_edges"]
        if edge["type"] == "CIRCLE"
    )

    return {
        "adjacent_faces": adjacent_faces,
        "planar_faces": planar_faces,
        "planar_face_count": len(planar_faces),
        "circular_connections": circular_connections,
    }


def is_circular_bottom_face(planar_face, cylinder_radius):
    """
    Check whether a planar neighbor is consistent with a cylindrical
    hole bottom using both face area and shared circular-edge radius.
    """

    expected_area = math.pi * cylinder_radius ** 2

    area_difference = abs(planar_face["area"] - expected_area)

    area_tolerance = max(
        AREA_ABSOLUTE_TOLERANCE,
        expected_area * AREA_RELATIVE_TOLERANCE,
    )

    if area_difference > area_tolerance:
        return False

    circular_edges = [
        edge for edge in planar_face["shared_edges"]
        if edge["type"] == "CIRCLE"
    ]

    if not circular_edges:
        return False

    return any(
        abs(edge["radius"] - cylinder_radius) <= RADIUS_TOLERANCE
        for edge in circular_edges
    )


def classify_from_local_evidence(
    orientation,
    adjacency,
    cylinder_radius,
):
    """
    Classify cylindrical features using local geometric evidence.

    This is a candidate classifier, not a general-purpose manufacturing
    feature recognition solution.
    """

    planar_faces = adjacency["planar_faces"]

    if "FORWARD" in orientation.upper():
        if len(planar_faces) >= 2:
            return "boss_candidate"

        return "external_cylindrical_candidate"

    if "REVERSED" in orientation.upper():
        bottom_face_matches = [
            face for face in planar_faces
            if is_circular_bottom_face(face, cylinder_radius)
        ]

        if bottom_face_matches:
            return "blind_hole_candidate"

        if len(planar_faces) >= 2:
            return "through_hole_candidate"

        if len(planar_faces) == 1:
            return "unclassified_cylindrical_feature"

        return "internal_cylindrical_candidate"

    return "unclassified_cylindrical_feature"


def analyze_axial_evidence(shape, cylindrical_face, origin, direction, shape_index=None):
    """
    Return axial extent diagnostics.

    Informational only; not used as the primary through/blind classification rule.
    """

    ox = get_coordinate(origin, "x")
    oy = get_coordinate(origin, "y")
    oz = get_coordinate(origin, "z")
    dx = get_coordinate(direction, "x")
    dy = get_coordinate(direction, "y")
    dz = get_coordinate(direction, "z")

    if shape_index is not None:
        coords = shape_index.vertex_coords
        solid_projections = [
            (px - ox) * dx + (py - oy) * dy + (pz - oz) * dz
            for px, py, pz in coords
        ]
    else:
        solid_projections = [
            project_point(vertex.Center(), origin, direction)
            for vertex in shape.Vertices()
        ]

    cylinder_projections = [
        project_point(vertex.Center(), origin, direction)
        for vertex in cylindrical_face.Vertices()
    ]

    if not solid_projections or not cylinder_projections:
        return None

    solid_min = min(solid_projections)
    solid_max = max(solid_projections)

    cylinder_min = min(cylinder_projections)
    cylinder_max = max(cylinder_projections)

    reaches_solid_min = abs(cylinder_min - solid_min) <= AXIAL_TOLERANCE
    reaches_solid_max = abs(cylinder_max - solid_max) <= AXIAL_TOLERANCE

    extends_beyond_solid = (
        cylinder_min < solid_min - AXIAL_TOLERANCE
        or cylinder_max > solid_max + AXIAL_TOLERANCE
    )

    return {
        "solid_min": solid_min,
        "solid_max": solid_max,
        "solid_length": solid_max - solid_min,
        "cylinder_min": cylinder_min,
        "cylinder_max": cylinder_max,
        "cylinder_length": cylinder_max - cylinder_min,
        "reaches_solid_min": reaches_solid_min,
        "reaches_solid_max": reaches_solid_max,
        "reaches_both_boundaries": reaches_solid_min and reaches_solid_max,
        "reaches_one_boundary": reaches_solid_min != reaches_solid_max,
        "extends_beyond_solid": extends_beyond_solid,
    }


def analyze_cylindrical_candidate(shape, face, shape_index=None):
    """Analyze one cylindrical face and return feature evidence."""

    surface = get_cylinder_surface(face)
    radius = surface.Radius()

    origin, direction = get_cylinder_axis(face)
    orientation = str(face.wrapped.Orientation())

    boundaries = get_circular_boundaries(face, origin, direction)
    axial_evidence = analyze_axial_evidence(
        shape, face, origin, direction, shape_index=shape_index
    )
    adjacency = analyze_local_adjacency(
        shape, face, shape_index=shape_index
    )

    classification = classify_from_local_evidence(
        orientation,
        adjacency,
        radius,
    )

    return {
        "orientation": orientation,
        "classification": classification,
        "radius": radius,
        "diameter": radius * 2.0,
        "axial_evidence": axial_evidence,
        "part_axis_min": (
            axial_evidence["solid_min"]
            if axial_evidence else 0.0
        ),
        "part_axis_max": (
            axial_evidence["solid_max"]
            if axial_evidence else 0.0
        ),
        "boundaries": boundaries,
        "adjacency": adjacency,
    }
