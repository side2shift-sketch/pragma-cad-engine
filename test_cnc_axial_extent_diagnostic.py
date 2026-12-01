
import cadquery as cq


def get_coordinate(obj, axis):
    """
    Compatible with CadQuery vectors and OpenCascade objects.
    Supports lowercase attributes and uppercase methods.
    """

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


def inspect_axial_extent(shape, cylindrical_face):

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

    print("\nAXIAL EXTENT DIAGNOSTIC")
    print("=" * 50)

    print("Solid axial extent:")
    print(f"  Min: {solid_min:.4f}")
    print(f"  Max: {solid_max:.4f}")
    print(f"  Length: {solid_max - solid_min:.4f} mm")

    print("\nCylinder axial extent:")
    print(f"  Min: {cylinder_min:.4f}")
    print(f"  Max: {cylinder_max:.4f}")
    print(f"  Length: {cylinder_max - cylinder_min:.4f} mm")


if __name__ == "__main__":

    part = create_blind_hole_part()

    cylindrical_faces = [
        face for face in part.Faces()
        if face.geomType() == "CYLINDER"
    ]

    if len(cylindrical_faces) != 1:
        raise RuntimeError(
            f"Expected 1 cylindrical face, found {len(cylindrical_faces)}"
        )

    inspect_axial_extent(part, cylindrical_faces[0])
