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
from app.manufacturing.cnc.engine import load_step_shape, run_cnc_pipeline
from app.manufacturing.cnc.machine import (
    SYSTEM_MACHINE_PROFILES,
    evaluate_machine_capabilities,
    validate_cutting_power_and_torque,
    validate_feed_rate,
    validate_machine_profile,
    validate_spindle_rpm,
    validate_working_envelope,
)
from app.manufacturing.cnc.parameters import recommend_operation_parameters
from main import app
from tests.conftest import TEST_STEP


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    configure_platform_services(app, db_path=tmp_path / "cnc_machine_test.db")
    yield
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


client = TestClient(app)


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
    step_path = tmp_path / "xcaf_machine_assembly.step"
    asm.save(str(step_path))
    return step_path


# ==================== 1. MACHINE PROFILE VALIDATION ====================


def test_machine_profile_validation_completeness_and_rejections():
    complete = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_3axis_vmc"])
    assert complete["configuration_status"] == "complete"
    assert complete["completeness"]["missing_specifications"] == []

    incomplete = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_benchtop_mill"])
    assert incomplete["configuration_status"] == "incomplete"
    assert "spindle_specs.max_torque_nm" in incomplete["completeness"]["missing_specifications"]

    # Reject invalid machine_type, limits, non-finite, duplicate
    bad_payloads = [
        {"machine_id": "m1", "machine_name": "Bad Type", "machine_type": "laser_cutter"},
        {"machine_id": "m2", "machine_name": "Neg Travel", "machine_type": "cnc_milling", "working_envelope": {"x_travel_mm": -100}},
        {"machine_id": "m3", "machine_name": "Zero RPM", "machine_type": "cnc_milling", "spindle_specs": {"max_rpm": 0}},
        {"machine_id": "m4", "machine_name": "Inverted RPM", "machine_type": "cnc_milling", "spindle_specs": {"min_rpm": 5000, "max_rpm": 1000}},
        {"machine_id": "m5", "machine_name": "Neg Power", "machine_type": "cnc_milling", "spindle_specs": {"max_power_kw": -3.0}},
        {"machine_id": "m6", "machine_name": "NaN Feed", "machine_type": "cnc_milling", "feed_specs": {"max_programmed_feed_mm_per_min": float("nan")}},
        {"machine_id": "m7", "machine_name": "Bool Limit", "machine_type": "cnc_milling", "tooling_specs": {"max_tool_diameter_mm": True}},
        {"machine_id": "m8", "machine_name": "Zero Cap", "machine_type": "cnc_milling", "tooling_specs": {"tool_capacity": 0}},
    ]
    for payload in bad_payloads:
        with pytest.raises(ValueError):
            validate_machine_profile(payload)

    with pytest.raises(ValueError, match="Duplicate"):
        validate_machine_profile(
            {
                "machine_id": "ref_3axis_vmc",
                "machine_name": "Dup",
                "machine_type": "cnc_milling",
            },
            existing_ids={"ref_3axis_vmc"},
            allow_existing_id=False,
        )


# ==================== 2. WORKING ENVELOPE CHECKS ====================


