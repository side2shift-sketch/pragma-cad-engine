import math
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from app.manufacturing.cnc.cost import estimate_cnc_cost
from app.manufacturing.cnc.engine import (
    extract_step_geometry_summary,
    load_step_shape,
    run_cnc_pipeline,
)
from app.manufacturing.cnc.operations import (
    DEFAULT_INTERPRETATION_CONFIG,
    _annotate_coaxial_seams,
    interpret_cylindrical_feature,
)
from app.manufacturing.cnc.timing import estimate_cnc_machining_time
from app.manufacturing.printing.cost import estimate_cost as estimate_printing_cost
from app.manufacturing.shared.validation import check_bounding_envelope
from main import app
from tests.conftest import TEST_STEP


@pytest.fixture(autouse=True)
def isolated_platform_db(tmp_path: Path):
    db_path = tmp_path / "phase6_test.db"
    configure_platform_services(app, db_path=db_path)
    yield db_path
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


client = TestClient(app)


def test_multi_solid_step_assembly_breakdown_and_envelope_inflation(tmp_path: Path):
    s1 = cq.Workplane("XY").box(20, 20, 10)
    s2 = cq.Workplane("XY").box(20, 20, 10).translate((100, 0, 0))
    comp = cq.Compound.makeCompound([s1.val(), s2.val()])
    step_path = tmp_path / "two_body_assembly.step"
    cq.exporters.export(comp, str(step_path))

    shape = load_step_shape(step_path)
    geom = extract_step_geometry_summary(shape, file_name=step_path.name)
    assert geom["solid_count"] == 2
    assert geom["is_assembly"] is True
    assert geom["geometry_mode"] == "multi_solid_assembly"

    asm = geom["assembly_analysis"]
    assert asm["is_assembly"] is True
    assert asm["per_solid_truncated"] is False
    assert len(asm["solids"]) == 2
    assert asm["envelope_inflation_ratio"] > 2.5
    for idx, solid_info in enumerate(asm["solids"], start=1):
        assert solid_info["solid_index"] == idx
        assert math.isclose(solid_info["volume_mm3"], 4000.0, rel_tol=0.01)
        assert solid_info["face_count"] == 6

    res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=1&mode=sync",
        files={"file": (step_path.name, step_path.read_bytes(), "application/octet-stream")},
    )
    assert res.status_code == 200
    payload = res.json()["result"]
    assert payload["quotation"]["assembly_analysis"]["is_assembly"] is True
    assert len(payload["quotation"]["assembly_analysis"]["solids"]) == 2
    assert payload["validation"]["valid"] is True
    assert "assembly_summary_consistent" in payload["validation"]["checks_passed"]
    assert any("2 separate solids" in w for w in payload["warnings"])


def test_open_shell_step_without_solid_is_rejected_cleanly(tmp_path: Path):
    face = cq.Workplane("XY").rect(25, 25).extrude(1).faces(">Z").vals()[0]
    shell_step = tmp_path / "open_face.step"
    cq.exporters.export(face, str(shell_step))

    with pytest.raises(ValueError, match="without closed solid bodies"):
        load_step_shape(shell_step)


