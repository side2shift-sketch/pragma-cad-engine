import math
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from app.manufacturing.cnc.engine import run_cnc_pipeline
from app.manufacturing.intelligence.engine import (
    analyze_cad_intelligence,
    compare_manufacturing_processes,
    validate_application_intent,
    validate_intelligence_config,
)
from app.manufacturing.printing.cost import estimate_cost
from main import app
from tests.conftest import TEST_STEP, TEST_STL


client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    configure_platform_services(app, db_path=tmp_path / "intelligence.db")
    yield
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


def _sample_printing_payload(weight_g=12.0, print_time="45m 0s", quality="good", watertight=True):
    mfg_data = {
        "filament_length_mm": 4000.0,
        "filament_volume_cm3": 9.6,
        "filament_weight_g": weight_g,
        "print_time": print_time,
    }
    cost_est = estimate_cost(mfg_data)
    return {
        "status": "success",
        "engine": "PrusaSlicer",
        "geometry": {
            "dimensions_mm": {"x": 40.0, "y": 30.0, "z": 10.0},
            "volume_mm3": 11497.0,
            "surface_area_mm2": 3949.0,
        },
        "topology": {"is_watertight": watertight},
        "quality_assessment": {"quality": quality, "issues": []},
        "manufacturing_data": mfg_data,
        "cost_estimate": cost_est,
    }


def test_comparison_with_real_phase1_and_phase2_outputs():
    printing = _sample_printing_payload()
    cnc = run_cnc_pipeline(TEST_STEP, material="aluminum_6061", quantity=1)

    result = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc,
        quantity=1,
        material="aluminum_6061",
        application_intent="end_use",
    )

    assert result["status"] == "success"
    assert result["quantity"] == 1
    assert result["comparison"]["cost_comparison"]["comparable"] is True
    assert result["comparison"]["time_comparison"]["comparable"] is True
    assert len(result["comparison"]["processes"]) == 2
    assert result["suitability"]["3d_printing"]["material_compatible"] is False
    assert result["suitability"]["cnc_machining"]["material_compatible"] is True
    # Even though 3D printing is cheaper at qty=1, end-use metal disqualifies FFF polymer
    assert result["recommendation"]["process"] == "cnc_machining"
    assert result["recommendation"]["reasoning"]
    assert result["recommendation"]["sensitivity_factors"]


def test_cheaper_3d_printing_wins_for_low_qty_prototype_and_cnc_wins_after_crossover():
    # Higher filament weight / print time so CNC recurring unit cost < 3DP unit cost
    printing = _sample_printing_payload(weight_g=85.0, print_time="3h 30m")

    cnc_qty1 = run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=1)
    res_qty1 = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc_qty1,
        quantity=1,
        material="acetal_pom",
        application_intent="prototype",
    )

    crossover = res_qty1["comparison"]["cost_comparison"]["crossover_analysis"]
    assert crossover["calculable"] is True
    q_cross = crossover["crossover_quantity"]
    assert q_cross is not None and q_cross > 1
    assert res_qty1["recommendation"]["process"] == "3d_printing"

    # At quantity = q_cross + 10, CNC batch cost must be lower and CNC should win
    high_qty = q_cross + 10
    cnc_high = run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=high_qty)
    res_high = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc_high,
        quantity=high_qty,
        material="acetal_pom",
        application_intent="prototype",
    )

    assert res_high["comparison"]["cost_comparison"]["cheaper_process"] == "cnc_machining"
    assert res_high["recommendation"]["process"] == "cnc_machining"
    assert any("crosses below" in s.lower() for s in res_high["recommendation"]["sensitivity_factors"])


def test_crossover_exact_boundary_consistency():
    printing = _sample_printing_payload(weight_g=100.0, print_time="4h 0m")
    cnc_1 = run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=1)
    res_1 = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc_1,
        quantity=1,
        material="acetal_pom",
        application_intent="end_use",
    )
    q_cross = res_1["comparison"]["cost_comparison"]["crossover_analysis"]["crossover_quantity"]
    assert q_cross >= 2

    cnc_before = run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=q_cross - 1)
    res_before = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc_before,
        quantity=q_cross - 1,
        material="acetal_pom",
        application_intent="end_use",
    )
    cnc_at = run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=q_cross)
    res_at = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc_at,
        quantity=q_cross,
        material="acetal_pom",
        application_intent="end_use",
    )

    before_prices = res_before["comparison"]["cost_comparison"]["batch_selling_price"]
    at_prices = res_at["comparison"]["cost_comparison"]["batch_selling_price"]
    assert before_prices["cnc_machining"] >= before_prices["3d_printing"] - 0.1
    assert at_prices["cnc_machining"] <= at_prices["3d_printing"] + 0.1


