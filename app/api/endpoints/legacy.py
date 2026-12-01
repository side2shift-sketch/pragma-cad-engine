from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, File, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from app.core.shop_profiles import list_shop_profiles, validate_shop_profile_name
from app.manufacturing.cnc.cost import CNC_MATERIAL_RATES, validate_quantity
from app.manufacturing.cnc.engine import (
    analyze_step_geometry_and_features,
    run_cnc_pipeline,
)
from app.manufacturing.cnc.timing import (
    MATERIAL_MACHINABILITY_PRESETS,
    validate_material,
)
from app.manufacturing.intelligence.engine import (
    analyze_cad_intelligence,
    validate_application_intent,
)
from app.manufacturing.printing.analysis import (
    analyze_topology,
    assess_mesh_quality,
    extract_stl_geometry,
    load_stl_mesh_from_bytes,
)
from app.manufacturing.printing.cost import estimate_cost
from app.manufacturing.printing.slicer import slice_stl
from app.manufacturing.shared.contracts import create_manufacturing_result
from app.manufacturing.shared.file_validation import read_and_validate_upload


router = APIRouter(tags=["Legacy Phase 1-3 Endpoints"])


@router.get("/")
def home():
    return {
        "message": "Pragma CAD Engine is running",
        "status": "online",
        "version": "0.3.0",
    }


@router.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "pragma-cad-engine",
    }


@router.post("/analyze/stl")
async def analyze_stl(file: UploadFile = File(...)):
    filename, _, file_bytes = await read_and_validate_upload(
        file,
        allowed_suffixes={".stl"},
        unsupported_detail="Only STL files are supported currently.",
    )

    try:
        mesh = load_stl_mesh_from_bytes(file_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    geometry = extract_stl_geometry(mesh)
    topology = analyze_topology(mesh)
    quality_assessment = assess_mesh_quality(topology)

    return {
        "status": "success",
        "filename": filename,
        "file_size_bytes": len(file_bytes),
        "file_size_mb": round(len(file_bytes) / (1024 * 1024), 3),
        "format": "STL",
        "units_assumption": "millimeters",
        "geometry": geometry,
        "topology": topology,
        "quality_assessment": quality_assessment,
    }


@router.post("/analyze/print")
async def analyze_print(file: UploadFile = File(...)):
    filename, _, file_bytes = await read_and_validate_upload(
        file,
        allowed_suffixes={".stl"},
        unsupported_detail="Only STL files are supported currently.",
    )

    try:
        with TemporaryDirectory(prefix="pragma_print_") as temp_dir:
            temp_path = Path(temp_dir)
            stl_path = temp_path / "input.stl"
            gcode_path = temp_path / "output.gcode"
            stl_path.write_bytes(file_bytes)

            slicer_result = await run_in_threadpool(slice_stl, stl_path, gcode_path)
            cost_estimate = estimate_cost(slicer_result["manufacturing_data"])

            manufacturing_result = create_manufacturing_result(
                process="3d_printing",
                engine=slicer_result["engine"],
                status="success",
                input_data={
                    "filename": filename,
                    "format": "STL",
                    "file_size_bytes": len(file_bytes),
                    "file_size_mb": round(len(file_bytes) / (1024 * 1024), 3),
                },
                manufacturing_data=slicer_result["manufacturing_data"],
                cost_estimate=cost_estimate,
            )

            return {
                "manufacturing_result": manufacturing_result,
                "status": "success",
                "filename": filename,
                "file_size_bytes": len(file_bytes),
                "file_size_mb": round(len(file_bytes) / (1024 * 1024), 3),
                "format": "STL",
                "engine": slicer_result["engine"],
                "gcode_generated": slicer_result["gcode_generated"],
                "manufacturing_data": slicer_result["manufacturing_data"],
                "cost_estimate": cost_estimate,
            }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Print analysis failed: {str(exc)}",
        )


@router.get("/analyze/cnc/materials")
def list_cnc_materials():
    """List supported CNC material presets with machinability and baseline cost data."""

    materials = {
        key: {
            "label": rate_info["label"],
            "machinability_factor": MATERIAL_MACHINABILITY_PRESETS[key][
                "machinability_factor"
            ],
            "density_g_per_cm3": rate_info["density_g_per_cm3"],
            "stock_price_per_kg_inr": rate_info["stock_price_per_kg_inr"],
        }
        for key, rate_info in CNC_MATERIAL_RATES.items()
    }
    return {"materials": materials}


@router.post("/analyze/step")
async def analyze_step(file: UploadFile = File(...)):
    """Analyze STEP geometry and interpret cylindrical CNC machining features."""

    filename, suffix, file_bytes = await read_and_validate_upload(
        file,
        allowed_suffixes={".step", ".stp"},
        unsupported_detail="Only STEP (.step, .stp) files are supported.",
    )

    try:
        with TemporaryDirectory(prefix="pragma_step_") as temp_dir:
            step_path = Path(temp_dir) / f"input{suffix}"
            step_path.write_bytes(file_bytes)

            analysis = await run_in_threadpool(
                analyze_step_geometry_and_features,
                step_path,
            )

            return {
                "status": "success",
                "filename": filename,
                "file_size_bytes": len(file_bytes),
                "file_size_mb": round(len(file_bytes) / (1024 * 1024), 3),
                "format": "STEP",
                "units_assumption": "millimeters",
                "geometry": analysis["geometry"],
                "feature_interpretation": analysis["feature_interpretation"],
            }
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unable to read STEP file: {str(exc)}",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"STEP analysis failed: {str(exc)}",
        )


