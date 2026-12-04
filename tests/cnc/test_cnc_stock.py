import json
import math
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from app.manufacturing.cnc import cost as cnc_cost_mod
from app.manufacturing.cnc.cost import (
    estimate_cnc_cost,
    estimate_cnc_cost_from_shape,
)
from app.manufacturing.cnc.engine import run_cnc_pipeline
from app.manufacturing.cnc.stock import (
    calculate_stock_volume_cm3,
    resolve_stock_model,
    validate_stock_compatibility,
    validate_stock_spec,
)
from app.manufacturing.cnc.timing import estimate_cnc_time_from_shape
from main import app
from tests.conftest import TEST_STEP


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    configure_platform_services(app, db_path=tmp_path / "cnc_stock_test.db")
    yield
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


client = TestClient(app)


# ==================== 1. STOCK GEOMETRY & VALIDATION ====================


def test_all_five_stock_volume_formulas_in_cm3():
    rect_v = calculate_stock_volume_cm3(
        "rectangular_bar", {"length_mm": 100.0, "width_mm": 50.0, "height_mm": 20.0}
    )
    assert math.isclose(rect_v, 100.0, rel_tol=1e-6)

    round_v = calculate_stock_volume_cm3(
        "round_bar", {"diameter_mm": 40.0, "length_mm": 100.0}
    )
    expected_round = (math.pi * (20.0 ** 2) * 100.0) / 1000.0
    assert math.isclose(round_v, expected_round, abs_tol=0.01)

    plate_v = calculate_stock_volume_cm3(
        "plate", {"length_mm": 200.0, "width_mm": 100.0, "thickness_mm": 12.0}
    )
    assert math.isclose(plate_v, 240.0, rel_tol=1e-6)

    square_v = calculate_stock_volume_cm3(
        "square_bar", {"side_mm": 30.0, "length_mm": 100.0}
    )
    assert math.isclose(square_v, 90.0, rel_tol=1e-6)

    custom_v = calculate_stock_volume_cm3(
        "custom_rectangular", {"length_mm": 80.0, "width_mm": 60.0, "height_mm": 25.0}
    )
    assert math.isclose(custom_v, 120.0, rel_tol=1e-6)


@pytest.mark.parametrize(
    ("stock_type", "dims"),
    [
        ("hexagon_bar", {"length_mm": 100}),
        ("", {}),
        ("round_bar", None),
        ("round_bar", {"diameter_mm": 40}),  # missing length_mm
        ("plate", {"length_mm": 100, "width_mm": 50, "height_mm": 10}),  # wrong key height_mm
        ("rectangular_bar", {"length_mm": 0, "width_mm": 40, "height_mm": 10}),
        ("rectangular_bar", {"length_mm": -10, "width_mm": 40, "height_mm": 10}),
        ("round_bar", {"diameter_mm": True, "length_mm": 50}),
        ("square_bar", {"side_mm": float("nan"), "length_mm": 50}),
        ("square_bar", {"side_mm": float("inf"), "length_mm": 50}),
        ("automatic", {"length_mm": 50}),
        (None, {"length_mm": 50}),
    ],
)
def test_validate_stock_spec_rejects_invalid_inputs(stock_type, dims):
    with pytest.raises(ValueError):
        validate_stock_spec(stock_type, dims)


# ==================== 2. CAD GEOMETRY COMPATIBILITY ====================


def test_stock_compatibility_fits_reorientation_and_rejects_undersized():
    # Exact fit natively
    fits, orient, _ = validate_stock_compatibility(
        stock_type="rectangular_bar",
        stock_dimensions_mm={"length_mm": 70.0, "width_mm": 50.0, "height_mm": 15.0},
        stock_volume_cm3=52.5,
        part_dimensions_mm={"x": 60.0, "y": 40.0, "z": 12.0},
        part_volume_cm3=25.0,
    )
    assert fits is True
    assert orient == "direct_axis_aligned"

    # Fits only with 90-degree reorientation — original dims not mutated
    orig = {"length_mm": 50.0, "width_mm": 70.0, "height_mm": 15.0}
    fits_rot, orient_rot, _ = validate_stock_compatibility(
        stock_type="rectangular_bar",
        stock_dimensions_mm=orig,
        stock_volume_cm3=52.5,
        part_dimensions_mm={"x": 60.0, "y": 40.0, "z": 12.0},
        part_volume_cm3=25.0,
    )
    assert fits_rot is True
    assert orient_rot == "orthogonal_90deg_reorientation_required"
    assert orig == {"length_mm": 50.0, "width_mm": 70.0, "height_mm": 15.0}

    # Too small blank is rejected
    with pytest.raises(ValueError, match="exceeds selected stock blank"):
        validate_stock_compatibility(
            stock_type="rectangular_bar",
            stock_dimensions_mm={"length_mm": 55.0, "width_mm": 50.0, "height_mm": 15.0},
            stock_volume_cm3=41.25,
            part_dimensions_mm={"x": 60.0, "y": 40.0, "z": 12.0},
            part_volume_cm3=25.0,
        )