def test_no_crossover_when_cnc_recurring_exceeds_printing_unit_cost():
    # Very cheap/fast 3D print (₹40-ish) vs stainless steel CNC recurring cost > ₹50
    printing = _sample_printing_payload(weight_g=5.0, print_time="20m 0s")
    cnc = run_cnc_pipeline(TEST_STEP, material="stainless_steel_304", quantity=1)

    result = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc,
        quantity=1,
        material="stainless_steel_304",
        application_intent="prototype",
    )

    crossover = result["comparison"]["cost_comparison"]["crossover_analysis"]
    assert crossover["calculable"] is True
    assert crossover["crossover_quantity"] is None
    assert "no cost crossover" in crossover["note"].lower()


def test_configured_printer_build_volume_disqualifies_oversized_part():
    printing = _sample_printing_payload()
    cnc = run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=1)

    result = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc,
        quantity=1,
        material="acetal_pom",
        application_intent="prototype",
        config={"printer_build_volume_mm": {"x": 25.0, "y": 25.0, "z": 25.0}},
    )

    assert result["suitability"]["3d_printing"]["feasible"] is False
    assert result["suitability"]["3d_printing"]["envelope_check"]["fits"] is False
    assert result["recommendation"]["process"] == "cnc_machining"


def test_configured_cnc_envelope_exceeded_favors_3d_printing():
    printing = _sample_printing_payload()
    cnc = run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=1)

    result = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc,
        quantity=1,
        material="acetal_pom",
        application_intent="prototype",
        config={"cnc_max_envelope_mm": {"x": 25.0, "y": 25.0, "z": 25.0}},
    )

    assert result["suitability"]["cnc_machining"]["feasible"] is False
    assert result["recommendation"]["process"] == "3d_printing"


def test_missing_or_single_sided_process_data_handling():
    printing = _sample_printing_payload()
    cnc = run_cnc_pipeline(TEST_STEP, material="aluminum_6061", quantity=1)

    only_print = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=None,
        quantity=1,
        material="acetal_pom",
    )
    assert only_print["recommendation"]["process"] == "3d_printing"
    assert only_print["recommendation"]["alternative_process"] is None
    assert only_print["comparison"]["cost_comparison"]["comparable"] is False
    assert only_print["comparison"]["cost_comparison"]["crossover_analysis"]["calculable"] is False

    only_cnc = compare_manufacturing_processes(
        printing_result={"status": "unavailable", "reason": "Slicer offline"},
        cnc_result=cnc,
        quantity=1,
        material="aluminum_6061",
    )
    assert only_cnc["recommendation"]["process"] == "cnc_machining"
    assert any("Slicer offline" in w for w in only_cnc["warnings"])

    neither = compare_manufacturing_processes(
        printing_result=None,
        cnc_result=None,
        quantity=1,
    )
    assert neither["recommendation"]["process"] == "manual_engineering_review"
    assert neither["recommendation"]["confidence"] == "low"


def test_cnc_feature_uncertainty_influences_suitability_and_confidence():
    printing = _sample_printing_payload()
    cnc = run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=1)
    # Inject ambiguous/low-confidence feature signal as produced by Phase 2 on unclear geometry
    cnc["machining_time"]["feature_estimates"][0]["requires_manual_review"] = True
    cnc["machining_time"]["feature_estimates"][0]["confidence_level"] = "low"
    cnc["feature_interpretation"]["part_summary"]["other_face_count"] = 2

    baseline = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=run_cnc_pipeline(TEST_STEP, material="acetal_pom", quantity=1),
        quantity=1,
        material="acetal_pom",
        application_intent="end_use",
    )
    uncertain = compare_manufacturing_processes(
        printing_result=printing,
        cnc_result=cnc,
        quantity=1,
        material="acetal_pom",
        application_intent="end_use",
    )

    assert (
        uncertain["suitability"]["cnc_machining"]["score"]
        < baseline["suitability"]["cnc_machining"]["score"]
    )
    assert any(
        "ambiguous" in s.lower() or "low-confidence" in s.lower()
        for s in uncertain["recommendation"]["sensitivity_factors"]
    )


def test_mismatched_cnc_quantity_rejected():
    cnc_qty5 = run_cnc_pipeline(TEST_STEP, material="aluminum_6061", quantity=5)
    with pytest.raises(ValueError, match="quantity"):
        compare_manufacturing_processes(
            printing_result=None,
            cnc_result=cnc_qty5,
            quantity=1,
            material="aluminum_6061",
        )


@pytest.mark.parametrize("bad_qty", [0, -2, 1.5, True, "5"])
def test_invalid_quantity_rejected(bad_qty):
    with pytest.raises(ValueError):
        compare_manufacturing_processes(quantity=bad_qty)


@pytest.mark.parametrize("bad_mat", ["", "titanium", 123])
def test_invalid_material_rejected(bad_mat):
    with pytest.raises(ValueError):
        compare_manufacturing_processes(material=bad_mat)