@router.post("/analyze/cnc")
async def analyze_cnc(
    file: UploadFile = File(...),
    material: str = "aluminum_6061",
    quantity: int = 1,
):
    """Run the Phase 2 CNC analysis pipeline on an uploaded STEP file."""

    try:
        material_key, _ = validate_material(material)
        validated_qty = validate_quantity(quantity)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    filename, suffix, file_bytes = await read_and_validate_upload(
        file,
        allowed_suffixes={".step", ".stp"},
        unsupported_detail="Only STEP (.step, .stp) files are supported.",
    )

    try:
        with TemporaryDirectory(prefix="pragma_cnc_") as temp_dir:
            step_path = Path(temp_dir) / f"input{suffix}"
            step_path.write_bytes(file_bytes)

            pipeline_result = await run_in_threadpool(
                run_cnc_pipeline,
                step_path,
                material_key,
                validated_qty,
            )

            geometry = pipeline_result["geometry"]
            interpretation = pipeline_result["feature_interpretation"]
            machining_time = pipeline_result["machining_time"]
            cost_estimate = pipeline_result["cost_estimate"]
            warnings = pipeline_result["warnings"]

            operations = list(
                interpretation["operation_summary"][
                    "primary_operation_counts"
                ].keys()
            )

            manufacturing_result = create_manufacturing_result(
                process="cnc_machining",
                engine="Pragma CNC Engine",
                status="success",
                input_data={
                    "filename": filename,
                    "format": "STEP",
                    "file_size_bytes": len(file_bytes),
                    "file_size_mb": round(len(file_bytes) / (1024 * 1024), 3),
                    "material": material_key,
                    "quantity": validated_qty,
                },
                analysis={
                    "geometry": geometry,
                    "part_summary": interpretation["part_summary"],
                    "interpreted_features": interpretation["interpreted_features"],
                    "operation_summary": interpretation["operation_summary"],
                },
                manufacturing_data={
                    "estimation_mode": machining_time["estimation_mode"],
                    "material": machining_time["material"],
                    "quantity": validated_qty,
                    "operations": operations,
                    "setup_summary": machining_time["setup_summary"],
                    "stock_and_bulk_summary": machining_time["stock_and_bulk_summary"],
                    "time_breakdown": machining_time["time_breakdown"],
                    "feature_estimates": machining_time["feature_estimates"],
                    "uncertainty_range": machining_time["uncertainty_range"],
                },
                cost_estimate=cost_estimate,
                warnings=warnings,
            )

            return {
                "manufacturing_result": manufacturing_result,
                "status": "success",
                "filename": filename,
                "file_size_bytes": len(file_bytes),
                "file_size_mb": round(len(file_bytes) / (1024 * 1024), 3),
                "format": "STEP",
                "engine": "Pragma CNC Engine",
                "geometry": geometry,
                "feature_interpretation": interpretation,
                "machining_time": machining_time,
                "cost_estimate": cost_estimate,
            }
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unable to read STEP file: {str(exc)}",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"CNC analysis failed: {str(exc)}",
        )


@router.get("/analyze/intelligence/profiles")
def get_intelligence_profiles():
    """List calibrated shop and machine capability profiles."""

    return {"profiles": list_shop_profiles()}


@router.post("/analyze/intelligence")
async def analyze_intelligence(
    file: UploadFile = File(...),
    material: str = "aluminum_6061",
    quantity: int = 1,
    application_intent: str = "end_use",
    shop_profile: str | None = None,
):
    """Run Phase 3 cross-process Manufacturing Intelligence on a STEP or STL file."""

    try:
        material_key, _ = validate_material(material)
        validated_qty = validate_quantity(quantity)
        validated_intent = validate_application_intent(application_intent)
        validated_profile = (
            validate_shop_profile_name(shop_profile)
            if shop_profile is not None
            else None
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    filename, suffix, file_bytes = await read_and_validate_upload(
        file,
        allowed_suffixes={".step", ".stp", ".stl"},
        unsupported_detail="Only STEP (.step, .stp) and STL (.stl) files are supported.",
    )

    try:
        with TemporaryDirectory(prefix="pragma_intel_") as temp_dir:
            cad_path = Path(temp_dir) / f"input{suffix}"
            cad_path.write_bytes(file_bytes)

            result = await run_in_threadpool(
                analyze_cad_intelligence,
                cad_path,
                material_key,
                validated_qty,
                validated_intent,
                None,
                validated_profile,
            )

            result["input"]["filename"] = filename
            result["input"]["file_size_bytes"] = len(file_bytes)
            result["input"]["file_size_mb"] = round(
                len(file_bytes) / (1024 * 1024), 3
            )
            return result
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unable to read CAD file: {str(exc)}",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Manufacturing intelligence analysis failed: {str(exc)}",
        )