def test_working_envelope_checks_part_stock_orientation_lathe_and_weight():
    vmc = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_3axis_vmc"])
    lathe = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_cnc_lathe"])

    # Direct fit + weight fit
    ok = validate_working_envelope(
        vmc,
        {"x": 100.0, "y": 80.0, "z": 50.0},
        stock_analysis={"stock_type": "plate", "stock_dimensions_mm": {"length_mm": 110.0, "width_mm": 90.0, "thickness_mm": 55.0}, "stock_weight_kg": 1.5},
    )
    assert ok["status"] == "passed"

    # Part fits, raw stock exceeds Z travel
    stock_over_z = validate_working_envelope(
        vmc,
        {"x": 100.0, "y": 80.0, "z": 340.0},
        stock_analysis={"stock_type": "rectangular_bar", "stock_dimensions_mm": {"length_mm": 110.0, "width_mm": 90.0, "height_mm": 360.0}, "stock_weight_kg": 5.0},
    )
    assert stock_over_z["status"] == "manual_review_required"  # sorted 110x90x360 fits 350x400x500 if rotated!

    # Exceeds X, Y, Z even after sorting
    over_x = validate_working_envelope(vmc, {"x": 600.0, "y": 100.0, "z": 50.0})
    assert over_x["status"] == "constraint_exceeded"
    over_y = validate_working_envelope(vmc, {"x": 100.0, "y": 550.0, "z": 50.0})
    assert over_y["status"] == "constraint_exceeded"
    over_z = validate_working_envelope(vmc, {"x": 450.0, "y": 450.0, "z": 450.0})
    assert over_z["status"] == "constraint_exceeded"

    # Weight limit exceeded
    over_weight = validate_working_envelope(
        vmc,
        {"x": 100.0, "y": 80.0, "z": 50.0},
        stock_analysis={"stock_weight_kg": 300.0},
    )
    assert over_weight["status"] == "constraint_exceeded"

    # Missing dimensions or missing machine travels -> incomplete_data
    assert validate_working_envelope(vmc, None)["status"] == "incomplete_data"
    no_env_machine = validate_machine_profile({"machine_id": "no_env", "machine_name": "No Env", "machine_type": "cnc_milling"})
    assert validate_working_envelope(no_env_machine, {"x": 50, "y": 50, "z": 20})["status"] == "incomplete_data"

    # Lathe fits round bar vs rectangular stock manual review
    lathe_ok = validate_working_envelope(
        lathe,
        {"x": 40.0, "y": 40.0, "z": 120.0},
        stock_analysis={"stock_type": "round_bar", "stock_dimensions_mm": {"diameter_mm": 45.0, "length_mm": 125.0}},
    )
    assert lathe_ok["status"] == "passed"
    lathe_rect = validate_working_envelope(
        lathe,
        {"x": 40.0, "y": 40.0, "z": 120.0},
        stock_analysis={"stock_type": "plate", "stock_dimensions_mm": {"length_mm": 50.0, "width_mm": 50.0, "thickness_mm": 125.0}},
    )
    assert lathe_rect["status"] == "manual_review_required"


# ==================== 3. SPINDLE & FEED CHECKS ====================


def test_spindle_rpm_and_feed_rate_validation_scenarios():
    vmc = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_3axis_vmc"])
    partial_spindle = validate_machine_profile(
        {
            "machine_id": "no_tool_rpm",
            "machine_name": "Partial Spindle",
            "machine_type": "cnc_milling",
            "spindle_specs": {"min_rpm": 500.0, "max_rpm": 6000.0},
        }
    )

    assert validate_spindle_rpm(vmc, 4500.0)["status"] == "passed"
    assert validate_spindle_rpm(vmc, 9500.0)["status"] == "constraint_exceeded"
    assert validate_spindle_rpm(vmc, 50.0)["status"] == "constraint_exceeded"
    assert validate_spindle_rpm(vmc, 3000.0, tool_spec={"max_rpm": 2500.0})["status"] == "constraint_exceeded"
    assert validate_spindle_rpm(partial_spindle, 3000.0)["status"] == "incomplete_data"

    no_rpm = validate_machine_profile({"machine_id": "no_rpm", "machine_name": "No RPM", "machine_type": "cnc_milling"})
    assert validate_spindle_rpm(no_rpm, 3000.0)["status"] == "incomplete_data"

    # Feed checks (axis-specific vs general vs missing vs uncertain axis)
    assert validate_feed_rate(vmc, 1200.0, operation_type="drilling", axis_label="Z")["status"] == "passed"
    assert validate_feed_rate(vmc, 4500.0, operation_type="drilling", axis_label="Z")["status"] == "constraint_exceeded"
    assert validate_feed_rate(vmc, 4500.0, operation_type="facing", axis_label="XY_planar")["status"] == "passed"
    assert validate_feed_rate(vmc, 5500.0, operation_type="facing", axis_label="XY_planar")["status"] == "constraint_exceeded"
    uncertain_axis = validate_feed_rate(vmc, 2000.0, operation_type="drilling", axis_label="angled")
    assert uncertain_axis["status"] == "incomplete_data"
    assert "axis could not be uniquely locked" in uncertain_axis["explanation"]
    assert validate_feed_rate(no_rpm, 1000.0)["status"] == "incomplete_data"


# ==================== 4. POWER & TORQUE MODELING ====================


