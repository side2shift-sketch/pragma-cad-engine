import json
import math
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from app.manufacturing.cnc.assembly import (
    identify_assembly_components,
    run_assembly_cnc_estimation,
)
from app.manufacturing.cnc.engine import (
    get_cnc_capabilities,
    load_step_shape,
    run_cnc_pipeline,
)
from app.manufacturing.cnc.parameters import (
    ENGINEERING_REFERENCE_CUTTING_DATA,
    MATERIAL_PROCESS_METADATA,
    TOOL_CATEGORIES,
    calculate_cutting_speed_m_per_min,
    calculate_drilling_feed_rate_mm_per_min,
    calculate_milling_feed_rate_mm_per_min,
    calculate_milling_mrr_mm3_per_min,
    calculate_spindle_speed_rpm,
    calculate_theoretical_cutting_time_min,
    calculate_turning_feed_rate_mm_per_min,
    calculate_turning_mrr_mm3_per_min,
    recommend_cnc_machining_parameters,
    recommend_operation_parameters,
    resolve_material_descriptor,
    resolve_tool_spec,
    validate_parameter_overrides,
)
from main import app
from tests.conftest import TEST_STEP


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    configure_platform_services(app, db_path=tmp_path / "cnc_parameters_test.db")
    yield
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


client = TestClient(app)


def _create_turned_shaft_step(tmp_path: Path) -> Path:
    shaft = cq.Workplane("XY").cylinder(50, 12)
    step_path = tmp_path / "turned_shaft.step"
    cq.exporters.export(shaft, str(step_path))
    return step_path


def _create_milled_counterbore_step(tmp_path: Path) -> Path:
    part = (
        cq.Workplane("XY")
        .box(70, 50, 16)
        .faces(">Z")
        .workplane()
        .cboreHole(6.0, 12.0, 4.0)
    )
    step_path = tmp_path / "milled_cbore.step"
    cq.exporters.export(part, str(step_path))
    return step_path


def _create_xcaf_two_part_step(tmp_path: Path) -> Path:
    plate = (
        cq.Workplane("XY")
        .box(60, 40, 12)
        .faces(">Z")
        .workplane()
        .hole(8)
    )
    shaft = cq.Workplane("XY").cylinder(50, 10)
    asm = cq.Assembly()
    asm.add(plate, name="BaseBracket")
    asm.add(shaft, name="DriveShaft", loc=cq.Location((90, 0, 0)))
    step_path = tmp_path / "xcaf_param_assembly.step"
    asm.save(str(step_path))
    return step_path


# ==================== 1. CORE FORMULAS & UNIT CONVERSIONS ====================


def test_core_cutting_parameter_formulas_and_units():
    # n = (1000 * Vc) / (pi * D)
    n = calculate_spindle_speed_rpm(220.0, 10.0)
    assert math.isclose(n, (1000.0 * 220.0) / (math.pi * 10.0), abs_tol=0.05)

    # Vc = (pi * D * n) / 1000
    vc = calculate_cutting_speed_m_per_min(10.0, n)
    assert math.isclose(vc, 220.0, abs_tol=0.05)

    # Vf (milling) = fz * z * n
    vf_mill = calculate_milling_feed_rate_mm_per_min(0.08, 4, 7000.0)
    assert math.isclose(vf_mill, 0.08 * 4 * 7000.0, rel_tol=1e-6)

    # Vf (turning) = f * n
    vf_turn = calculate_turning_feed_rate_mm_per_min(0.22, 1800.0)
    assert math.isclose(vf_turn, 0.22 * 1800.0, rel_tol=1e-6)

    # Vf (drilling) = f * n
    vf_drill = calculate_drilling_feed_rate_mm_per_min(0.14, 3200.0)
    assert math.isclose(vf_drill, 0.14 * 3200.0, rel_tol=1e-6)

    # Milling MRR = ap * ae * Vf (mm^3/min)
    mrr_mill = calculate_milling_mrr_mm3_per_min(3.0, 5.0, vf_mill)
    assert math.isclose(mrr_mill, 3.0 * 5.0 * vf_mill, abs_tol=0.05)

    # Turning MRR = 1000 * Vc * ap * f (mm^3/min)
    mrr_turn = calculate_turning_mrr_mm3_per_min(180.0, 2.0, 0.25)
    assert math.isclose(mrr_turn, 1000.0 * 180.0 * 2.0 * 0.25, abs_tol=0.05)

    # Theoretical cutting time t = L / Vf (minutes)
    t_min = calculate_theoretical_cutting_time_min(500.0, 1000.0)
    assert math.isclose(t_min, 0.5, rel_tol=1e-6)


