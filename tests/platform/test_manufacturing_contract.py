from app.manufacturing.shared.contracts import create_manufacturing_result


def test_creates_standard_result():
    result = create_manufacturing_result(
        process="3d_printing",
        engine="PrusaSlicer",
    )

    assert result["process"] == "3d_printing"
    assert result["engine"] == "PrusaSlicer"
    assert result["status"] == "success"


def test_default_fields_are_present():
    result = create_manufacturing_result(
        process="cnc_machining",
        engine="Pragma CNC Engine",
    )

    assert result["input"] == {}
    assert result["analysis"] == {}
    assert result["manufacturing_data"] == {}
    assert result["cost_estimate"] == {}
    assert result["warnings"] == []


def test_custom_data_is_preserved():
    result = create_manufacturing_result(
        process="3d_printing",
        engine="PrusaSlicer",
        manufacturing_data={"filament_weight_g": 5.89},
        cost_estimate={"selling_price": 85.10},
    )

    assert result["manufacturing_data"]["filament_weight_g"] == 5.89
    assert result["cost_estimate"]["selling_price"] == 85.10


def test_cnc_result_structure():
    result = create_manufacturing_result(
        process="cnc_machining",
        engine="Pragma CNC Engine",
        input_data={"filename": "part.step"},
        analysis={"volume_mm3": 15000},
        manufacturing_data={
            "material": "Aluminum",
            "operations": ["facing", "pocketing", "drilling"],
        },
        cost_estimate={"total_cost": 450.0},
        warnings=["Tool accessibility requires review"],
    )

    assert result["process"] == "cnc_machining"
    assert result["input"]["filename"] == "part.step"
    assert result["analysis"]["volume_mm3"] == 15000
    assert len(result["manufacturing_data"]["operations"]) == 3
    assert result["cost_estimate"]["total_cost"] == 450.0
    assert result["warnings"][0] == "Tool accessibility requires review"


def test_custom_status():
    result = create_manufacturing_result(
        process="cnc_machining",
        engine="Pragma CNC Engine",
        status="failed",
    )

    assert result["status"] == "failed"