from fastapi import APIRouter, File, Request, UploadFile

from app.api.dependencies import get_orchestrator, handle_analysis_submission
from app.manufacturing.cnc.engine import get_cnc_capabilities


router = APIRouter(prefix="/api/v1/cnc", tags=["CNC Machining Workflow"])


@router.get("/capabilities")
def cnc_capabilities():
    """Return supported STEP formats, CNC materials, shop profiles, and defaults."""

    return get_cnc_capabilities()


@router.post("/analyses")
async def submit_cnc_analysis(
    request: Request,
    file: UploadFile = File(...),
    material: str | None = None,
    quantity: int | None = None,
    shop_profile: str | None = None,
    project_id: str | None = None,
    mode: str = "sync",
):
    """
    Analyze an uploaded STEP/STP model using the dedicated CNC Machining workflow.

    Supports STEP (.step, .stp) files only.
    """

    orchestrator = get_orchestrator(request)
    return await handle_analysis_submission(
        file,
        mode,
        orchestrator.submit_cnc_analysis,
        material=material,
        quantity=quantity,
        shop_profile=shop_profile,
        project_id=project_id,
    )