# ==================== 2. STRICT NON-CLAMPING VALIDATION ====================


@pytest.mark.parametrize(
    "fn,args",
    [
        (calculate_spindle_speed_rpm, (0.0, 10.0)),
        (calculate_spindle_speed_rpm, (-100.0, 10.0)),
        (calculate_spindle_speed_rpm, (200.0, 0.0)),
        (calculate_spindle_speed_rpm, (True, 10.0)),
        (calculate_spindle_speed_rpm, (float("nan"), 10.0)),
        (calculate_spindle_speed_rpm, (float("inf"), 10.0)),
        (calculate_cutting_speed_m_per_min, (10.0, -50.0)),
        (calculate_milling_feed_rate_mm_per_min, (0.0, 4, 1000.0)),
        (calculate_milling_feed_rate_mm_per_min, (0.1, 0, 1000.0)),
        (calculate_milling_feed_rate_mm_per_min, (0.1, True, 1000.0)),
        (calculate_turning_feed_rate_mm_per_min, (-0.1, 1000.0)),
        (calculate_drilling_feed_rate_mm_per_min, (0.1, 0.0)),
        (calculate_milling_mrr_mm3_per_min, (-1.0, 5.0, 500.0)),
        (calculate_turning_mrr_mm3_per_min, (150.0, 0.0, 0.2)),
        (calculate_theoretical_cutting_time_min, (0.0, 500.0)),
    ],
)
def test_formula_validators_reject_invalid_values_without_clamping(fn, args):
    with pytest.raises(ValueError):
        fn(*args)


def test_validate_parameter_overrides_strict_rejection():
    assert validate_parameter_overrides(None) == {}

    with pytest.raises(ValueError):
        validate_parameter_overrides("not-a-dict")

    with pytest.raises(ValueError):
        validate_parameter_overrides({"unknown_key": 123})

    with pytest.raises(ValueError):
        validate_parameter_overrides({"tool_diameter_mm": -5})

    with pytest.raises(ValueError):
        validate_parameter_overrides({"teeth_count": 0})

    with pytest.raises(ValueError):
        validate_parameter_overrides({"cutting_speed_m_per_min": False})

    with pytest.raises(ValueError):
        validate_parameter_overrides({"tool_type": "laser_beam"})

    with pytest.raises(ValueError):
        validate_parameter_overrides({"tool_diameter_mm": "12.5"})

    clean = validate_parameter_overrides(
        {
            "tool_material": "HSS",
            "tool_diameter_mm": 12.5,
            "teeth_count": 3,
            "cutting_speed_m_per_min": 180,
            "coating": "TiAlN",
        }
    )
    assert clean["tool_material"] == "hss"
    assert clean["tool_diameter_mm"] == 12.5
    assert clean["teeth_count"] == 3


def test_resolve_tool_spec_rejects_incompatible_tool_operation_pair():
    with pytest.raises(ValueError, match="Incompatible tool"):
        resolve_tool_spec(
            operation_type="contour_milling",
            overrides={"tool_type": "twist_drill"},
        )

    with pytest.raises(ValueError, match="Incompatible tool"):
        resolve_tool_spec(
            operation_type="drilling",
            overrides={"tool_type": "turning_insert"},
        )


# ==================== 3. MATERIAL, SOURCE HIERARCHY & MISSING DATA ====================


@pytest.mark.parametrize(
    "mat_id",
    ["aluminum_6061", "mild_steel", "stainless_steel_304", "brass_360", "acetal_pom"],
)
def test_material_descriptors_and_engineering_references_across_materials(mat_id):
    desc = resolve_material_descriptor(mat_id)
    assert desc["material_id"] == mat_id
    assert desc["parameter_source"] == "pragma_material_preset"
    assert any(k[0] == mat_id for k in ENGINEERING_REFERENCE_CUTTING_DATA)

    # Compare carbide milling recommendation across each material
    rec = recommend_operation_parameters(
        operation_id="op_test",
        operation_type="contour_milling",
        material_id=mat_id,
        feature_diameter_mm=16.0,
        travel_length_mm=40.0,
    )
    assert rec["validation_status"] == "recommended"
    assert rec["data_source"] == "configured_engineering_reference"
    assert rec["cutting_speed"]["value"] > 0
    assert rec["spindle_speed"]["value"] > 0
    assert rec["feed_rate"]["value"] > 0
    assert rec["material_removal_rate"]["value"] > 0
    assert rec["estimated_cutting_time"]["value"] > 0
    assert rec["cutting_speed"]["applicable_material"] == mat_id
    assert rec["cutting_speed"]["applicable_operation"] == "contour_milling"


