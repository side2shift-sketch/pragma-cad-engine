
import cadquery as cq


def get_coordinate(obj, axis):
    lower = axis.lower()
    upper = axis.upper()

    if hasattr(obj, lower):
        value = getattr(obj, lower)
        return value() if callable(value) else value

    if hasattr(obj, upper):
        value = getattr(obj, upper)
        return value() if callable(value) else value

    raise AttributeError(f"Cannot read coordinate {axis} from {obj}")


def dot(point, origin, direction):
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


def create_blind_hole_part():
    base = cq.Workplane("XY").box(12, 12, 10)

    blind_hole = (
        cq.Workplane("XY")
        .cylinder(4, 4.5)
        .translate((0, 0, 3))
    )

    return base.cut(blind_hole).val()


def create_through_hole_part():
    base = cq.Workplane("XY").box(12, 12, 10)

    through_hole = (
        cq.Workplane("XY")
        .cylinder(10, 4.5)
    )

    return base.cut(through_hole).val()


def measure_axial_extent(shape, cylindrical_face):
    cylinder = cylindrical_face._geomAdaptor().Cylinder()

    axis = cylinder.Axis()
    origin = axis.Location()
    direction = axis.Direction()

    solid_projections = [
        dot(vertex.Center(), origin, direction)
        for vertex in shape.Vertices()
    ]

    cylinder_projections = [
        dot(vertex.Center(), origin, direction)
        for vertex in cylindrical_face.Vertices()
    ]

    solid_min = min(solid_projections)
    solid_max = max(solid_projections)

    cylinder_min = min(cylinder_projections)
    cylinder_max = max(cylinder_projections)

    return {
        "solid_min": solid_min,
        "solid_max": solid_max,
        "solid_length": solid_max - solid_min,
        "cylinder_min": cylinder_min,
        "cylinder_max": cylinder_max,
        "cylinder_length": cylinder_max - cylinder_min,
    }


def inspect_part(name, shape):
    cylindrical_faces = [
        face for face in shape.Faces()
        if face.geomType() == "CYLINDER"
    ]

    if len(cylindrical_faces) != 1:
        raise RuntimeError(
            f"{name}: Expected 1 cylindrical face, "
            f"found {len(cylindrical_faces)}"
        )

    result = measure_axial_extent(shape, cylindrical_faces[0])

    print(f"\n{name.upper()}")
    print("=" * 50)
    print(f"Solid axial length:     {result['solid_length']:.4f} mm")
    print(f"Cylinder axial length:  {result['cylinder_length']:.4f} mm")
    print(
        f"Cylinder range:         "
        f"{result['cylinder_min']:.4f} to "
        f"{result['cylinder_max']:.4f}"
    )

    return result


if __name__ == "__main__":
    blind_part = create_blind_hole_part()
    through_part = create_through_hole_part()

    blind_result = inspect_part("Blind Hole", blind_part)
    through_result = inspect_part("Through Hole", through_part)

    print("\nCOMPARISON")
    print("=" * 50)

    print(
        f"Blind hole cylinder length:   "
        f"{blind_result['cylinder_length']:.4f} mm"
    )

    print(
        f"Through hole cylinder length: "
        f"{through_result['cylinder_length']:.4f} mm"
    )

    print("\nDiagnostic complete. No classifier changes were made.")
