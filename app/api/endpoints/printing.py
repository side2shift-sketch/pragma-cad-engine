from fastapi import APIRouter, File, Request, UploadFile

from app.api.dependencies import get_orchestrator, handle_analysis_submission
from app.manufacturing.printing.engine import get_printing_capabilities


router = APIRouter(prefix="/api/v1/printing", tags=["3D Printing Workflow"])


@router.get("/capabilities")
def printing_capabilities():
    """Return supported formats, polymer materials, printer profiles, and slicer status."""

    return get_printing_capabilities()


@router.post("/analyses")
async def submit_printing_analysis(
    request: Request,
    file: UploadFile = File(...),
    material: str | None = None,
    quantity: int | None = None,
    printer_profile: str | None = None,
    project_id: str | None = None,
    mode: str = "sync",
):
    """
    Analyze an uploaded STL model using the dedicated 3D Printing workflow.

    Supports STL (.stl) files only.
    """

    orchestrator = get_orchestrator(request)
    return await handle_analysis_submission(
        file,
        mode,
        orchestrator.submit_printing_analysis,
        material=material,
        quantity=quantity,
        printer_profile=printer_profile,
        project_id=project_id,
    )