def test_hss_vs_carbide_differentiation_and_source_hierarchy():
    al_carbide = recommend_operation_parameters(
        operation_id="op_c",
        operation_type="drilling",
        material_id="mild_steel",
        feature_diameter_mm=8.0,
        travel_length_mm=20.0,
        overrides={"tool_material": "carbide"},
    )
    al_hss = recommend_operation_parameters(
        operation_id="op_h",
        operation_type="drilling",
        material_id="mild_steel",
        feature_diameter_mm=8.0,
        travel_length_mm=20.0,
        overrides={"tool_material": "hss"},
    )
    assert al_carbide["cutting_speed"]["value"] > al_hss["cutting_speed"]["value"]

    # Verified configured shop data beats engineering reference
    verified_cfg = {
        "mild_steel": {
            "drilling": {
                "vc_m_per_min": 92.0,
                "vc_range": [75.0, 110.0],
                "f_rev_mm_per_rev": 0.16,
                "f_rev_range": [0.10, 0.22],
                "source": "configured_verified_cutting_data",
                "coating": "TiAlN-ShopVerified",
            }
        }
    }
    rec_verified = recommend_operation_parameters(
        operation_id="op_v",
        operation_type="drilling",
        material_id="mild_steel",
        feature_diameter_mm=8.0,
        travel_length_mm=20.0,
        configured_cutting_data=verified_cfg,
    )
    assert rec_verified["cutting_speed"]["source"] == "configured_verified_cutting_data"
    assert rec_verified["cutting_speed"]["value"] == 92.0
    assert rec_verified["tool"]["coating"] == "TiAlN-ShopVerified"

    # User-supplied override beats configured verified shop data and engineering ref
    rec_user = recommend_operation_parameters(
        operation_id="op_u",
        operation_type="drilling",
        material_id="mild_steel",
        feature_diameter_mm=8.0,
        travel_length_mm=20.0,
        overrides={"cutting_speed_m_per_min": 280.0, "feed_per_rev_mm": 0.35},
        configured_cutting_data=verified_cfg,
    )
    assert rec_user["cutting_speed"]["source"] == "user_supplied"
    assert rec_user["cutting_speed"]["value"] == 280.0
    assert rec_user["validation_status"] == "attention_outside_reference_or_limits"
    assert rec_user["cutting_speed"]["within_reference_range"] is False
    assert any("outside configured reference range" in w for w in rec_user["warnings"])


def test_missing_cutting_data_and_unmapped_operation_handling():
    missing_rec = recommend_operation_parameters(
        operation_id="op_miss",
        operation_type="drilling",
        material_id="aluminum_6061",
        feature_diameter_mm=8.0,
        travel_length_mm=15.0,
        overrides={"tool_material": "custom_unconfigured"},
    )
    assert missing_rec["validation_status"] == "missing_cutting_data"
    assert missing_rec["data_source"] == "unavailable_requires_configuration"
    assert missing_rec["cutting_speed"] is None
    assert missing_rec["spindle_speed"] is None
    assert "cutting_speed_m_per_min" in missing_rec["missing_inputs"]

    # When user explicitly provides Vc + f_rev even with custom_unconfigured tool material, math succeeds cleanly
    explicit_rec = recommend_operation_parameters(
        operation_id="op_exp",
        operation_type="drilling",
        material_id="aluminum_6061",
        feature_diameter_mm=8.0,
        travel_length_mm=15.0,
        overrides={
            "tool_material": "custom_unconfigured",
            "cutting_speed_m_per_min": 140.0,
            "feed_per_rev_mm": 0.15,
        },
    )
    assert explicit_rec["cutting_speed"]["source"] == "user_supplied"
    assert explicit_rec["spindle_speed"]["value"] > 0
    assert explicit_rec["feed_rate"]["value"] > 0

    # Unsupported / manual review operation should report explicitly without crashing
    manual_rec = recommend_operation_parameters(
        operation_id="op_man",
        operation_type="manual_review_required",
        material_id="aluminum_6061",
    )
    assert manual_rec["validation_status"] == "unsupported_operation"
    assert manual_rec["data_source"] == "unavailable"


