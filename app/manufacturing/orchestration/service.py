from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import cadquery as cq

from app.core.config import (
    resolve_analysis_settings,
    resolve_printing_workflow_settings,
)
from app.core.database import PlatformStorage, utc_now_iso
from app.manufacturing.cnc.engine import (
    extract_step_geometry_summary,
    load_step_shape,
    run_cnc_pipeline,
    run_cnc_workflow,
)
from app.manufacturing.intelligence.engine import compare_manufacturing_processes
from app.manufacturing.printing.analysis import (
    analyze_topology,
    assess_mesh_quality,
    extract_stl_geometry,
    load_stl_mesh_from_path,
)
from app.manufacturing.printing.cost import estimate_cost
from app.manufacturing.printing.engine import run_printing_workflow
from app.manufacturing.printing.slicer import PRUSA_SLICER, slice_stl
from app.manufacturing.shared.file_validation import (
    sanitize_error_message,
    validate_cad_upload_bytes,
)
from app.manufacturing.shared.schemas import (
    build_cnc_workflow_result,
    build_printing_workflow_result,
    build_unified_platform_result,
)


def get_engine_capabilities() -> dict[str, Any]:
    """Report live runtime availability and capabilities of Phase 1–3 engines."""

    prusa_available = PRUSA_SLICER.exists()
    return {
        "supported_formats": ["STL", "STEP", "STP"],
        "max_file_size_mb": 25,
        "engines": {
            "3d_printing": {
                "name": "PrusaSlicer + Trimesh + Pragma Printing Cost Engine",
                "available": prusa_available,
                "supported_inputs": ["STL"],
                "slicer_executable_present": prusa_available,
            },
            "cnc_machining": {
                "name": "CadQuery/OpenCascade + Pragma CNC Engine",
                "available": True,
                "supported_inputs": ["STEP", "STP"],
            },
            "manufacturing_intelligence": {
                "name": "Pragma Deterministic Decision Engine",
                "available": True,
                "supported_inputs": ["STL", "STEP", "STP"],
            },
        },
    }


def _run_printing_for_comparison(
    stl_path: Path,
    printing_cost_settings: dict[str, Any] | None,
) -> dict[str, Any]:
    """Run Phase 1 STL analysis + PrusaSlicer for intelligence comparison."""

    mesh = load_stl_mesh_from_path(stl_path)
    geometry = extract_stl_geometry(mesh)
    topology = analyze_topology(mesh)
    quality_assessment = assess_mesh_quality(topology)

    with TemporaryDirectory(prefix="pragma_plat_gcode_") as gcode_dir:
        gcode_path = Path(gcode_dir) / "output.gcode"
        try:
            slicer_result = slice_stl(stl_path, gcode_path)
            cost_estimate = estimate_cost(
                slicer_result["manufacturing_data"],
                settings=printing_cost_settings,
            )
        except Exception as exc:
            return {
                "status": "unavailable",
                "reason": sanitize_error_message(
                    f"PrusaSlicer execution failed or is unavailable: {exc}"
                ),
                "geometry": geometry,
                "topology": topology,
                "quality_assessment": quality_assessment,
            }

    return {
        "status": "success",
        "engine": slicer_result["engine"],
        "geometry": geometry,
        "topology": topology,
        "quality_assessment": quality_assessment,
        "manufacturing_data": slicer_result["manufacturing_data"],
        "cost_estimate": cost_estimate,
    }


