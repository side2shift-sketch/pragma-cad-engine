from typing import Any


def create_manufacturing_result(
    *,
    process: str,
    engine: str,
    status: str = "success",
    input_data: dict[str, Any] | None = None,
    analysis: dict[str, Any] | None = None,
    manufacturing_data: dict[str, Any] | None = None,
    cost_estimate: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    """
    Create a standardized result from a manufacturing engine.

    This contract allows different manufacturing processes
    (3D printing, CNC machining, etc.) to return results
    in a consistent structure.
    """

    return {
        "process": process,
        "engine": engine,
        "status": status,
        "input": input_data or {},
        "analysis": analysis or {},
        "manufacturing_data": manufacturing_data or {},
        "cost_estimate": cost_estimate or {},
        "warnings": warnings or [],
    }