# ==================== 4. END-TO-END SINGLE-PART CNC PIPELINES ====================


def test_single_part_drilled_plate_turning_shaft_and_milled_cbore(tmp_path: Path):
    # A. Drilled inspection STEP
    res_drill = run_cnc_pipeline(TEST_STEP, material="aluminum_6061", quantity=2)
    mp_drill = res_drill["machining_parameters"]
    assert mp_drill["workpiece_material"]["material_id"] == "aluminum_6061"
    op_types = [op["operation_type"] for op in mp_drill["operations"]]
    assert "facing" in op_types
    assert "bulk_roughing" in op_types
    assert "drilling" in op_types
    # Existing heuristic timing & cost remain fully populated and unmodified
    assert res_drill["machining_time"]["time_breakdown"]["cycle_time_per_part_sec"] > 0
    assert res_drill["cost_estimate"]["cost_breakdown"]["selling_price"] > 0
    assert "theoretical_cutting_time" in mp_drill["operations"][0]["estimated_cutting_time"]["parameter_name"]

    # B. Turned cylinder shaft STEP
    shaft_step = _create_turned_shaft_step(tmp_path)
    res_turn = run_cnc_pipeline(shaft_step, material="stainless_steel_304", quantity=1)
    mp_turn = res_turn["machining_parameters"]
    turn_ops = [op for op in mp_turn["operations"] if op["operation_type"] == "turning"]
    assert len(turn_ops) >= 1
    top = turn_ops[0]
    assert top["operation_family"] == "turning"
    assert top["feed_per_revolution"] is not None
    assert top["feed_per_tooth"] is None
    assert top["width_of_cut"] is None
    assert "1000 * Vc * ap * f" in top["material_removal_rate"]["calculation_method"]

    # C. Milled counterbore STEP
    cbore_step = _create_milled_counterbore_step(tmp_path)
    res_mill = run_cnc_pipeline(cbore_step, material="brass_360", quantity=1)
    mp_mill = res_mill["machining_parameters"]
    mill_ops = [
        op
        for op in mp_mill["operations"]
        if op["operation_family"] == "milling"
    ]
    assert len(mill_ops) >= 1
    mop = mill_ops[0]
    assert mop["feed_per_tooth"] is not None
    assert mop["depth_of_cut"] is not None
    assert mop["width_of_cut"] is not None
    assert "ap * ae * Vf" in mop["material_removal_rate"]["calculation_method"]


# ==================== 5. MULTI-SOLID ASSEMBLY ISOLATION ====================


def test_assembly_per_part_machining_parameters_isolated_across_materials(tmp_path: Path):
    asm_step = _create_xcaf_two_part_step(tmp_path)
    shape = load_step_shape(asm_step)
    identification = identify_assembly_components(
        shape, file_path=asm_step, file_name=asm_step.name
    )
    solids = identification["detected_solids"]
    assert len(solids) == 2

    plan = {
        "classification_mode": "one_solid_per_part",
        "confirmed_by_user": True,
        "parts": [
            {
                "part_id": "base_bracket",
                "part_name": "BaseBracket",
                "solid_indices": [solids[0]["solid_index"]],
                "material": "aluminum_6061",
                "quantity": 2,
                "stock_type": "plate",
                "stock_dimensions": {"length_mm": 64.0, "width_mm": 44.0, "thickness_mm": 14.0},
            },
            {
                "part_id": "drive_shaft",
                "part_name": "DriveShaft",
                "solid_indices": [solids[1]["solid_index"]],
                "material": "mild_steel",
                "quantity": 1,
                "stock_type": "round_bar",
                "stock_dimensions": {"diameter_mm": 24.0, "length_mm": 54.0},
                "parameter_overrides": {"tool_material": "custom_unconfigured"},
            },
        ],
    }

    asm_out = run_assembly_cnc_estimation(
        shape=shape,
        file_path=asm_step,
        file_name=asm_step.name,
        assembly_plan=plan,
        default_material="aluminum_6061",
        default_quantity=1,
    )
    assert asm_out["assembly_validation_status"] == "complete"
    p0, p1 = asm_out["parts"][0], asm_out["parts"][1]
    assert p0["machining_parameters"]["workpiece_material"]["material_id"] == "aluminum_6061"
    assert p0["machining_parameters"]["summary"]["missing_data_count"] == 0
    assert p1["machining_parameters"]["workpiece_material"]["material_id"] == "mild_steel"
    assert p1["machining_parameters"]["summary"]["missing_data_count"] >= 1
    assert p1["cost_breakdown"]["selling_price"] > 0