def test_round_bar_fit_distinguishes_coaxial_shaft_from_prismatic_diagonal():
    # Coaxial turned OD=20, L=50 fits in OD=24, L=54 round bar
    fits_coax, orient_coax, _ = validate_stock_compatibility(
        stock_type="round_bar",
        stock_dimensions_mm={"diameter_mm": 24.0, "length_mm": 54.0},
        stock_volume_cm3=calculate_stock_volume_cm3(
            "round_bar", {"diameter_mm": 24.0, "length_mm": 54.0}
        ),
        part_dimensions_mm={"x": 20.0, "y": 20.0, "z": 50.0},
        part_volume_cm3=14.0,
        is_coaxial_part=True,
    )
    assert fits_coax is True
    assert "round_bar" in orient_coax

    # Prismatic 20x20x50 block has cross-section diagonal ~28.28mm -> Ø24 bar must reject!
    with pytest.raises(ValueError, match="round bar"):
        validate_stock_compatibility(
            stock_type="round_bar",
            stock_dimensions_mm={"diameter_mm": 24.0, "length_mm": 54.0},
            stock_volume_cm3=calculate_stock_volume_cm3(
                "round_bar", {"diameter_mm": 24.0, "length_mm": 54.0}
            ),
            part_dimensions_mm={"x": 20.0, "y": 20.0, "z": 50.0},
            part_volume_cm3=19.0,
            is_coaxial_part=False,
        )


def test_utilization_waste_and_automatic_coaxial_round_bar():
    shaft = (
        cq.Workplane("XY")
        .cylinder(40, 10)  # OD=20, L=40
        .union(cq.Workplane("XY").cylinder(20, 6).translate((0, 0, 30)))
        .val()
    )
    result = estimate_cnc_cost_from_shape(
        shaft,
        material="aluminum_6061",
        stock_type="automatic",
    )
    sa = result["stock_analysis"]
    # Step cylindrical solid rotated/aligned is coaxial -> automatic picks round_bar or safe blank
    assert sa["validation_status"] == "valid"
    assert sa["stock_volume_cm3"] > sa["finished_part_volume_cm3"] > 0
    assert math.isclose(
        sa["material_utilization_percent"] + sa["theoretical_waste_percent"],
        100.0,
        abs_tol=0.1,
    )
    assert math.isclose(
        sa["theoretical_waste_volume_cm3"],
        sa["stock_volume_cm3"] - sa["finished_part_volume_cm3"],
        abs_tol=0.05,
    )


# ==================== 3. MATERIAL WEIGHT & COST ====================