def test_power_and_torque_validation_with_and_without_cutting_energy_and_curves():
    vmc = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_3axis_vmc"])
    bench = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_benchtop_mill"])

    # Missing specific cutting energy kc -> explicitly unavailable, NOT passed
    p_miss, t_miss = validate_cutting_power_and_torque(
        vmc, mrr_mm3_per_min=25000.0, spindle_rpm=3000.0, specific_cutting_energy_n_per_mm2=None
    )
    assert p_miss["status"] == "incomplete_data"
    assert t_miss["status"] == "incomplete_data"

    # Valid kc within VMC limits (MRR=30000, kc=800 => P = 0.40 kW, n=3000 => T = 1.27 Nm)
    p_ok, t_ok = validate_cutting_power_and_torque(
        vmc, mrr_mm3_per_min=30000.0, spindle_rpm=3000.0, specific_cutting_energy_n_per_mm2=800.0
    )
    assert p_ok["status"] == "passed"
    assert t_ok["status"] == "passed"
    assert math.isclose(p_ok["actual_or_calculated_value"], 0.4, abs_tol=0.01)

    # Valid kc exceeding benchtop 1.5 kW power + benchtop missing torque curve
    p_over, t_no_curve = validate_cutting_power_and_torque(
        bench, mrr_mm3_per_min=150000.0, spindle_rpm=1000.0, specific_cutting_energy_n_per_mm2=1500.0
    )
    assert p_over["status"] == "constraint_exceeded"  # P = 3.75 kW > 1.5 kW
    assert t_no_curve["status"] == "incomplete_data"  # Constant torque not assumed without curve/base_rpm


# ==================== 5. PARAMETER & MACHINE-LIMITED INTEGRATION ====================


def test_machine_limited_candidate_preserves_original_and_recalculates_time():
    bench = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_benchtop_mill"])
    # High Vc drilling on small 4mm drill -> n = (1000*140)/(pi*4) = 11,140.85 RPM > 6000 max_rpm!
    op_rec = recommend_operation_parameters(
        operation_id="op_drill_small",
        operation_type="drilling",
        material_id="aluminum_6061",
        feature_id="cyl_small",
        feature_diameter_mm=4.0,
        travel_length_mm=20.0,
        axis_label="Z",
    )
    assert op_rec["spindle_speed"]["value"] > 10000.0
    orig_rpm = op_rec["spindle_speed"]["value"]
    orig_t = op_rec["estimated_cutting_time"]["value"]

    ma = evaluate_machine_capabilities(
        machine_profile=bench,
        part_dimensions_mm={"x": 80.0, "y": 60.0, "z": 25.0},
        stock_analysis={"stock_type": "plate", "stock_dimensions_mm": {"length_mm": 84.0, "width_mm": 64.0, "thickness_mm": 29.0}},
        machining_parameters={"operations": [op_rec]},
    )
    # Original Phase 6.3 recommendation remained untouched
    assert op_rec["spindle_speed"]["value"] == orig_rpm
    assert ma["validation_status"] == "constraint_exceeded"
    ev0 = ma["operations"][0]
    lim = ev0["machine_limited_parameters"]
    assert lim["adjusted"] is True
    assert lim["source"] == "machine_limited_adjusted"
    assert lim["spindle_speed_rpm"] == 6000.0
    assert lim["feed_rate_mm_per_min"] < ev0["original_parameters"]["feed_rate_mm_per_min"]
    assert ma["machine_constrained_cutting_time_sec"] > orig_t


def test_single_part_pipeline_with_and_without_machine_profile():
    # Without machine -> explicitly not_evaluated
    res_none = run_cnc_pipeline(TEST_STEP, material="aluminum_6061", quantity=1)
    assert res_none["machine_analysis"]["validation_status"] == "not_evaluated"
    assert res_none["cost_estimate"]["cost_breakdown"]["selling_price"] > 0

    # With VMC -> machine_analysis evaluated without modifying timing/cost
    vmc = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_3axis_vmc"])
    res_vmc = run_cnc_pipeline(TEST_STEP, material="aluminum_6061", quantity=1, machine_profile=vmc)
    assert res_vmc["machine_analysis"]["machine_id"] == "ref_3axis_vmc"
    assert res_vmc["machine_analysis"]["working_envelope"]["status"] == "passed"
    assert res_vmc["machining_time"]["time_breakdown"]["cycle_time_per_part_sec"] == res_none["machining_time"]["time_breakdown"]["cycle_time_per_part_sec"]
    assert res_vmc["cost_estimate"]["cost_breakdown"]["selling_price"] == res_none["cost_estimate"]["cost_breakdown"]["selling_price"]


# ==================== 6. MULTI-PART ASSEMBLY MACHINE EVALUATION ====================