# ==================== 6. API, CONFIG, WORKFLOW & FRONTEND INTEGRATION ====================


def test_cnc_capabilities_and_workflow_api_with_parameter_overrides_and_config():
    cap_resp = client.get("/api/v1/cnc/capabilities")
    assert cap_resp.status_code == 200
    caps = cap_resp.json()
    assert "cutting_parameters" in caps
    assert "turning_insert" in caps["cutting_parameters"]["tool_categories"]
    assert "stainless_steel_304" in caps["cutting_parameters"]["materials"]

    # Configure custom shop cutting data via PUT /api/v1/config
    put_resp = client.put(
        "/api/v1/config",
        json={
            "cnc_cutting_data_overrides": {
                "aluminum_6061": {
                    "drilling": {
                        "vc_m_per_min": 165.0,
                        "f_rev_mm_per_rev": 0.19,
                        "source": "configured_verified_cutting_data",
                    }
                }
            }
        },
    )
    assert put_resp.status_code == 200

    # Sync analysis picking up configured verified shop cutting data
    with open(TEST_STEP, "rb") as f:
        r1 = client.post(
            "/api/v1/cnc/analyses",
            params={"material": "aluminum_6061", "quantity": 1, "mode": "sync"},
            files={"file": ("drilled.step", f, "application/step")},
        )
    assert r1.status_code == 200
    d1 = r1.json()
    mp1 = d1["result"]["machining_parameters"]
    q_mp1 = d1["result"]["quotation"]["machining_parameters"]
    assert mp1 == q_mp1
    drill_ops = [op for op in mp1["operations"] if op["operation_type"] == "drilling"]
    assert len(drill_ops) >= 1
    assert drill_ops[0]["cutting_speed"]["source"] == "configured_verified_cutting_data"
    assert drill_ops[0]["cutting_speed"]["value"] == 165.0
    assert "machining_parameters_consistent" in d1["result"]["validation"]["checks_passed"]

    # Sync analysis with explicit Form parameter_overrides beating shop config
    ovr = {
        "tool_material": "carbide",
        "cutting_speed_m_per_min": 250.0,
        "feed_per_rev_mm": 0.22,
    }
    with open(TEST_STEP, "rb") as f:
        r2 = client.post(
            "/api/v1/cnc/analyses",
            params={"material": "aluminum_6061", "quantity": 1, "mode": "sync"},
            data={"parameter_overrides": json.dumps(ovr)},
            files={"file": ("drilled.step", f, "application/step")},
        )
    assert r2.status_code == 200
    d2 = r2.json()
    drill_ops2 = [
        op
        for op in d2["result"]["machining_parameters"]["operations"]
        if op["operation_type"] == "drilling"
    ]
    assert drill_ops2[0]["cutting_speed"]["source"] == "user_supplied"
    assert drill_ops2[0]["cutting_speed"]["value"] == 250.0


def test_frontend_html_and_js_expose_cutting_parameter_controls():
    repo_root = Path(__file__).resolve().parents[2]
    html_text = (repo_root / "app/frontend/index.html").read_text(encoding="utf-8")
    js_text = (repo_root / "app/frontend/cnc/cnc.js").read_text(encoding="utf-8")

    for el_id in [
        "cncParamToolMaterial",
        "cncParamDiameter",
        "cncParamTeeth",
        "cncParamVc",
        "cncParamFz",
        "cncParamFrev",
        "cncParamAp",
        "cncParamAe",
    ]:
        assert el_id in html_text
        assert el_id in js_text

    assert "Machining Parameters &amp; Cutting Data" in js_text
    assert "renderMachiningParametersSection" in js_text
