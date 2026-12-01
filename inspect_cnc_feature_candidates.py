
import cadquery as cq

TOLERANCE = 0.01


def get_coordinate(obj, axis):
    """
    Supports both CadQuery Vector (x/y/z)
    and OpenCascade gp_Pnt/gp_Dir (X/Y/Z).
    """
    lower_name = axis.lower()
    upper_name = axis.upper()

    if hasattr(obj, lower_name):
        return getattr(obj, lower_name)

    return getattr(obj, upper_name)()


def project_point(point, origin, direction):
    """Project a point onto a cylinder's axis."""

    px = get_coordinate(point, "x")
    py = get_coordinate(point, "y")
    pz = get_coordinate(point, "z")

    ox = get_coordinate(origin, "x")
    oy = get_coordinate(origin, "y")
    oz = get_coordinate(origin, "z")

    dx = get_coordinate(direction, "x")
    dy = get_coordinate(direction, "y")
    dz = get_coordinate(direction, "z")

    return (
        (px - ox) * dx
        + (py - oy) * dy
        + (pz - oz) * dz
    )


def analyze_cylindrical_candidate(shape, face):

    surface = face._geomAdaptor()
    axis = surface.Axis()

    axis_origin = axis.Location()
    axis_direction = axis.Direction()

    # Project every solid vertex onto the cylinder axis.
    vertex_projections = [
        project_point(vertex.Center(), axis_origin, axis_direction)
        for vertex in shape.Vertices()
    ]

    part_min = min(vertex_projections)
    part_max = max(vertex_projections)

    # Collect circular boundaries of this cylindrical face.
    boundaries = []

    for edge in face.Edges():

        if edge.geomType() != "CIRCLE":
            continue

        center = edge.Center()
        projection = project_point(
            center,
            axis_origin,
            axis_direction
        )

        radius = edge.radius()

        boundaries.append({
            "projection": projection,
            "center": {
                "x": get_coordinate(center, "x"),
                "y": get_coordinate(center, "y"),
                "z": get_coordinate(center, "z"),
            },
            "radius": radius,
            "length": edge.Length(),
        })

    boundaries.sort(key=lambda item: item["projection"])

    orientation = str(face.wrapped.Orientation())

    boundary_positions = [
        boundary["projection"]
        for boundary in boundaries
    ]

    touches_min = [
        abs(position - part_min) <= TOLERANCE
        for position in boundary_positions
    ]

    touches_max = [
        abs(position - part_max) <= TOLERANCE
        for position in boundary_positions
    ]

    classification = "unclassified_cylindrical_feature"

    if len(boundaries) == 2:

        if orientation.endswith("REVERSED"):

            # Internal cylindrical surface candidate.
            if (
                (touches_min[0] and touches_max[1])
                or (touches_max[0] and touches_min[1])
            ):
                classification = "through_hole_candidate"

            elif any(touches_min) or any(touches_max):
                classification = "blind_hole_candidate"

            else:
                classification = "internal_cylindrical_candidate"

        elif orientation.endswith("FORWARD"):

            if any(touches_min) or any(touches_max):
                classification = "boss_candidate"

            else:
                classification = "external_cylindrical_candidate"

    return {
        "orientation": orientation,
        "classification": classification,
        "part_axis_min": part_min,
        "part_axis_max": part_max,
        "boundaries": boundaries,
    }


def inspect_model(name, shape):

    print("\n" + "=" * 75)
    print(f"MODEL: {name}")
    print("=" * 75)

    for face_index, face in enumerate(shape.Faces()):

        if face.geomType() != "CYLINDER":
            continue

        result = analyze_cylindrical_candidate(shape, face)

        print(f"\nCylinder Face #{face_index}")
        print(f"Orientation: {result['orientation']}")
        print(f"Classification: {result['classification']}")

        print(
            f"Part axis range: "
            f"{result['part_axis_min']:.3f} to "
            f"{result['part_axis_max']:.3f}"
        )

        for boundary_index, boundary in enumerate(
            result["boundaries"],
            start=1
        ):

            print(f"\nBoundary #{boundary_index}")
            print(
                f"  Axis position: "
                f"{boundary['projection']:.3f}"
            )
            print(
                f"  Center: "
                f"{boundary['center']}"
            )
            print(
                f"  Radius: "
                f"{boundary['radius']:.3f} mm"
            )
            print(
                f"  Length: "
                f"{boundary['length']:.3f} mm"
            )


def create_test_models():

    # THROUGH-HOLE
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(12, 4)
    through_hole = block.cut(hole).val()

    # BLIND-HOLE
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = (
        cq.Workplane("XY")
        .cylinder(6, 4)
        .translate((0, 0, 2))
    )
    blind_hole = block.cut(hole).val()

    # BOSS
    block = cq.Workplane("XY").box(40, 30, 10)
    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((0, 0, 9))
    )
    boss_model = block.union(boss).val()

    return [
        ("Through-hole", through_hole),
        ("Blind-hole", blind_hole),
        ("Boss", boss_model),
    ]


if __name__ == "__main__":

    for name, model in create_test_models():
        inspect_model(name, model)
