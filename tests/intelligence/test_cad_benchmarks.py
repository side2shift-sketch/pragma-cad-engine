from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from app.core.shop_profiles import (
    get_shop_profile,
    list_shop_profiles,
    validate_shop_profile_name,
)
from benchmarks.cad_validation import run_benchmark_suite
from main import app
from tests.conftest import TEST_STEP


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    configure_platform_services(app, db_path=tmp_path / "benchmarks.db")
    yield
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


client = TestClient(app)


def test_shop_profiles_catalog_and_validation():
    profiles = list_shop_profiles()
    assert set(profiles) == {
        "standard_workshop",
        "prototype_lab",
        "production_job_shop",
    }

    proto = get_shop_profile("prototype_lab")
    prod = get_shop_profile("production_job_shop")
    assert proto["time_settings"]["base_job_setup_min"] < prod["time_settings"]["base_job_setup_min"]
    assert proto["cost_settings"]["machine_rate_per_hour"] < prod["cost_settings"]["machine_rate_per_hour"]
    assert proto["cnc_max_envelope_mm"]["x"] < prod["cnc_max_envelope_mm"]["x"]

    with pytest.raises(ValueError):
        validate_shop_profile_name("")
    with pytest.raises(ValueError, match="Unsupported shop_profile"):
        validate_shop_profile_name("aerospace_mega_fab")


def test_intelligence_profiles_api_and_profile_parameter():
    res_profiles = client.get("/analyze/intelligence/profiles")
    assert res_profiles.status_code == 200
    assert "standard_workshop" in res_profiles.json()["profiles"]

    step_bytes = TEST_STEP.read_bytes()
    res_bad = client.post(
        "/analyze/intelligence?shop_profile=invalid_profile",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert res_bad.status_code == 400
    assert "Unsupported shop_profile" in res_bad.json()["detail"]

    res_proto = client.post(
        "/analyze/intelligence?material=aluminum_6061&quantity=1&shop_profile=prototype_lab",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    res_prod = client.post(
        "/analyze/intelligence?material=aluminum_6061&quantity=1&shop_profile=production_job_shop",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert res_proto.status_code == 200
    assert res_prod.status_code == 200

    proto_data = res_proto.json()
    prod_data = res_prod.json()
    assert proto_data["shop_profile"]["key"] == "prototype_lab"
    assert prod_data["shop_profile"]["key"] == "production_job_shop"
    # Prototype lab has lower single-unit setup time/cost than production job shop
    assert (
        proto_data["comparison"]["processes"][1]["summary"]["setup_time_sec"]
        < prod_data["comparison"]["processes"][1]["summary"]["setup_time_sec"]
    )


def test_realistic_cad_benchmark_suite(tmp_path):
    results_by_case = {
        item["case"]: item["result"]
        for item in run_benchmark_suite(output_dir=tmp_path)
    }

    assert len(results_by_case) == 6

    # 1. Mounting bracket (aluminum, end-use, qty 10)
    bracket = results_by_case["mounting_bracket_alu"]
    bracket_cnc = bracket["comparison"]["processes"][1]["summary"]
    assert "counterboring" in bracket_cnc["operations"]
    assert "drilling" in bracket_cnc["operations"]
    assert bracket["recommendation"]["process"] == "cnc_machining"

    # 2. Manifold block (mild steel, cross-holes + blind port, multi-setup)
    manifold = results_by_case["manifold_block_steel"]
    manifold_cnc = manifold["comparison"]["processes"][1]["summary"]
    assert manifold_cnc["multi_setup_required"] is True
    assert manifold_cnc["distinct_axis_count"] >= 2
    assert manifold["recommendation"]["process"] == "cnc_machining"

    # 3. Stepped brass bushing (hollow coaxial turned sleeve)
    bushing = results_by_case["stepped_bushing_brass"]
    bushing_cnc = bushing["comparison"]["processes"][1]["summary"]
    assert bushing_cnc["is_coaxial_part"] is True
    assert bushing_cnc["has_bulk_milling"] is False
    assert "turning" in bushing_cnc["operations"]
    assert bushing["recommendation"]["process"] == "cnc_machining"

    # 4. Prototype enclosure plate (acetal POM, qty 1)
    proto_plate = results_by_case["prototype_enclosure_plate"]
    proto_cnc = proto_plate["comparison"]["processes"][1]["summary"]
    assert "profile_milling" in proto_cnc["operations"]
    assert "drilling" in proto_cnc["operations"]
    assert proto_cnc["unit_selling_price"] > 0

    # 5. Oversized fixture plate (300x240x20 exceeds standard 250x210x210 printer)
    oversized = results_by_case["oversized_fixture_plate"]
    assert oversized["suitability"]["cnc_machining"]["envelope_check"]["fits"] is True
    assert oversized["recommendation"]["process"] == "cnc_machining"
    if oversized["suitability"]["3d_printing"]["available"]:
        assert oversized["suitability"]["3d_printing"]["feasible"] is False
        assert oversized["suitability"]["3d_printing"]["envelope_check"]["fits"] is False

    # 6. Conical drilled stainless flange (large bore + conical-tip blind holes)
    flange = results_by_case["conical_drilled_flange"]
    flange_cnc = flange["comparison"]["processes"][1]["summary"]
    assert "boring" in flange_cnc["operations"]
    assert "drilling" in flange_cnc["operations"]
    assert flange["recommendation"]["process"] == "cnc_machining"