def test_material_weight_cost_densities_zero_price_and_no_double_counting():
    part = cq.Workplane("XY").box(50, 40, 10).val()
    time_res = estimate_cnc_time_from_shape(part, material="aluminum_6061")

    # Explicit 100 cm^3 billet in Aluminum (2.7 g/cm^3 -> 0.27 kg) vs Brass (8.5 g/cm^3 -> 0.85 kg)
    alu_res = estimate_cnc_cost_from_shape(
        part,
        material="aluminum_6061",
        stock_type="rectangular_bar",
        stock_dimensions={"length_mm": 100.0, "width_mm": 50.0, "height_mm": 20.0},
    )
    brass_res = estimate_cnc_cost_from_shape(
        part,
        material="brass_360",
        stock_type="rectangular_bar",
        stock_dimensions={"length_mm": 100.0, "width_mm": 50.0, "height_mm": 20.0},
    )
    assert math.isclose(alu_res["stock_analysis"]["stock_weight_kg"], 0.27, abs_tol=0.001)
    assert math.isclose(alu_res["cost_breakdown"]["material_cost"], 0.27 * 450.0, abs_tol=0.05)
    assert math.isclose(brass_res["stock_analysis"]["stock_weight_kg"], 0.85, abs_tol=0.001)
    assert math.isclose(brass_res["cost_breakdown"]["material_cost"], 0.85 * 750.0, abs_tol=0.05)
    assert alu_res["stock_analysis"]["material_density_source"] == "pragma_material_preset"
    assert alu_res["stock_analysis"]["material_price_source"] == "pragma_default_preset"

    # Zero material price override
    zero_price = estimate_cnc_cost_from_shape(
        part,
        material="aluminum_6061",
        cost_settings={"material_price_per_kg": 0.0},
        stock_type="square_bar",
        stock_dimensions={"side_mm": 60.0, "length_mm": 60.0},
    )
    assert zero_price["cost_breakdown"]["material_cost"] == 0.0
    assert zero_price["stock_analysis"]["material_price_source"] == "client_configured"

    # Verify no double-counting in base_cost
    cb = zero_price["cost_breakdown"]
    assert math.isclose(
        cb["base_cost"],
        cb["material_cost"]
        + cb["machine_cost"]
        + cb["setup_cost_per_part"]
        + cb["electricity_cost"]
        + cb["tooling_cost_per_part"]
        + cb["labor_cost"]
        + cb["additional_process_cost_per_part"],
        abs_tol=0.05,
    )

    # Machine & setup cost depend on timing, NOT raw stock volume selection
    bigger_billet = estimate_cnc_cost_from_shape(
        part,
        material="aluminum_6061",
        stock_type="rectangular_bar",
        stock_dimensions={"length_mm": 200.0, "width_mm": 100.0, "height_mm": 50.0},
    )
    assert bigger_billet["cost_breakdown"]["machine_cost"] == alu_res["cost_breakdown"]["machine_cost"]
    assert bigger_billet["cost_breakdown"]["material_cost"] > alu_res["cost_breakdown"]["material_cost"]

    # Missing density or missing price guard without inventing values
    saved_alu = dict(cnc_cost_mod.CNC_MATERIAL_RATES["aluminum_6061"])
    try:
        cnc_cost_mod.CNC_MATERIAL_RATES["aluminum_6061"] = {
            "label": "Aluminum 6061-T6",
            "density_g_per_cm3": None,
            "stock_price_per_kg_inr": 450.0,
        }
        with pytest.raises(ValueError, match="density"):
            estimate_cnc_cost(time_res)

        cnc_cost_mod.CNC_MATERIAL_RATES["aluminum_6061"] = {
            "label": "Aluminum 6061-T6",
            "density_g_per_cm3": 2.70,
            "stock_price_per_kg_inr": None,
        }
        with pytest.raises(ValueError, match="price per kg"):
            estimate_cnc_cost(time_res)
    finally:
        cnc_cost_mod.CNC_MATERIAL_RATES["aluminum_6061"] = saved_alu


# ==================== 4. API & MULTI-SOLID RESTRICTIONS ====================