def test_assembly_per_part_machine_validation_single_vs_per_part_machines(tmp_path: Path):
    asm_step = _create_xcaf_two_part_step(tmp_path)
    shape = load_step_shape(asm_step)
    identification = identify_assembly_components(shape, file_path=asm_step, file_name=asm_step.name)
    solids = identification["detected_solids"]

    vmc = validate_machine_profile(SYSTEM_MACHINE_PROFILES["ref_3axis_vmc"])

    # Case A: Single milling machine selected for both milled bracket and turned shaft
    plan_single_mach = {
        "classification_mode": "one_solid_per_part",
        "confirmed_by_user": True,
        "parts": [
            {"part_id": "p1", "part_name": "BaseBracket", "solid_indices": [solids[0]["solid_index"]], "material": "aluminum_6061", "quantity": 1, "stock_type": "plate", "stock_dimensions": {"length_mm": 64.0, "width_mm": 44.0, "thickness_mm": 16.0}},
            {"part_id": "p2", "part_name": "DriveShaft", "solid_indices": [solids[1]["solid_index"]], "material": "mild_steel", "quantity": 1, "stock_type": "round_bar", "stock_dimensions": {"diameter_mm": 24.0, "length_mm": 54.0}},
        ],
    }
    asm_a = run_assembly_cnc_estimation(
        shape=shape, file_path=asm_step, file_name=asm_step.name,
        assembly_plan=plan_single_mach, default_machine_profile=vmc,
    )
    assert asm_a["machine_validation_summary"]["overall_machine_validation_status"] == "constraint_exceeded"
    assert asm_a["machine_validation_summary"]["full_machine_feasibility_claim_allowed"] is False

    # Case B: Per-part machine_id -> milled plate on VMC, turned shaft on CNC lathe
    plan_split_mach = {
        "classification_mode": "one_solid_per_part",
        "confirmed_by_user": True,
        "parts": [
            {"part_id": "p1", "part_name": "BaseBracket", "solid_indices": [solids[0]["solid_index"]], "material": "aluminum_6061", "quantity": 1, "machine_id": "ref_3axis_vmc", "stock_type": "plate", "stock_dimensions": {"length_mm": 64.0, "width_mm": 44.0, "thickness_mm": 16.0}},
            {"part_id": "p2", "part_name": "DriveShaft", "solid_indices": [solids[1]["solid_index"]], "material": "mild_steel", "quantity": 1, "machine_id": "ref_cnc_lathe", "stock_type": "round_bar", "stock_dimensions": {"diameter_mm": 24.0, "length_mm": 54.0}},
        ],
    }
    asm_b = run_assembly_cnc_estimation(
        shape=shape, file_path=asm_step, file_name=asm_step.name,
        assembly_plan=plan_split_mach,
    )
    p1, p2 = asm_b["parts"]
    assert p1["machine_analysis"]["machine_id"] == "ref_3axis_vmc"
    assert p1["machine_analysis"]["configured_checks_passed"] is True
    assert p2["machine_analysis"]["machine_id"] == "ref_cnc_lathe"
    assert p2["machine_analysis"]["configured_checks_passed"] is True


# ==================== 7. API, CRUD & FRONTEND INTEGRATION ====================