def test_zero_radius_degenerate_feature_classification_status_and_seams():
    degenerate = {
        "orientation": "TopAbs_REVERSED",
        "classification": "through_hole_candidate",
        "radius": 0.0,
        "diameter": 0.0,
        "axial_evidence": {"cylinder_length": 10.0},
        "boundaries": [],
        "adjacency": {"planar_faces": [], "planar_face_count": 2},
    }
    res_zero = interpret_cylindrical_feature(degenerate)
    assert res_zero["manufacturing_interpretation"]["classification_status"] == "unsupported"
    assert res_zero["operations"]["primary_operation"] == "manual_review_required"

    unclassified = {
        "orientation": "TopAbs_REVERSED",
        "classification": "unclassified_cylindrical_feature",
        "radius": 4.0,
        "diameter": 8.0,
        "axial_evidence": {"cylinder_length": 10.0},
        "boundaries": [],
        "adjacency": {"planar_faces": [], "planar_face_count": 1},
    }
    res_unc = interpret_cylindrical_feature(unclassified)
    assert res_unc["manufacturing_interpretation"]["classification_status"] == "unsupported"

    half_arc = math.pi * 5.0
    split_a = {
        "orientation": "TopAbs_REVERSED",
        "radius": 5.0,
        "diameter": 10.0,
        "direction": {"x": 0.0, "y": 0.0, "z": 1.0},
        "boundaries": [
            {"center": {"x": 0.0, "y": 0.0, "z": 0.0}, "radius": 5.0, "length": half_arc},
            {"center": {"x": 0.0, "y": 0.0, "z": 10.0}, "radius": 5.0, "length": half_arc},
        ],
    }
    split_b = {
        "orientation": "TopAbs_REVERSED",
        "radius": 5.0,
        "diameter": 10.0,
        "direction": {"x": 0.0, "y": 0.0, "z": 1.0},
        "boundaries": [
            {"center": {"x": 0.0, "y": 0.0, "z": 0.0}, "radius": 5.0, "length": half_arc},
            {"center": {"x": 0.0, "y": 0.0, "z": 10.0}, "radius": 5.0, "length": half_arc},
        ],
    }
    seam_groups = _annotate_coaxial_seams([split_a, split_b], DEFAULT_INTERPRETATION_CONFIG)
    assert seam_groups == 1
    assert split_a["coaxial_seam_group_id"] == "seam_group_1"
    assert split_b["coaxial_seam_group_id"] == "seam_group_1"


def test_cnc_timing_components_and_additional_process_time():
    pipeline = run_cnc_pipeline(TEST_STEP, material="aluminum_6061", quantity=1)
    base_time = pipeline["machining_time"]
    base_cycle = base_time["time_breakdown"]["cycle_time_per_part_sec"]
    assert "operation_machining_time_sec" in base_time["time_breakdown"]
    assert base_time["time_breakdown"]["additional_process_time_sec"] == 0.0
    assert base_time["time_model"]["parameter_provenance"]["additional_process_time_per_part_sec"] == "default"

    with_extra = estimate_cnc_machining_time(
        interpretation_result=pipeline["feature_interpretation"],
        part_geometry=pipeline["geometry"],
        material="aluminum_6061",
        settings={"additional_process_time_per_part_sec": 45.0},
    )
    assert with_extra["time_breakdown"]["additional_process_time_sec"] == 45.0
    assert math.isclose(
        with_extra["time_breakdown"]["cycle_time_per_part_sec"],
        base_cycle + 45.0,
        abs_tol=0.05,
    )
    assert with_extra["time_model"]["parameter_provenance"]["additional_process_time_per_part_sec"] == "configured"


def test_cost_pricing_model_markup_vs_margin_zero_rates_and_additional_cost():
    pipeline = run_cnc_pipeline(TEST_STEP, material="aluminum_6061", quantity=1)
    cnc_cost = pipeline["cost_estimate"]
    pm = cnc_cost["pricing_model"]
    assert pm["markup_basis"] == "cost_plus_markup"
    assert pm["configured_profit_markup_percent"] == 20.0
    assert math.isclose(pm["effective_gross_margin_percent"], 16.67, abs_tol=0.02)

    with_extra = estimate_cnc_cost(
        pipeline["machining_time"],
        quantity=1,
        settings={"additional_process_cost_per_part": 30.0},
    )
    assert with_extra["cost_breakdown"]["additional_process_cost_per_part"] == 30.0
    assert math.isclose(
        with_extra["cost_breakdown"]["base_cost"],
        cnc_cost["cost_breakdown"]["base_cost"] + 30.0,
        abs_tol=0.05,
    )

    zero_cnc = estimate_cnc_cost(
        pipeline["machining_time"],
        quantity=2,
        settings={
            "material_price_per_kg": 0.0,
            "machine_rate_per_hour": 0.0,
            "setup_rate_per_hour": 0.0,
            "machine_power_kw": 0.0,
            "electricity_rate_per_kwh": 0.0,
            "tooling_cost_per_tool": 0.0,
            "labor_cost_per_part": 0.0,
            "additional_process_cost_per_part": 0.0,
            "overhead_percent": 0.0,
            "profit_margin_percent": 0.0,
        },
    )
    assert zero_cnc["cost_breakdown"]["selling_price"] == 0.0
    assert zero_cnc["pricing_model"]["effective_gross_margin_percent"] == 0.0

    print_cost = estimate_printing_cost(
        {
            "print_time": "1h 0m 0s",
            "filament_weight_g": 20.0,
            "filament_length_mm": 6500.0,
        }
    )
    assert print_cost["pricing_model"]["markup_basis"] == "cost_plus_markup"
    assert math.isclose(
        print_cost["pricing_model"]["effective_gross_margin_percent"], 16.67, abs_tol=0.02
    )


