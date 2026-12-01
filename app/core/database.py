import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "storage" / "pragma_platform.db"

VALID_JOB_STATUSES = {
    "queued",
    "processing",
    "completed",
    "failed",
    "cancelled",
}

VALID_WORKFLOWS = {
    "3d_printing",
    "cnc_machining",
    "intelligence",
}


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""

    return datetime.now(timezone.utc).isoformat()


def validate_uuid_id(identifier: str, label: str = "ID") -> str:
    """Validate that an identifier is a canonical UUID string."""

    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError(f"Invalid {label}: must be a non-empty UUID string.")
    try:
        parsed = uuid.UUID(identifier.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid {label} format.") from exc
    return str(parsed)


def _safe_json_loads(raw: str | None, fallback: Any) -> Any:
    """Safely deserialize JSON from SQLite without crashing on corrupted rows."""

    if raw is None:
        return fallback
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return fallback


class PlatformStorage:
    """
    Thread-safe SQLite persistence layer for analysis jobs, history,
    projects, and platform configuration overrides.
    """

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.init_schema()

    @contextmanager
    def _connection(self):
        with self._lock:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=15.0,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA foreign_keys = ON;")
                conn.execute("PRAGMA journal_mode = WAL;")
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def init_schema(self) -> None:
        """Create platform tables and indexes and safely migrate existing schemas."""

        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS analysis_jobs (
                    job_id TEXT PRIMARY KEY,
                    project_id TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
                    workflow TEXT NOT NULL DEFAULT 'intelligence',
                    original_filename TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    file_size_bytes INTEGER NOT NULL,
                    file_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_stage TEXT NOT NULL,
                    completed_stages_json TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    result_json TEXT,
                    error_detail TEXT,
                    recommended_process TEXT,
                    confidence TEXT,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_jobs_created_at
                    ON analysis_jobs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_jobs_status
                    ON analysis_jobs(status);
                CREATE INDEX IF NOT EXISTS idx_jobs_project_id
                    ON analysis_jobs(project_id);

                CREATE TABLE IF NOT EXISTS platform_config (
                    config_key TEXT PRIMARY KEY,
                    config_value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

            # Safe non-destructive migration for existing Phase 4 databases
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(analysis_jobs)").fetchall()
            }
            if "workflow" not in cols:
                conn.execute(
                    "ALTER TABLE analysis_jobs ADD COLUMN workflow TEXT NOT NULL DEFAULT 'intelligence'"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_workflow ON analysis_jobs(workflow)"
            )

    def create_job(
        self,
        *,
        original_filename: str,
        file_type: str,
        file_size_bytes: int,
        file_hash: str,
        config: dict[str, Any],
        workflow: str = "intelligence",
        project_id: str | None = None,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        """Insert a newly queued analysis job record."""

        if workflow not in VALID_WORKFLOWS:
            raise ValueError(f"Unsupported workflow: {workflow}")

        jid = validate_uuid_id(job_id, "job_id") if job_id else str(uuid.uuid4())
        pid = validate_uuid_id(project_id, "project_id") if project_id else None
        now = utc_now_iso()

        with self._connection() as conn:
            if pid is not None:
                row = conn.execute(
                    "SELECT project_id FROM projects WHERE project_id = ?",
                    (pid,),
                ).fetchone()
                if row is None:
                    raise LookupError(f"Project not found: {pid}")

            conn.execute(
                """
                INSERT INTO analysis_jobs (
                    job_id, project_id, workflow, original_filename, file_type,
                    file_size_bytes, file_hash, status, current_stage,
                    completed_stages_json, config_json, result_json,
                    error_detail, recommended_process, confidence,
                    created_at, started_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 'queued', '[]', ?, NULL, NULL, NULL, NULL, ?, NULL, NULL)
                """,
                (
                    jid,
                    pid,
                    workflow,
                    original_filename,
                    file_type,
                    int(file_size_bytes),
                    file_hash,
                    json.dumps(config),
                    now,
                ),
            )

        return self.get_job(jid)

    def _row_to_job(self, row: sqlite3.Row, include_result: bool = True) -> dict[str, Any]:
        """Convert a SQLite row into a clean job dictionary."""

        result = (
            _safe_json_loads(row["result_json"], None)
            if include_result
            else None
        )
        corrupted_result = (
            include_result
            and row["result_json"] is not None
            and result is None
        )
        workflow = (
            row["workflow"]
            if "workflow" in row.keys() and row["workflow"]
            else "intelligence"
        )

        record = {
            "job_id": row["job_id"],
            "project_id": row["project_id"],
            "workflow": workflow,
            "original_filename": row["original_filename"],
            "file_type": row["file_type"],
            "file_size_bytes": row["file_size_bytes"],
            "file_hash": row["file_hash"],
            "status": row["status"],
            "current_stage": row["current_stage"],
            "completed_stages": _safe_json_loads(row["completed_stages_json"], []),
            "config": _safe_json_loads(row["config_json"], {}),
            "error_detail": row["error_detail"],
            "recommended_process": row["recommended_process"],
            "confidence": row["confidence"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "has_result": row["result_json"] is not None and not corrupted_result,
        }
        if corrupted_result:
            record["storage_warning"] = (
                "Stored result JSON was corrupted and could not be parsed."
            )
        if include_result:
            record["result"] = result
        return record

    def get_job(self, job_id: str, include_result: bool = True) -> dict[str, Any] | None:
        """Fetch a single job by UUID, returning None if not found."""

        jid = validate_uuid_id(job_id, "job_id")
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM analysis_jobs WHERE job_id = ?",
                (jid,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_job(row, include_result=include_result)

    def update_job_stage(
        self,
        job_id: str,
        *,
        status: str,
        current_stage: str,
        completed_stages: list[str],
        started_at: str | None = None,
    ) -> dict[str, Any] | None:
        """Update job lifecycle status and completed stages."""

        if status not in VALID_JOB_STATUSES:
            raise ValueError(f"Unsupported job status: {status}")
        jid = validate_uuid_id(job_id, "job_id")

        with self._connection() as conn:
            conn.execute(
                """
                UPDATE analysis_jobs
                SET status = ?,
                    current_stage = ?,
                    completed_stages_json = ?,
                    started_at = COALESCE(started_at, ?)
                WHERE job_id = ?
                """,
                (
                    status,
                    current_stage,
                    json.dumps(completed_stages),
                    started_at,
                    jid,
                ),
            )
        return self.get_job(jid, include_result=False)

    def complete_job(
        self,
        job_id: str,
        *,
        result: dict[str, Any],
        completed_stages: list[str],
        recommended_process: str | None = None,
        confidence: str | None = None,
    ) -> dict[str, Any]:
        """Persist a completed job with its workflow result."""

        jid = validate_uuid_id(job_id, "job_id")
        now = utc_now_iso()

        if recommended_process is None:
            rec = (result.get("intelligence") or {}).get("recommendation") or {}
            recommended_process = rec.get("process") or result.get("process")
        if confidence is None:
            rec = (result.get("intelligence") or {}).get("recommendation") or {}
            confidence = rec.get("confidence")

        with self._connection() as conn:
            conn.execute(
                """
                UPDATE analysis_jobs
                SET status = 'completed',
                    current_stage = 'completed',
                    completed_stages_json = ?,
                    result_json = ?,
                    error_detail = NULL,
                    recommended_process = ?,
                    confidence = ?,
                    completed_at = ?
                WHERE job_id = ?
                """,
                (
                    json.dumps(completed_stages),
                    json.dumps(result),
                    recommended_process,
                    confidence,
                    now,
                    jid,
                ),
            )
        return self.get_job(jid, include_result=True)

    def fail_job(
        self,
        job_id: str,
        *,
        error_detail: str,
        current_stage: str = "failed",
        completed_stages: list[str] | None = None,
    ) -> dict[str, Any]:
        """Persist a failed job state with sanitized error detail."""

        jid = validate_uuid_id(job_id, "job_id")
        now = utc_now_iso()
        with self._connection() as conn:
            conn.execute(
                """
                UPDATE analysis_jobs
                SET status = 'failed',
                    current_stage = ?,
                    completed_stages_json = COALESCE(?, completed_stages_json),
                    error_detail = ?,
                    completed_at = ?
                WHERE job_id = ?
                """,
                (
                    current_stage,
                    json.dumps(completed_stages) if completed_stages is not None else None,
                    error_detail,
                    now,
                    jid,
                ),
            )
        return self.get_job(jid, include_result=True)

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        """Cancel a queued job (or report non-cancellable state)."""

        jid = validate_uuid_id(job_id, "job_id")
        with self._connection() as conn:
            row = conn.execute(
                "SELECT status FROM analysis_jobs WHERE job_id = ?",
                (jid,),
            ).fetchone()
            if row is None:
                return None
            current_status = row["status"]
            if current_status in {"completed", "failed", "cancelled"}:
                raise ValueError(
                    f"Job cannot be cancelled in '{current_status}' state."
                )
            now = utc_now_iso()
            conn.execute(
                """
                UPDATE analysis_jobs
                SET status = 'cancelled',
                    current_stage = 'cancelled',
                    error_detail = 'Job cancelled by user request.',
                    completed_at = ?
                WHERE job_id = ?
                """,
                (now, jid),
            )
        return self.get_job(jid, include_result=False)

    def list_jobs(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
        file_type: str | None = None,
        workflow: str | None = None,
        project_id: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        """List historical jobs/analyses with filtering and pagination."""

        if limit < 1 or limit > 100:
            raise ValueError("limit must be between 1 and 100.")
        if offset < 0:
            raise ValueError("offset must be >= 0.")

        clauses = []
        params: list[Any] = []

        if status is not None:
            if status not in VALID_JOB_STATUSES:
                raise ValueError(f"Unsupported status filter: {status}")
            clauses.append("status = ?")
            params.append(status)

        if file_type is not None:
            ft = file_type.strip().upper()
            if ft not in {"STL", "STEP", "STP"}:
                raise ValueError(f"Unsupported file_type filter: {file_type}")
            clauses.append("file_type = ?")
            params.append(ft)

        if workflow is not None:
            wf = workflow.strip().lower()
            if wf not in VALID_WORKFLOWS:
                raise ValueError(f"Unsupported workflow filter: {workflow}")
            clauses.append("workflow = ?")
            params.append(wf)

        if project_id is not None:
            pid = validate_uuid_id(project_id, "project_id")
            clauses.append("project_id = ?")
            params.append(pid)

        if search is not None and search.strip():
            clauses.append("LOWER(original_filename) LIKE ?")
            params.append(f"%{search.strip().lower()}%")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        with self._connection() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM analysis_jobs {where_sql}",
                params,
            ).fetchone()["cnt"]

            rows = conn.execute(
                f"""
                SELECT * FROM analysis_jobs
                {where_sql}
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

        return {
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "items": [self._row_to_job(row, include_result=False) for row in rows],
        }

    def delete_job(self, job_id: str) -> bool:
        """Delete an analysis job record by UUID."""

        jid = validate_uuid_id(job_id, "job_id")
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM analysis_jobs WHERE job_id = ?",
                (jid,),
            )
            return cursor.rowcount > 0

    def assign_job_to_project(self, project_id: str, job_id: str) -> dict[str, Any]:
        """Assign an existing analysis job to a project."""

        pid = validate_uuid_id(project_id, "project_id")
        jid = validate_uuid_id(job_id, "job_id")
        with self._connection() as conn:
            proj = conn.execute(
                "SELECT project_id FROM projects WHERE project_id = ?",
                (pid,),
            ).fetchone()
            if proj is None:
                raise LookupError(f"Project not found: {pid}")
            job = conn.execute(
                "SELECT job_id FROM analysis_jobs WHERE job_id = ?",
                (jid,),
            ).fetchone()
            if job is None:
                raise LookupError(f"Analysis job not found: {jid}")

            conn.execute(
                "UPDATE analysis_jobs SET project_id = ? WHERE job_id = ?",
                (pid, jid),
            )
            conn.execute(
                "UPDATE projects SET updated_at = ? WHERE project_id = ?",
                (utc_now_iso(), pid),
            )
        return self.get_job(jid, include_result=False)

    # --------------------------------------------------
    # PROJECTS
    # --------------------------------------------------

    def create_project(self, name: str, description: str = "") -> dict[str, Any]:
        """Create a new analysis project."""

        if not isinstance(name, str) or not name.strip():
            raise ValueError("Project name must be a non-empty string.")
        clean_name = name.strip()
        if len(clean_name) > 120:
            raise ValueError("Project name must be 120 characters or fewer.")
        clean_desc = (description or "").strip()
        if len(clean_desc) > 500:
            raise ValueError("Project description must be 500 characters or fewer.")

        pid = str(uuid.uuid4())
        now = utc_now_iso()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO projects (project_id, name, description, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (pid, clean_name, clean_desc, now, now),
            )
        return self.get_project(pid)

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        """Retrieve a project and its associated analysis job summaries."""

        pid = validate_uuid_id(project_id, "project_id")
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE project_id = ?",
                (pid,),
            ).fetchone()
            if row is None:
                return None
            job_rows = conn.execute(
                """
                SELECT * FROM analysis_jobs
                WHERE project_id = ?
                ORDER BY created_at DESC
                """,
                (pid,),
            ).fetchall()

        return {
            "project_id": row["project_id"],
            "name": row["name"],
            "description": row["description"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "analysis_count": len(job_rows),
            "analyses": [self._row_to_job(jr, include_result=False) for jr in job_rows],
        }

    def list_projects(self) -> list[dict[str, Any]]:
        """List all projects with analysis counts."""

        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT p.*, COUNT(j.job_id) AS analysis_count
                FROM projects p
                LEFT JOIN analysis_jobs j ON p.project_id = j.project_id
                GROUP BY p.project_id
                ORDER BY p.updated_at DESC
                """
            ).fetchall()

        return [
            {
                "project_id": row["project_id"],
                "name": row["name"],
                "description": row["description"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "analysis_count": int(row["analysis_count"]),
            }
            for row in rows
        ]

    def update_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any] | None:
        """Rename or update description for an existing project."""

        pid = validate_uuid_id(project_id, "project_id")
        existing = self.get_project(pid)
        if existing is None:
            return None

        new_name = existing["name"]
        if name is not None:
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Project name must be a non-empty string.")
            new_name = name.strip()
            if len(new_name) > 120:
                raise ValueError("Project name must be 120 characters or fewer.")

        new_desc = existing["description"]
        if description is not None:
            new_desc = description.strip()
            if len(new_desc) > 500:
                raise ValueError("Project description must be 500 characters or fewer.")

        with self._connection() as conn:
            conn.execute(
                """
                UPDATE projects
                SET name = ?, description = ?, updated_at = ?
                WHERE project_id = ?
                """,
                (new_name, new_desc, utc_now_iso(), pid),
            )
        return self.get_project(pid)

    def delete_project(self, project_id: str) -> bool:
        """Delete a project safely (associated analyses have project_id set to NULL)."""

        pid = validate_uuid_id(project_id, "project_id")
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM projects WHERE project_id = ?",
                (pid,),
            )
            return cursor.rowcount > 0

    def get_project_analyses_for_comparison(self, project_id: str) -> dict[str, Any] | None:
        """Fetch completed project analyses (across workflows) for comparison."""

        pid = validate_uuid_id(project_id, "project_id")
        project = self.get_project(pid)
        if project is None:
            return None

        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM analysis_jobs
                WHERE project_id = ? AND status = 'completed'
                ORDER BY created_at DESC
                """,
                (pid,),
            ).fetchall()

        comparisons = []
        for row in rows:
            job = self._row_to_job(row, include_result=True)
            res = job.get("result") or {}
            wf = job["workflow"]

            if wf == "3d_printing":
                cost = res.get("cost_estimate") or {}
                timing = res.get("estimated_print_time") or {}
                comparisons.append(
                    {
                        "job_id": job["job_id"],
                        "workflow": wf,
                        "filename": job["original_filename"],
                        "file_type": job["file_type"],
                        "created_at": job["created_at"],
                        "material": (res.get("material_compatibility") or {}).get("material_key"),
                        "quantity": cost.get("quantity"),
                        "recommended_process": "3d_printing",
                        "confidence": None,
                        "printing_unit_price_inr": cost.get("unit_selling_price"),
                        "cnc_unit_price_inr": None,
                        "printing_time_sec": timing.get("total_print_time_sec"),
                        "cnc_time_sec": None,
                    }
                )
            elif wf == "cnc_machining":
                cost = res.get("cost_estimate") or {}
                cb = cost.get("cost_breakdown") or {}
                tb = (res.get("machining_time") or {}).get("time_breakdown") or {}
                q_time = (res.get("quotation") or {}).get("total_manufacturing_time_sec")
                comparisons.append(
                    {
                        "job_id": job["job_id"],
                        "workflow": wf,
                        "filename": job["original_filename"],
                        "file_type": job["file_type"],
                        "created_at": job["created_at"],
                        "material": (cost.get("material") or {}).get("key"),
                        "quantity": cost.get("quantity"),
                        "recommended_process": "cnc_machining",
                        "confidence": None,
                        "printing_unit_price_inr": None,
                        "cnc_unit_price_inr": cb.get("selling_price"),
                        "printing_time_sec": None,
                        "cnc_time_sec": q_time if q_time is not None else tb.get("total_time_with_setup_sec"),
                    }
                )
            else:
                intel = res.get("intelligence") or {}
                rec = intel.get("recommendation") or {}
                procs = res.get("processes") or {}
                p3d = procs.get("3d_printing") or {}
                cnc = procs.get("cnc_machining") or {}
                p3d_sum = p3d.get("summary") or {}
                cnc_sum = cnc.get("summary") or {}

                comparisons.append(
                    {
                        "job_id": job["job_id"],
                        "workflow": wf,
                        "filename": job["original_filename"],
                        "file_type": job["file_type"],
                        "created_at": job["created_at"],
                        "material": (intel.get("material") or {}).get("key"),
                        "quantity": intel.get("quantity"),
                        "recommended_process": rec.get("process"),
                        "confidence": rec.get("confidence"),
                        "printing_unit_price_inr": (
                            p3d_sum.get("unit_selling_price") if p3d.get("available") else None
                        ),
                        "cnc_unit_price_inr": (
                            cnc_sum.get("unit_selling_price") if cnc.get("available") else None
                        ),
                        "printing_time_sec": (
                            p3d_sum.get("total_time_sec") if p3d.get("available") else None
                        ),
                        "cnc_time_sec": (
                            cnc_sum.get("total_time_sec") if cnc.get("available") else None
                        ),
                    }
                )

        return {
            "project_id": project["project_id"],
            "name": project["name"],
            "description": project["description"],
            "completed_analysis_count": len(comparisons),
            "items": comparisons,
        }

    # --------------------------------------------------
    # PLATFORM CONFIGURATION PERSISTENCE
    # --------------------------------------------------

    def get_config_overrides(self) -> dict[str, Any]:
        """Return persisted user configuration overrides."""

        with self._connection() as conn:
            rows = conn.execute(
                "SELECT config_key, config_value_json FROM platform_config"
            ).fetchall()

        overrides = {}
        for row in rows:
            val = _safe_json_loads(row["config_value_json"], None)
            if val is not None or row["config_value_json"] == "null":
                overrides[row["config_key"]] = val
        return overrides

    def save_config_overrides(self, overrides: dict[str, Any]) -> dict[str, Any]:
        """Persist validated user configuration overrides."""

        now = utc_now_iso()
        with self._connection() as conn:
            for key, value in overrides.items():
                conn.execute(
                    """
                    INSERT INTO platform_config (config_key, config_value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(config_key) DO UPDATE SET
                        config_value_json = excluded.config_value_json,
                        updated_at = excluded.updated_at
                    """,
                    (key, json.dumps(value), now),
                )
        return self.get_config_overrides()

    def clear_config_overrides(self) -> None:
        """Remove all persisted user configuration overrides."""

        with self._connection() as conn:
            conn.execute("DELETE FROM platform_config")