def test_cnc_machine_crud_api_and_analysis_endpoints(tmp_path: Path):
    # List built-in reference machines
    list_r = client.get("/api/v1/cnc/machines")
    assert list_r.status_code == 200
    assert "ref_3axis_vmc" in list_r.json()["machines"]

    # Create custom CNC machine
    custom_mach = {
        "machine_id": "haas_vf2_shop",
        "machine_name": "Shop Custom 3-Axis Mill",
        "manufacturer": "Shop Floor",
        "model": "VF2-Custom",
        "machine_type": "cnc_milling",
        "working_envelope": {"x_travel_mm": 762.0, "y_travel_mm": 406.0, "z_travel_mm": 508.0},
        "spindle_specs": {"min_rpm": 50.0, "max_rpm": 8100.0, "base_rpm": 2000.0, "max_power_kw": 22.4, "max_torque_nm": 122.0},
        "feed_specs": {"max_feed_x_mm_per_min": 16500.0, "max_feed_y_mm_per_min": 16500.0, "max_feed_z_mm_per_min": 16500.0, "max_programmed_feed_mm_per_min": 16500.0},
        "tooling_specs": {"supported_tool_families": ["end_mill", "face_mill", "twist_drill", "boring_bar"], "max_tool_diameter_mm": 80.0, "supported_tool_materials": ["carbide", "hss"], "max_tool_rpm": 12000.0},
    }
    c_r = client.post("/api/v1/cnc/machines", json=custom_mach)
    assert c_r.status_code == 201
    assert c_r.json()["configuration_status"] == "complete"

    # Duplicate fails 409
    dup_r = client.post("/api/v1/cnc/machines", json=custom_mach)
    assert dup_r.status_code == 409

    # Update custom machine (6000 RPM ceiling intentionally constrains Aluminum Ø10mm bulk roughing 7003 RPM)
    custom_mach["spindle_specs"]["max_rpm"] = 6000.0
    u_r = client.put("/api/v1/cnc/machines/haas_vf2_shop", json=custom_mach)
    assert u_r.status_code == 200
    assert u_r.json()["spindle_specs"]["max_rpm"] == 6000.0

    # Analysis with custom machine @ 6000 RPM limit -> flags bulk_roughing RPM exceeded + builds limited candidate
    ovr = {"specific_cutting_energy_n_per_mm2": 750.0}
    with open(TEST_STEP, "rb") as f:
        a_r = client.post(
            "/api/v1/cnc/analyses",
            params={"material": "aluminum_6061", "quantity": 1, "machine_id": "haas_vf2_shop", "mode": "sync"},
            data={"parameter_overrides": json.dumps(ovr)},
            files={"file": ("drilled.step", f, "application/step")},
        )
    assert a_r.status_code == 200
    res = a_r.json()["result"]
    assert res["machine_analysis"]["machine_id"] == "haas_vf2_shop"
    assert res["machine_analysis"]["validation_status"] == "constraint_exceeded"
    bulk_ev = next(op for op in res["machine_analysis"]["operations"] if op["operation_type"] == "bulk_roughing")
    assert bulk_ev["spindle_validation"]["status"] == "constraint_exceeded"
    assert bulk_ev["machine_limited_parameters"]["adjusted"] is True
    assert bulk_ev["machine_limited_parameters"]["spindle_speed_rpm"] == 6000.0
    assert bulk_ev["power_validation"]["status"] == "passed"
    assert bulk_ev["torque_validation"]["status"] == "passed"
    assert "machine_analysis_consistent" in res["validation"]["checks_passed"]

    # Turned cylinder on Reference CNC Lathe with configured kc passes all checks completely ("passed")
    shaft = cq.Workplane("XY").cylinder(50, 12)
    shaft_path = tmp_path / "lathe_pass_shaft.step"
    cq.exporters.export(shaft, str(shaft_path))
    with open(shaft_path, "rb") as f:
        a_lathe = client.post(
            "/api/v1/cnc/analyses",
            params={"material": "mild_steel", "quantity": 1, "machine_id": "ref_cnc_lathe", "mode": "sync"},
            data={"parameter_overrides": json.dumps(ovr)},
            files={"file": ("shaft.step", f, "application/step")},
        )
    assert a_lathe.status_code == 200
    res_l = a_lathe.json()["result"]
    assert res_l["machine_analysis"]["machine_id"] == "ref_cnc_lathe"
    assert res_l["machine_analysis"]["validation_status"] == "passed"
    assert res_l["machine_analysis"]["power_validation"]["status"] == "passed"
    assert res_l["machine_analysis"]["torque_validation"]["status"] == "passed"

    # Backward compatibility: without machine_id -> not_evaluated
    with open(TEST_STEP, "rb") as f:
        a_none = client.post(
            "/api/v1/cnc/analyses",
            params={"material": "aluminum_6061", "quantity": 1, "mode": "sync"},
            files={"file": ("drilled.step", f, "application/step")},
        )
    assert a_none.status_code == 200
    assert a_none.json()["result"]["machine_analysis"]["validation_status"] == "not_evaluated"

    # Delete custom machine
    d_r = client.delete("/api/v1/cnc/machines/haas_vf2_shop")
    assert d_r.status_code == 200
    assert client.get("/api/v1/cnc/machines/haas_vf2_shop").status_code == 404


def test_frontend_exposes_cnc_machine_selector_and_validation_ui():
    repo_root = Path(__file__).resolve().parents[2]
    html_text = (repo_root / "app/frontend/index.html").read_text(encoding="utf-8")
    js_text = (repo_root / "app/frontend/cnc/cnc.js").read_text(encoding="utf-8")
    dash_text = (repo_root / "app/frontend/dashboard/dashboard.js").read_text(encoding="utf-8")

    assert 'id="cncMachine"' in html_text
    assert 'id="cncMachinePreview"' in html_text
    assert 'id="cfgCncMachine"' in html_text
    assert "renderMachineAnalysisSection" in js_text
    assert "Machine Capability &amp; Constraint Validation" in js_text
    assert "default_cnc_machine_id" in dash_text