def test_shared_check_bounding_envelope_behavior():
    unconfigured = check_bounding_envelope({"x": 50, "y": 40, "z": 10}, None)
    assert unconfigured["fits"] is None

    fits_rotated = check_bounding_envelope(
        {"x": 90, "y": 40, "z": 10},
        {"x": 50, "y": 100, "z": 20},
        z_locked=True,
    )
    assert fits_rotated["fits"] is True

    too_tall_z_locked = check_bounding_envelope(
        {"x": 40, "y": 30, "z": 40},
        {"x": 100, "y": 100, "z": 35},
        z_locked=True,
    )
    assert too_tall_z_locked["fits"] is False

    fits_reoriented = check_bounding_envelope(
        {"x": 40, "y": 30, "z": 40},
        {"x": 100, "y": 100, "z": 35},
        z_locked=False,
    )
    assert fits_reoriented["fits"] is True


def test_config_calibration_custom_machine_provenance_and_cnc_workflow_api():
    upd = client.put(
        "/api/v1/config",
        json={
            "cnc_cost_overrides": {
                "machine_rate_per_hour": 1200.0,
                "additional_process_cost_per_part": 25.0,
            },
            "cnc_time_overrides": {"additional_process_time_per_part_sec": 30.0},
            "cnc_interpretation_overrides": {"max_standard_drill_diameter_mm": 40.0},
            "custom_cnc_machine": {
                "machine_name": "Small Bench Mill",
                "cnc_max_envelope_mm": {"x": 30.0, "y": 30.0, "z": 20.0},
                "axes": 3,
            },
        },
    )
    assert upd.status_code == 200
    prov = upd.json()["effective_config"]["parameter_provenance"]
    assert prov["cnc_cost_settings"]["machine_rate_per_hour"] == "client_configured"
    assert prov["cnc_cost_settings"]["setup_rate_per_hour"] == "default"
    assert prov["cnc_time_settings"]["additional_process_time_per_part_sec"] == "client_configured"
    assert prov["custom_cnc_machine"]["source"] == "client_configured"

    res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=1&mode=sync",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res.status_code == 200
    payload = res.json()["result"]
    assert payload["envelope_check"]["fits"] is False
    assert payload["metadata"]["machine_spec"]["machine_name"] == "Small Bench Mill"
    assert payload["quotation"]["time_components"]["additional_process_time_sec"] == 30.0
    assert payload["cost_estimate"]["cost_breakdown"]["additional_process_cost_per_part"] == 25.0
    assert payload["quotation"]["cost_model"]["markup_basis"] == "cost_plus_markup"
    assert payload["transparency"]["parameter_provenance"]["cnc_cost_settings"]["machine_rate_per_hour"] == "client_configured"
    assert payload["validation"]["valid"] is True

    reset = client.post("/api/v1/config/reset")
    assert reset.status_code == 200
    assert reset.json()["user_overrides"] == {}
