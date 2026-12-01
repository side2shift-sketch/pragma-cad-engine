
import cadquery as cq


def find_shared_edges(face_a, face_b):
    """Count topological edges shared by two faces."""

    edges_a = face_a.Edges()
    edges_b = face_b.Edges()

    shared = []

    for edge_a in edges_a:
        for edge_b in edges_b:
            if edge_a.wrapped.IsSame(edge_b.wrapped):
                shared.append(edge_a)
                break

    return shared


def inspect_cylindrical_adjacency(shape, model_name):
    """Inspect neighboring faces of cylindrical surfaces."""

    faces = shape.Faces()

    print("\n" + "=" * 70)
    print(f"MODEL: {model_name}")
    print("=" * 70)

    print(f"Total faces: {len(faces)}")

    cylinder_index = 0

    for face_index, face in enumerate(faces):

        if face.geomType() != "CYLINDER":
            continue

        cylinder_index += 1

        surface = face._geomAdaptor()
        radius = surface.Radius()

        u_min, u_max, v_min, v_max = face.uvBounds()

        print(f"\nCYLINDRICAL FACE #{cylinder_index}")
        print(f"Face index: {face_index}")
        print(f"Radius: {radius:.3f} mm")
        print(f"Diameter: {radius * 2:.3f} mm")
        print(f"Axial length: {abs(v_max - v_min):.3f} mm")
        print(f"Orientation: {face.wrapped.Orientation()}")
        print(f"Face edge count: {len(face.Edges())}")

        print("\nAdjacent faces:")

        neighbors_found = 0

        for other_index, other_face in enumerate(faces):

            if face_index == other_index:
                continue

            shared_edges = find_shared_edges(face, other_face)

            if not shared_edges:
                continue

            neighbors_found += 1

            print(
                f"  Face {other_index}: "
                f"type={other_face.geomType()}, "
                f"shared_edges={len(shared_edges)}, "
                f"neighbor_edges={len(other_face.Edges())}"
            )

        if neighbors_found == 0:
            print("  No adjacent faces found.")

    if cylinder_index == 0:
        print("No cylindrical faces found.")


def create_models():

    # -------------------------------------------------
    # MODEL 1: THROUGH-HOLE
    # -------------------------------------------------

    block_1 = cq.Workplane("XY").box(40, 30, 10)

    through_hole = cq.Workplane("XY").cylinder(12, 4)

    through_hole_part = block_1.cut(through_hole).val()

    # -------------------------------------------------
    # MODEL 2: BLIND-HOLE CANDIDATE
    # -------------------------------------------------

    block_2 = cq.Workplane("XY").box(40, 30, 10)

    blind_hole = (
        cq.Workplane("XY")
        .cylinder(6, 4)
        .translate((0, 0, 2))
    )

    blind_hole_part = block_2.cut(blind_hole).val()

    # -------------------------------------------------
    # MODEL 3: EXTERNAL BOSS
    # -------------------------------------------------

    block_3 = cq.Workplane("XY").box(40, 30, 10)

    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((0, 0, 9))
    )

    boss_part = block_3.union(boss).val()

    return [
        ("Through-hole", through_hole_part),
        ("Blind-hole candidate", blind_hole_part),
        ("External boss", boss_part),
    ]


if __name__ == "__main__":

    models = create_models()

    for model_name, shape in models:
        inspect_cylindrical_adjacency(shape, model_name)