@pytest.mark.parametrize("bad_intent", ["", "aerospace", 42])
def test_invalid_application_intent_rejected(bad_intent):
    with pytest.raises(ValueError):
        validate_application_intent(bad_intent)


@pytest.mark.parametrize(
    "bad_cfg",
    [
        "not_a_dict",
        {"unknown_key": 1},
        {"printer_build_volume_mm": {"x": 100, "y": 100}},
        {"printer_build_volume_mm": {"x": -10, "y": 100, "z": 100}},
        {"low_volume_threshold": 0},
        {"low_volume_threshold": 50, "medium_volume_threshold": 10},
        {"weight_suitability": 0, "weight_cost": 0, "weight_time": 0},
    ],
)
def test_invalid_intelligence_config_rejected(bad_cfg):
    with pytest.raises(ValueError):
        validate_intelligence_config(bad_cfg)


def test_intelligence_api_rejects_invalid_inputs_and_files():
    step_bytes = TEST_STEP.read_bytes()

    bad_ext = client.post(
        "/analyze/intelligence",
        files={"file": ("model.obj", b"v 0 0 0\n", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400
    assert "STEP" in bad_ext.json()["detail"]

    empty = client.post(
        "/analyze/intelligence",
        files={"file": ("empty.step", b"", "application/octet-stream")},
    )
    assert empty.status_code == 400
    assert empty.json()["detail"] == "Uploaded file is empty."

    oversized = client.post(
        "/analyze/intelligence",
        files={"file": ("huge.step", b"A" * (25 * 1024 * 1024 + 1), "application/octet-stream")},
    )
    assert oversized.status_code == 413

    bad_mat = client.post(
        "/analyze/intelligence?material=unknown_metal",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert bad_mat.status_code == 400

    bad_qty = client.post(
        "/analyze/intelligence?quantity=0",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert bad_qty.status_code == 400

    bad_intent = client.post(
        "/analyze/intelligence?application_intent=invalid",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert bad_intent.status_code == 400


def test_intelligence_api_rejects_corrupted_cad_files():
    corrupt_step = client.post(
        "/analyze/intelligence",
        files={"file": ("broken.step", b"not a valid step", "application/octet-stream")},
    )
    assert corrupt_step.status_code == 400

    corrupt_stl = client.post(
        "/analyze/intelligence",
        files={"file": ("broken.stl", b"not a valid stl", "application/octet-stream")},
    )
    assert corrupt_stl.status_code == 400


def test_intelligence_api_step_upload_succeeds(tmp_path):
    part = (
        cq.Workplane("XY")
        .box(60, 40, 12)
        .faces(">Z")
        .workplane()
        .cboreHole(6, 12, 4)
        .val()
    )
    step_file = tmp_path / "bracket.step"
    cq.exporters.export(part, str(step_file))

    response = client.post(
        "/analyze/intelligence?material=aluminum_6061&quantity=5&application_intent=end_use",
        files={
            "file": (
                "bracket.step",
                step_file.read_bytes(),
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert data["input"]["filename"] == "bracket.step"
    assert data["input"]["format"] == "STEP"
    assert data["quantity"] == 5
    assert data["recommendation"]["process"] == "cnc_machining"
    assert data["suitability"]["cnc_machining"]["available"] is True
    assert data["uncertainties"]


def test_intelligence_api_step_and_stl_with_prusaslicer():
    # Runs full dual-engine STEP comparison when PrusaSlicer CLI is accessible,
    # and gracefully verifies STL single-engine handling too.
    res_step = client.post(
        "/analyze/intelligence?material=acetal_pom&quantity=1&application_intent=prototype",
        files={
            "file": (
                TEST_STEP.name,
                TEST_STEP.read_bytes(),
                "application/octet-stream",
            )
        },
    )
    assert res_step.status_code == 200
    step_data = res_step.json()
    assert step_data["suitability"]["cnc_machining"]["available"] is True
    if step_data["suitability"]["3d_printing"]["available"]:
        assert step_data["comparison"]["cost_comparison"]["comparable"] is True
        assert step_data["comparison"]["time_comparison"]["comparable"] is True

    if TEST_STL.exists():
        res_stl = client.post(
            "/analyze/intelligence?material=acetal_pom&quantity=2&application_intent=prototype",
            files={
                "file": (
                    TEST_STL.name,
                    TEST_STL.read_bytes(),
                    "application/octet-stream",
                )
            },
        )
        assert res_stl.status_code == 200
        stl_data = res_stl.json()
        assert stl_data["input"]["format"] == "STL"
        assert stl_data["suitability"]["cnc_machining"]["available"] is False
        assert any("STEP" in w for w in stl_data["warnings"])