class UnifiedAnalysisOrchestrator:
    """
    Coordinates validation, separated 3D Printing & CNC Machining workflows,
    Manufacturing Intelligence comparison, job lifecycle tracking, and SQLite
    persistence.
    """

    def __init__(self, storage: PlatformStorage, max_workers: int = 2):
        self.storage = storage
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="pragma_job",
        )

    def _submit_job(
        self,
        *,
        workflow: str,
        file_info: dict[str, Any],
        file_bytes: bytes,
        config_snapshot: dict[str, Any],
        resolved: dict[str, Any],
        project_id: str | None,
        mode: str,
    ) -> dict[str, Any]:
        if mode not in {"sync", "async"}:
            raise ValueError("Execution mode must be 'sync' or 'async'.")

        job = self.storage.create_job(
            original_filename=file_info["filename"],
            file_type=file_info["file_type"],
            file_size_bytes=file_info["file_size_bytes"],
            file_hash=file_info["file_hash"],
            config=config_snapshot,
            workflow=workflow,
            project_id=project_id,
        )

        if mode == "sync":
            return self._execute_job(
                job["job_id"], workflow, file_info, file_bytes, resolved
            )

        self._executor.submit(
            self._execute_job,
            job["job_id"],
            workflow,
            file_info,
            file_bytes,
            resolved,
        )
        return job

    def submit_printing_analysis(
        self,
        *,
        filename: str | None,
        file_bytes: bytes,
        material: str | None = None,
        quantity: int | None = None,
        printer_profile: str | None = None,
        project_id: str | None = None,
        mode: str = "sync",
    ) -> dict[str, Any]:
        """Submit a dedicated 3D Printing STL analysis job."""

        file_info = validate_cad_upload_bytes(
            filename,
            file_bytes,
            allowed_extensions={".stl"},
            unsupported_message="3D Printing workflow supports STL (.stl) files only.",
        )
        resolved = resolve_printing_workflow_settings(
            self.storage,
            material=material,
            quantity=quantity,
            printer_profile=printer_profile,
        )
        return self._submit_job(
            workflow="3d_printing",
            file_info=file_info,
            file_bytes=file_bytes,
            config_snapshot={
                "workflow": "3d_printing",
                "material": resolved["material"],
                "quantity": resolved["quantity"],
                "printer_profile": resolved["printer_profile"],
            },
            resolved=resolved,
            project_id=project_id,
            mode=mode,
        )

    def submit_cnc_analysis(
        self,
        *,
        filename: str | None,
        file_bytes: bytes,
        material: str | None = None,
        quantity: int | None = None,
        shop_profile: str | None = None,
        project_id: str | None = None,
        stock_type: str | None = None,
        stock_dimensions: dict[str, Any] | None = None,
        stock_price_per_kg: float | None = None,
        machine_id: str | None = None,
        assembly_plan: dict[str, Any] | None = None,
        parameter_overrides: dict[str, Any] | None = None,
        mode: str = "sync",
    ) -> dict[str, Any]:
        """Submit a dedicated CNC Machining STEP/STP analysis job."""

        from app.manufacturing.cnc.parameters import validate_parameter_overrides

        file_info = validate_cad_upload_bytes(
            filename,
            file_bytes,
            allowed_extensions={".step", ".stp"},
            unsupported_message="CNC Machining workflow requires STEP (.step, .stp) CAD files.",
        )
        if assembly_plan is not None:
            if not isinstance(assembly_plan, dict):
                raise ValueError("'assembly_plan' must be a JSON object.")
            mode_val = assembly_plan.get("classification_mode")
            if mode_val not in {
                "one_solid_per_part",
                "custom_groups",
                "uncertain_manual_review",
            }:
                raise ValueError(
                    "Unsupported assembly classification_mode; expected 'one_solid_per_part', "
                    "'custom_groups', or 'uncertain_manual_review'."
                )
        cleaned_param_ovr = validate_parameter_overrides(parameter_overrides)
        resolved = resolve_analysis_settings(
            self.storage,
            material=material,
            quantity=quantity,
            shop_profile=shop_profile,
            stock_type=stock_type,
            stock_dimensions=stock_dimensions,
            stock_price_per_kg=stock_price_per_kg,
            machine_id=machine_id,
        )
        resolved["assembly_plan"] = assembly_plan
        resolved["parameter_overrides"] = cleaned_param_ovr or None
        selected_machine = resolved.get("selected_machine_profile")
        return self._submit_job(
            workflow="cnc_machining",
            file_info=file_info,
            file_bytes=file_bytes,
            config_snapshot={
                "workflow": "cnc_machining",
                "material": resolved["material"],
                "quantity": resolved["quantity"],
                "shop_profile": resolved["shop_profile"],
                "machine_id": selected_machine["machine_id"] if selected_machine else None,
                "stock_type": resolved.get("stock_type"),
                "stock_dimensions": resolved.get("stock_dimensions"),
                "stock_price_per_kg": resolved.get("stock_price_per_kg"),
                "has_assembly_plan": assembly_plan is not None,
                "has_parameter_overrides": bool(cleaned_param_ovr),
            },
            resolved=resolved,
            project_id=project_id,
            mode=mode,
        )

    def submit_analysis(
        self,
        *,
        filename: str | None,
        file_bytes: bytes,
        material: str | None = None,
        quantity: int | None = None,
        application_intent: str | None = None,
        shop_profile: str | None = None,
        project_id: str | None = None,
        stock_type: str | None = None,
        stock_dimensions: dict[str, Any] | None = None,
        stock_price_per_kg: float | None = None,
        mode: str = "sync",
    ) -> dict[str, Any]:
        """Submit a cross-process Manufacturing Intelligence comparison job."""

        file_info = validate_cad_upload_bytes(filename, file_bytes)
        resolved = resolve_analysis_settings(
            self.storage,
            material=material,
            quantity=quantity,
            application_intent=application_intent,
            shop_profile=shop_profile,
            stock_type=stock_type,
            stock_dimensions=stock_dimensions,
            stock_price_per_kg=stock_price_per_kg,
        )
        return self._submit_job(
            workflow="intelligence",
            file_info=file_info,
            file_bytes=file_bytes,
            config_snapshot={
                "workflow": "intelligence",
                "material": resolved["material"],
                "quantity": resolved["quantity"],
                "application_intent": resolved["application_intent"],
                "shop_profile": resolved["shop_profile"],
                "stock_type": resolved.get("stock_type"),
                "stock_dimensions": resolved.get("stock_dimensions"),
            },
            resolved=resolved,
            project_id=project_id,
            mode=mode,
        )

    def _execute_job(
        self,
        job_id: str,
        workflow: str,
        file_info: dict[str, Any],
        file_bytes: bytes,
        resolved: dict[str, Any],
    ) -> dict[str, Any]:
        """Dispatch job to the matching workflow runner with honest stage tracking."""

        existing = self.storage.get_job(job_id, include_result=False)
        if existing and existing["status"] == "cancelled":
            return existing

        completed_stages: list[str] = []
        current_stage = "validating_input"
        started_at = utc_now_iso()

        try:
            self.storage.update_job_stage(
                job_id,
                status="processing",
                current_stage=current_stage,
                completed_stages=completed_stages,
                started_at=started_at,
            )

            suffix = file_info["suffix"]
            with TemporaryDirectory(prefix="pragma_job_") as work_dir:
                cad_path = Path(work_dir) / f"input{suffix}"
                cad_path.write_bytes(file_bytes)
                completed_stages.append("validating_input")

                if workflow == "3d_printing":
                    current_stage = "analyzing_mesh"
                    self.storage.update_job_stage(
                        job_id,
                        status="processing",
                        current_stage=current_stage,
                        completed_stages=completed_stages,
                    )
                    # Run full dedicated printing workflow (mesh -> slicer -> cost)
                    current_stage = "running_3d_printing_engine"
                    self.storage.update_job_stage(
                        job_id,
                        status="processing",
                        current_stage=current_stage,
                        completed_stages=completed_stages,
                    )
                    printing_data = run_printing_workflow(
                        cad_path,
                        material=resolved["material"],
                        quantity=resolved["quantity"],
                        printer_profile=resolved["printer_profile"],
                        cost_settings=resolved["printing_cost_settings"],
                    )
                    completed_stages.extend(
                        ["analyzing_mesh", "running_3d_printing_engine", "finalizing"]
                    )
                    snapshot = self.storage.get_job(job_id, include_result=False)
                    snapshot["status"] = "completed"
                    snapshot["current_stage"] = "completed"
                    snapshot["completed_stages"] = list(completed_stages)

                    result = build_printing_workflow_result(
                        job_record=snapshot,
                        file_info=file_info,
                        printing_data=printing_data,
                        parameter_provenance=resolved.get("parameter_provenance"),
                    )
                    return self.storage.complete_job(
                        job_id,
                        result=result,
                        completed_stages=completed_stages,
                        recommended_process="3d_printing",
                        confidence=None,
                    )

                if workflow == "cnc_machining":
                    current_stage = "running_cnc_engine"
                    self.storage.update_job_stage(
                        job_id,
                        status="processing",
                        current_stage=current_stage,
                        completed_stages=completed_stages,
                    )
                    cnc_data = run_cnc_workflow(
                        cad_path,
                        material=resolved["material"],
                        quantity=resolved["quantity"],
                        shop_profile=(
                            resolved["shop_profile"]["key"]
                            if resolved["shop_profile"]
                            else None
                        ),
                        custom_cnc_machine=resolved.get("custom_cnc_machine"),
                        interpretation_config=resolved.get("cnc_interpretation_config"),
                        time_settings=resolved["cnc_time_settings"],
                        cost_settings=resolved["cnc_cost_settings"],
                        stock_type=resolved.get("stock_type"),
                        stock_dimensions=resolved.get("stock_dimensions"),
                        assembly_plan=resolved.get("assembly_plan"),
                        parameter_overrides=resolved.get("parameter_overrides"),
                        configured_cutting_data=resolved.get("cnc_cutting_data_overrides"),
                        machine_profile=resolved.get("selected_machine_profile"),
                        available_machine_profiles=resolved.get("cnc_machine_profiles"),
                    )
                    completed_stages.extend(["running_cnc_engine", "finalizing"])
                    snapshot = self.storage.get_job(job_id, include_result=False)
                    snapshot["status"] = "completed"
                    snapshot["current_stage"] = "completed"
                    snapshot["completed_stages"] = list(completed_stages)

                    avg_conf = (
                        (cnc_data.get("feature_interpretation") or {})
                        .get("part_summary", {})
                        .get("average_confidence_score")
                    )
                    conf_label = (
                        "high"
                        if avg_conf is not None and avg_conf >= 0.75
                        else ("medium" if avg_conf is not None and avg_conf >= 0.5 else "low")
                    )

                    result = build_cnc_workflow_result(
                        job_record=snapshot,
                        file_info=file_info,
                        cnc_data=cnc_data,
                        parameter_provenance=resolved.get("parameter_provenance"),
                    )
                    return self.storage.complete_job(
                        job_id,
                        result=result,
                        completed_stages=completed_stages,
                        recommended_process="cnc_machining",
                        confidence=conf_label,
                    )

                # Intelligence (comparison) workflow
                engine_errors: list[str] = []
                if suffix in {".step", ".stp"}:
                    current_stage = "running_cnc_engine"
                    self.storage.update_job_stage(
                        job_id,
                        status="processing",
                        current_stage=current_stage,
                        completed_stages=completed_stages,
                    )
                    shape = load_step_shape(cad_path)
                    step_geom = extract_step_geometry_summary(
                        shape, file_name=file_info["filename"]
                    )
                    cnc_raw = run_cnc_pipeline(
                        cad_path,
                        material=resolved["material"],
                        quantity=resolved["quantity"],
                        interpretation_config=resolved.get("cnc_interpretation_config"),
                        time_settings=resolved["cnc_time_settings"],
                        cost_settings=resolved["cnc_cost_settings"],
                        stock_type=resolved.get("stock_type"),
                        stock_dimensions=resolved.get("stock_dimensions"),
                    )
                    completed_stages.append("running_cnc_engine")

                    current_stage = "tessellating_step"
                    self.storage.update_job_stage(
                        job_id,
                        status="processing",
                        current_stage=current_stage,
                        completed_stages=completed_stages,
                    )
                    stl_path = Path(work_dir) / "tessellated.stl"
                    cq.exporters.export(shape, str(stl_path))
                    completed_stages.append("tessellating_step")

                    current_stage = "running_3d_printing_engine"
                    self.storage.update_job_stage(
                        job_id,
                        status="processing",
                        current_stage=current_stage,
                        completed_stages=completed_stages,
                    )
                    printing_raw = _run_printing_for_comparison(
                        stl_path,
                        resolved["printing_cost_settings"],
                    )
                    if printing_raw.get("status") == "unavailable":
                        engine_errors.append(f"3d_printing: {printing_raw['reason']}")
                    completed_stages.append("running_3d_printing_engine")

                    geometry_summary = {
                        "dimensions_mm": step_geom["dimensions_mm"],
                        "volume_mm3": step_geom["volume_mm3"],
                        "surface_area_mm2": step_geom["surface_area_mm2"],
                        "topology": step_geom["topology"],
                        "mesh_quality": printing_raw.get("quality_assessment"),
                    }
                else:
                    current_stage = "running_3d_printing_engine"
                    self.storage.update_job_stage(
                        job_id,
                        status="processing",
                        current_stage=current_stage,
                        completed_stages=completed_stages,
                    )
                    printing_raw = _run_printing_for_comparison(
                        cad_path,
                        resolved["printing_cost_settings"],
                    )
                    if printing_raw.get("status") == "unavailable":
                        engine_errors.append(f"3d_printing: {printing_raw['reason']}")
                    completed_stages.append("running_3d_printing_engine")

                    cnc_raw = {
                        "status": "unavailable",
                        "reason": (
                            "CNC feature recognition and machining analysis require STEP "
                            "(.step, .stp) B-Rep geometry; STL triangle meshes are unsupported."
                        ),
                    }
                    geometry_summary = {
                        "dimensions_mm": printing_raw["geometry"]["dimensions_mm"],
                        "volume_mm3": printing_raw["geometry"]["volume_mm3"],
                        "surface_area_mm2": printing_raw["geometry"]["surface_area_mm2"],
                        "topology": printing_raw["topology"],
                        "mesh_quality": printing_raw["quality_assessment"],
                    }

                current_stage = "running_intelligence"
                self.storage.update_job_stage(
                    job_id,
                    status="processing",
                    current_stage=current_stage,
                    completed_stages=completed_stages,
                )
                intelligence = compare_manufacturing_processes(
                    printing_result=printing_raw,
                    cnc_result=cnc_raw,
                    quantity=resolved["quantity"],
                    material=resolved["material"],
                    application_intent=resolved["application_intent"],
                    config=resolved["intelligence_config"],
                )
                completed_stages.extend(["running_intelligence", "finalizing"])

                job_snapshot = self.storage.get_job(job_id, include_result=False)
                job_snapshot["status"] = "completed"
                job_snapshot["current_stage"] = "completed"
                job_snapshot["completed_stages"] = list(completed_stages)

                unified_result = build_unified_platform_result(
                    job_record=job_snapshot,
                    file_info=file_info,
                    geometry_summary=geometry_summary,
                    printing_raw=printing_raw,
                    cnc_raw=cnc_raw,
                    intelligence_result=intelligence,
                    shop_profile=resolved["shop_profile"],
                    errors=engine_errors,
                )
                return self.storage.complete_job(
                    job_id,
                    result=unified_result,
                    completed_stages=completed_stages,
                )

        except Exception as exc:
            safe_err = sanitize_error_message(str(exc))
            return self.storage.fail_job(
                job_id,
                error_detail=safe_err,
                current_stage=current_stage,
                completed_stages=completed_stages,
            )

    def shutdown(self) -> None:
        """Gracefully shut down background job worker threads."""

        self._executor.shutdown(wait=False)
