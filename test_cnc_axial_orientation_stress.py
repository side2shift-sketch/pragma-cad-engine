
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
    return (
        (get_coordinate(point, "x") - get_coordinate(origin, "x"))
        * get_coordinate(direction, "x")
        + (get_coordinate(point, "y") - get_coordinate(origin, "y"))
        * get_coordinate(direction, "y")
        + (get_coordinate(point, "z") - get_coordinate(origin, "z"))
        * get_coordinate(direction, "z")
    )


def get_basis_cylinder(face):
    """
    Extract the underlying cylinder from a cylindrical face.

    Some OCP surfaces may be rectangular-trimmed wrappers.
    Unwrap BasisSurface() until the underlying cylinder is accessible.
    """

    surface = face._geomAdaptor()

    # Unwrap trimmed surfaces where necessary
    while hasattr(surface, "BasisSurface"):
        surface = surface.BasisSurface()

    if not hasattr(surface, "Cylinder"):
        raise TypeError(
            f"Underlying surface is not a cylinder: {type(surface).__name__}"
        )

    return surface.Cylinder()


def orient_cylinder(axis):
    if axis == "Z":
        return cq.Workplane("XY")

    if axis == "X":
        return cq.Workplane("XY").rotate(
            (0, 0, 0), (0, 1, 0), 90
        )

    if axis == "Y":
        return cq.Workplane("XY").rotate(
            (0, 0, 0), (1, 0, 0), -90
        )

    raise ValueError(f"Unsupported axis: {axis}")


def axis_vector(axis):
    vectors = {
        "X": (1, 0, 0),
        "Y": (0, 1, 0),
        "Z": (0, 0, 1),
    }
    return vectors[axis]


def create_blind_hole_part(axis):
    base = cq.Workplane("XY").box(12, 12, 10)

    direction = axis_vector(axis)
    cylinder = orient_cylinder(axis).cylinder(4, 4.5)

    blind_hole = cylinder.translate(
        (
            direction[0] * 3,
            direction[1] * 3,
            direction[2] * 3,
        )
    )

    return base.cut(blind_hole).val()


def create_through_hole_part(axis):
    base = cq.Workplane("XY").box(12, 12, 10)

    through_hole = orient_cylinder(axis).cylinder(10, 4.5)

    return base.cut(through_hole).val()


def measure_axial_extent(shape, cylindrical_face):
    cylinder = get_basis_cylinder(cylindrical_face)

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
        "solid_length": solid_max - solid_min,
        "cylinder_length": cylinder_max - cylinder_min,
        "cylinder_min": cylinder_min,
        "cylinder_max": cylinder_max,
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

    return measure_axial_extent(shape, cylindrical_faces[0])


def run_orientation_test(axis):
    print(f"\n{'=' * 55}")
    print(f"AXIS: {axis}")
    print("=" * 55)

    blind_part = create_blind_hole_part(axis)
    through_part = create_through_hole_part(axis)

    blind_result = inspect_part(f"Blind {axis}", blind_part)
    through_result = inspect_part(f"Through {axis}", through_part)

    print("\nBlind hole:")
    print(f"  Solid extent:   {blind_result['solid_length']:.4f} mm")
    print(f"  Cylinder extent: {blind_result['cylinder_length']:.4f} mm")

    print("\nThrough-hole:")
    print(f"  Solid extent:   {through_result['solid_length']:.4f} mm")
    print(f"  Cylinder extent: {through_result['cylinder_length']:.4f} mm")

    assert abs(blind_result["cylinder_length"] - 4.0) < 0.01, (
        f"{axis}: Blind-hole extent is incorrect"
    )

    assert abs(through_result["cylinder_length"] - 10.0) < 0.01, (
        f"{axis}: Through-hole extent is incorrect"
    )

    print(f"\n{axis}-axis test: PASSED")


if __name__ == "__main__":
    for axis in ("Z", "X", "Y"):
        run_orientation_test(axis)

    print("\nALL AXIAL ORIENTATION TESTS PASSED")
