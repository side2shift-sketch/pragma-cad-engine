from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import cadquery as cq

from app.manufacturing.intelligence.engine import analyze_cad_intelligence


def build_mounting_bracket():
    """120x80x15 mm bracket with counterbore, chamfered hole, and filleted pocket."""

    part = (
        cq.Workplane("XY")
        .box(120, 80, 15)
        .faces(">Z")
        .workplane()
        .pushPoints([(-40, 0)])
        .cboreHole(6, 12, 5)
        .faces(">Z")
        .workplane()
        .pushPoints([(40, 0)])
        .hole(8)
        .edges(">Z and %CIRCLE")
        .chamfer(0.8)
    )
    # Add central shallow pocket with corner fillets
    pocket = (
        part.faces(">Z")
        .workplane()
        .rect(36, 30)
        .cutBlind(-5)
        .edges("|Z")
        .fillet(3.0)
    )
    return pocket.val()


def build_manifold_block():
    """90x70x45 mm manifold block with intersecting X/Z cross-holes and blind port."""

    base = (
        cq.Workplane("XY")
        .box(90, 70, 45)
        .faces(">Z")
        .workplane()
        .hole(10)
        .faces(">X")
        .workplane()
        .hole(8)
    )
    blind_port = cq.Workplane("XY").cylinder(14, 6).translate((25, 0, 15.5))
    return base.cut(blind_port).val()


def build_stepped_bushing():
    """Coaxial brass stepped bushing with OD steps and center through-bore."""

    return (
        cq.Workplane("XY")
        .cylinder(22, 15)
        .union(cq.Workplane("XY").cylinder(16, 10).translate((0, 0, 19)))
        .cut(cq.Workplane("XY").cylinder(50, 5))
        .val()
    )


def build_prototype_enclosure_plate():
    """80x60x12 mm prototype plate with boss, through-hole, and blind hole."""

    base = cq.Workplane("XY").box(80, 60, 12)
    through_hole = cq.Workplane("XY").cylinder(16, 4).translate((-22, 0, 0))
    blind_hole = cq.Workplane("XY").cylinder(6, 3).translate((0, 0, 3))
    boss = cq.Workplane("XY").cylinder(8, 7).translate((22, 0, 10))
    return base.cut(through_hole).cut(blind_hole).union(boss).val()


def build_oversized_fixture_plate():
    """300x240x20 mm fixture plate exceeding desktop 250x210x210 printer envelope."""

    base = cq.Workplane("XY").box(300, 240, 20)
    for x in (-110, 110):
        for y in (-85, 85):
            base = base.cut(cq.Workplane("XY").cylinder(24, 5).translate((x, y, 0)))
    return base.val()


def build_conical_drilled_flange():
    """110x110x16 mm stainless flange with center bore and conical-tip blind holes."""

    block = cq.Workplane("XY").box(110, 110, 16)
    center_hole = cq.Workplane("XY").cylinder(20, 15)
    part = block.cut(center_hole).val()

    for x, y in ((-35, 0), (35, 0)):
        cone = cq.Solid.makeCone(0.0, 4.0, 2.3).translate((x, y, 0.7))
        cyl = cq.Solid.makeCylinder(4.0, 6.0).translate((x, y, 3.0))
        part = part.cut(cyl).cut(cone)
    return part


BENCHMARK_CASES: list[dict[str, Any]] = [
    {
        "name": "mounting_bracket_alu",
        "builder": build_mounting_bracket,
        "material": "aluminum_6061",
        "quantity": 10,
        "application_intent": "end_use",
        "shop_profile": "standard_workshop",
    },
    {
        "name": "manifold_block_steel",
        "builder": build_manifold_block,
        "material": "mild_steel",
        "quantity": 5,
        "application_intent": "end_use",
        "shop_profile": "standard_workshop",
    },
    {
        "name": "stepped_bushing_brass",
        "builder": build_stepped_bushing,
        "material": "brass_360",
        "quantity": 25,
        "application_intent": "end_use",
        "shop_profile": "production_job_shop",
    },
    {
        "name": "prototype_enclosure_plate",
        "builder": build_prototype_enclosure_plate,
        "material": "acetal_pom",
        "quantity": 1,
        "application_intent": "prototype",
        "shop_profile": "prototype_lab",
    },
    {
        "name": "oversized_fixture_plate",
        "builder": build_oversized_fixture_plate,
        "material": "acetal_pom",
        "quantity": 2,
        "application_intent": "prototype",
        "shop_profile": "standard_workshop",
    },
    {
        "name": "conical_drilled_flange",
        "builder": build_conical_drilled_flange,
        "material": "stainless_steel_304",
        "quantity": 15,
        "application_intent": "end_use",
        "shop_profile": "production_job_shop",
    },
]


def run_benchmark_suite(output_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Export realistic CAD benchmarks to STEP and run end-to-end intelligence."""

    results = []
    if output_dir is None:
        temp_ctx = TemporaryDirectory(prefix="pragma_benchmarks_")
        work_dir = Path(temp_ctx.name)
    else:
        temp_ctx = None
        work_dir = Path(output_dir)
        work_dir.mkdir(parents=True, exist_ok=True)

    try:
        for case in BENCHMARK_CASES:
            step_path = work_dir / f"{case['name']}.step"
            shape = case["builder"]()
            cq.exporters.export(shape, str(step_path))

            intel = analyze_cad_intelligence(
                step_path,
                material=case["material"],
                quantity=case["quantity"],
                application_intent=case["application_intent"],
                shop_profile=case["shop_profile"],
            )
            results.append({"case": case["name"], "result": intel})
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()

    return results


if __name__ == "__main__":
    print("PRAGMA REALISTIC CAD VALIDATION BENCHMARK")
    print("=" * 72)
    for item in run_benchmark_suite():
        r = item["result"]
        cnc_proc = r["comparison"]["processes"][1]["summary"]
        prt_proc = r["comparison"]["processes"][0]["summary"]
        print(
            f"{item['case']:<28} "
            f"rec={r['recommendation']['process']:<14} "
            f"conf={r['recommendation']['confidence']:<6} "
            f"cnc=INR {cnc_proc.get('unit_selling_price', 'N/A'):>7} "
            f"3dp={'INR ' + str(prt_proc['unit_selling_price']) if prt_proc['available'] else 'N/A':>10}"
        )