def test_cnc_api_stock_models_override_and_backward_compat():
    caps = client.get("/api/v1/cnc/capabilities").json()
    assert set(caps["stock_types"]) == {
        "automatic",
        "rectangular_bar",
        "round_bar",
        "plate",
        "square_bar",
        "custom_rectangular",
    }

    step_bytes = TEST_STEP.read_bytes()

    # Legacy omitted stock preserves deterministic fallback cleanly labeled
    legacy_res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=1&mode=sync",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert legacy_res.status_code == 200
    legacy_payload = legacy_res.json()["result"]
    assert legacy_payload["stock_analysis"]["stock_type"] == "legacy_bounding_box"
    assert legacy_payload["stock_analysis"]["validation_status"] == "legacy_default_assumption"
    assert "stock_analysis_consistent" in legacy_payload["validation"]["checks_passed"]

    # Plate + price override via JSON query string
    plate_dims = json.dumps({"length_mm": 100.0, "width_mm": 60.0, "thickness_mm": 20.0})
    plate_res = client.post(
        f"/api/v1/cnc/analyses?material=aluminum_6061&quantity=2&stock_type=plate&stock_dimensions={plate_dims}&stock_price_per_kg=500&mode=sync",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert plate_res.status_code == 200
    plate_payload = plate_res.json()["result"]
    sa = plate_payload["quotation"]["stock_analysis"]
    assert sa["stock_type"] == "plate"
    assert sa["stock_volume_cm3"] == 120.0
    assert math.isclose(sa["stock_weight_kg"], 0.324, abs_tol=0.001)
    assert math.isclose(sa["stock_material_cost"], 162.0, abs_tol=0.05)
    assert sa["material_price_source"] == "client_configured"
    assert sa["validation_status"] == "valid"

    # Flat query parameters for round_bar safely exceeding part cross-section diagonal
    part_dims = legacy_payload["geometry"]["dimensions_mm"]
    px, py, pz = sorted((part_dims["x"], part_dims["y"], part_dims["z"]))
    safe_dia = round(math.hypot(px, py) + 5.0, 2)
    safe_len = round(pz + 5.0, 2)
    rb_res = client.post(
        f"/api/v1/cnc/analyses?material=aluminum_6061&stock_type=round_bar&stock_diameter_mm={safe_dia}&stock_length_mm={safe_len}&mode=sync",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert rb_res.status_code == 200
    assert rb_res.json()["result"]["stock_analysis"]["stock_type"] == "round_bar"

    # Too-small plate returns clean 400
    small_res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&stock_type=plate&stock_length_mm=10&stock_width_mm=10&stock_thickness_mm=5&mode=sync",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert small_res.status_code == 400
    assert "smaller than finished part volume" in small_res.json()["detail"] or "exceeds selected stock blank" in small_res.json()["detail"]


def test_multi_solid_assembly_stock_restrictions_api(tmp_path: Path):
    s1 = cq.Workplane("XY").box(20, 20, 10)
    s2 = cq.Workplane("XY").box(20, 20, 10).translate((80, 0, 0))
    comp = cq.Compound.makeCompound([s1.val(), s2.val()])
    asm_step = tmp_path / "asm_stock.step"
    cq.exporters.export(comp, str(asm_step))
    asm_bytes = asm_step.read_bytes()

    # Without explicit stock: non-breaking fallback marked restricted & pending per-part
    res_default = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&mode=sync",
        files={"file": (asm_step.name, asm_bytes, "application/octet-stream")},
    )
    assert res_default.status_code == 200
    sa = res_default.json()["result"]["stock_analysis"]
    assert sa["validation_status"] == "assembly_restriction_pending_per_part"
    assert sa["per_part_stock_status"] == "pending_individual_part_support"
    assert sa["material_utilization_percent"] is None
    assert sa["theoretical_waste_percent"] is None

    # Explicit single-blank stock selection rejected cleanly for multi-solid assemblies
    res_explicit = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&stock_type=rectangular_bar&stock_length_mm=200&stock_width_mm=50&stock_height_mm=30&mode=sync",
        files={"file": (asm_step.name, asm_bytes, "application/octet-stream")},
    )
    assert res_explicit.status_code == 400
    assert "Multi-solid STEP assembly" in res_explicit.json()["detail"]


def test_config_default_stock_type_and_frontend_stock_assets():
    upd = client.put("/api/v1/config", json={"default_stock_type": "automatic"})
    assert upd.status_code == 200
    assert upd.json()["effective_config"]["preferences"]["default_stock_type"] == "automatic"

    res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&mode=sync",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res.status_code == 200
    sa = res.json()["result"]["stock_analysis"]
    assert sa["stock_selected_mode"] == "automatic"
    assert sa["validation_status"] == "valid"

    bad_cfg = client.put("/api/v1/config", json={"default_stock_type": "round_bar"})
    assert bad_cfg.status_code == 400

    client.post("/api/v1/config/reset")

    html = client.get("/ui").text
    assert 'id="cncStockType"' in html
    assert 'id="cncStockDimsContainer"' in html
    assert 'id="cncStockPriceOverride"' in html
    cnc_js = client.get("/ui/static/cnc/cnc.js").text
    assert "Raw Stock &amp; Material Utilization" in cnc_js
    assert "stock_dimensions" in cnc_js
    assert "stock_price_per_kg" in cnc_js
