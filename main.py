import os

from fastapi import FastAPI

from app.api.router import register_application
from app.manufacturing.printing.analysis import (
    analyze_topology,
    assess_mesh_quality,
)


app = FastAPI(
    title="Pragma CAD Engine",
    description="Unified CAD analysis, process selection, and manufacturing cost platform",
    version="0.3.0",
)

register_application(app, db_path=os.environ.get("PRAGMA_DB_PATH"))

__all__ = ["app", "analyze_topology", "assess_mesh_quality"]
