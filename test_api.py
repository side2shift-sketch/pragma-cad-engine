
import sys
from pathlib import Path

APP_DIR = Path(__file__).parent / "venv"
sys.path.insert(0, str(APP_DIR))

import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)

TEST_STL = Path(
    r"C:\Freelancing\Websites\Pragma\Content"
    r"\pragma_test_washer_40x10x8mm.stl"
)


def test_home_endpoint():
    response = client.get("/")

    assert response.status_code == 200

    data = response.json()

    assert data["message"] == "Pragma CAD Engine is running"
    assert data["status"] == "online"
    assert data["version"] == "0.3.0"


def test_health_endpoint():
    response = client.get("/health")

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "healthy"
    assert data["service"] == "pragma-cad-engine"


def test_print_endpoint_rejects_non_stl():
    response = client.post(
        "/analyze/print",
        files={
            "file": (
                "invalid_model.obj",
                b"This is not an STL file",
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Only STL files are supported currently."
    )


def test_print_endpoint_rejects_empty_file():
    response = client.post(
        "/analyze/print",
        files={
            "file": (
                "empty_model.stl",
                b"",
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Uploaded file is empty."


def test_print_endpoint_rejects_oversized_file():
    oversized_file = b"A" * (25 * 1024 * 1024 + 1)

    response = client.post(
        "/analyze/print",
        files={
            "file": (
                "large_model.stl",
                oversized_file,
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 413
    assert response.json()["detail"] == (
        "File size exceeds the 25 MB limit."
    )


def test_stl_endpoint_rejects_corrupted_file():
    response = client.post(
        "/analyze/stl",
        files={
            "file": (
                "broken.stl",
                b"This is not valid STL geometry",
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 400


def test_print_endpoint_successful_stl():
    # Confirm test STL exists
    assert TEST_STL.exists(), (
        f"Test STL not found: {TEST_STL}"
    )

    # Load real STL bytes
    stl_bytes = TEST_STL.read_bytes()

    # Upload the STL through the API
    response = client.post(
        "/analyze/print",
        files={
            "file": (
                TEST_STL.name,
                stl_bytes,
                "application/octet-stream",
            )
        },
    )

    # HTTP request must succeed
    assert response.status_code == 200

    data = response.json()

    # Response status
    assert data["status"] == "success"

    # File information
    assert data["filename"] == TEST_STL.name
    assert data["format"] == "STL"

    # Slicer information
    assert data["engine"] == "PrusaSlicer"
    assert data["gcode_generated"] is True

    # Manufacturing metadata
    manufacturing = data["manufacturing_data"]

    assert manufacturing["filament_length_mm"] > 0
    assert manufacturing["filament_volume_cm3"] > 0
    assert manufacturing["filament_weight_g"] > 0
    assert manufacturing["print_time"]

    # Cost estimate
    cost = data["cost_estimate"]

    assert isinstance(cost, dict)
    assert cost
    assert cost["cost_breakdown"]["selling_price"] > 0
        # Standardized manufacturing contract
    manufacturing_result = data["manufacturing_result"]

    assert manufacturing_result["process"] == "3d_printing"
    assert manufacturing_result["engine"] == "PrusaSlicer"
    assert manufacturing_result["status"] == "success"

    # Contract input data
    assert manufacturing_result["input"]["filename"] == TEST_STL.name
    assert manufacturing_result["input"]["format"] == "STL"

    # Contract manufacturing data
    assert manufacturing_result["manufacturing_data"]["filament_weight_g"] > 0
    assert manufacturing_result["manufacturing_data"]["print_time"]

    # Contract cost estimate
    contract_cost = manufacturing_result["cost_estimate"]

    assert contract_cost["cost_breakdown"]["selling_price"] > 0

    # Verify contract and legacy response contain the same cost
    assert (
        contract_cost["cost_breakdown"]["selling_price"]
        == cost["cost_breakdown"]["selling_price"]
    )
