
import pytest
import cadquery as cq

from cnc_feature_recognition import analyze_cylindrical_candidate


def create_through_hole():
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(12, 4)
    return block.cut(hole).val()


def create_blind_hole():
    block = cq.Workplane("XY").box(40, 30, 10)

    hole = (
        cq.Workplane("XY")
        .cylinder(6, 4)
        .translate((0, 0, 2))
    )

    return block.cut(hole).val()


def create_boss():
    block = cq.Workplane("XY").box(40, 30, 10)

    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((0, 0, 9))
    )

    return block.union(boss).val()


def create_offset_through_hole():
    block = cq.Workplane("XY").box(40, 30, 10)

    hole = (
        cq.Workplane("XY")
        .cylinder(12, 4)
        .translate((7, 5, 0))
    )

    return block.cut(hole).val()


def create_offset_blind_hole():
    block = cq.Workplane("XY").box(40, 30, 10)

    hole = (
        cq.Workplane("XY")
        .cylinder(6, 4)
        .translate((7, 5, 2))
    )

    return block.cut(hole).val()


def create_offset_boss():
    block = cq.Workplane("XY").box(40, 30, 10)

    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((8, -5, 9))
    )

    return block.union(boss).val()


def create_rotated_through_hole():
    shape = create_through_hole()
    return shape.rotate((0, 0, 0), (0, 1, 0), 90)


def create_rotated_blind_hole():
    shape = create_blind_hole()
    return shape.rotate((0, 0, 0), (1, 0, 0), 90)


def create_rotated_boss():
    shape = create_boss()
    return shape.rotate((0, 0, 0), (0, 1, 0), 90)


TEST_CASES = [
    (
        "basic through-hole",
        create_through_hole,
        "through_hole_candidate",
    ),
    (
        "basic blind-hole",
        create_blind_hole,
        "blind_hole_candidate",
    ),
    (
        "basic boss",
        create_boss,
        "boss_candidate",
    ),
    (
        "offset through-hole",
        create_offset_through_hole,
        "through_hole_candidate",
    ),
    (
        "offset blind-hole",
        create_offset_blind_hole,
        "blind_hole_candidate",
    ),
    (
        "offset boss",
        create_offset_boss,
        "boss_candidate",
    ),
    (
        "rotated through-hole",
        create_rotated_through_hole,
        "through_hole_candidate",
    ),
    (
        "rotated blind-hole",
        create_rotated_blind_hole,
        "blind_hole_candidate",
    ),
    (
        "rotated boss",
        create_rotated_boss,
        "boss_candidate",
    ),
]


@pytest.mark.parametrize(
    "model_name,model_factory,expected_classification",
    TEST_CASES,
    ids=[case[0] for case in TEST_CASES],
)
def test_cylindrical_feature_classification(
    model_name,
    model_factory,
    expected_classification,
):

    shape = model_factory()

    cylindrical_faces = [
        face for face in shape.Faces()
        if face.geomType() == "CYLINDER"
    ]

    assert cylindrical_faces, (
        f"{model_name}: no cylindrical face detected"
    )

    results = [
        analyze_cylindrical_candidate(shape, face)
        for face in cylindrical_faces
    ]

    classifications = [
        result["classification"]
        for result in results
    ]

    assert expected_classification in classifications, (
        f"{model_name}: expected {expected_classification}, "
        f"got {classifications}"
    )

    matching_results = [
        result for result in results
        if result["classification"] == expected_classification
    ]

    assert matching_results

    # Confirm the candidate contains two circular boundaries.
    for result in matching_results:
        assert len(result["boundaries"]) == 2

        # Confirm the circular boundaries are geometrically valid.
        for boundary in result["boundaries"]:
            assert boundary["radius"] > 0
            assert boundary["diameter"] > 0
            assert boundary["length"] > 0
