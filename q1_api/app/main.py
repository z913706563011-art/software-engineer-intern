"""Securities account identity verification: API entry point.

Keep the ASGI entry point importable as `app.main:app` from q1_api/.
Organize application modules within this package. The repository README
defines fixed paths and names in section 2.
"""
import os
import sqlite3
import asyncio
from contextlib import asynccontextmanager, suppress
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
import httpx

from .batches import InvalidCsv, get_batch, import_batch, list_cases
from .db import DEFAULT_DB_PATH, DatabaseBusy, RecordNotFound, init_db, transaction
from .models import BatchView, CasePage, CaseStatus, CaseView, ImportResult, ReviewRequest
from .reviews import ReviewConflict, review_case
from .exports import ExportConflict, create_export, download_export, list_exports, retry_export
from .integrations import Settings
from .jobs import Worker, enqueue_batch, seed_sample


def create_app(db_path: str | None = None) -> FastAPI:
    database_path = db_path or os.environ.get("DATABASE_PATH") or str(DEFAULT_DB_PATH)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        settings = Settings.from_env()
        init_db(database_path)
        seed_sample(database_path, settings)
        async with httpx.AsyncClient(trust_env=False) as client:
            worker = Worker(database_path, settings, client)
            application.state.worker = worker
            task = asyncio.create_task(worker.run())
            try:
                yield
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    api = FastAPI(title="Securities Account Identity Verification", lifespan=lifespan)
    api.state.db_path = database_path

    @api.exception_handler(RecordNotFound)
    async def not_found(_: Request, error: RecordNotFound):
        return JSONResponse(status_code=404, content={"detail": str(error)})

    @api.exception_handler(DatabaseBusy)
    async def database_busy(_: Request, _error: DatabaseBusy):
        return JSONResponse(status_code=503, content={"detail": "Database busy, retry shortly"})

    @api.exception_handler(ReviewConflict)
    @api.exception_handler(ExportConflict)
    async def review_conflict(_: Request, error: ReviewConflict):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @api.get("/api/health")
    def health():
        return {"status": "ok"}

    @api.get("/api/ready")
    def ready():
        try:
            with transaction(database_path) as connection:
                connection.execute("SELECT 1 FROM batches LIMIT 1").fetchone()
        except (DatabaseBusy, sqlite3.Error) as exc:
            raise HTTPException(status_code=503, detail="Database unavailable") from exc
        return {"status": "ready"}

    @api.post("/api/batches", status_code=201)
    def post_batch(file: Annotated[UploadFile, File()]) -> ImportResult:
        try:
            return import_batch(file.file.read(), db_path=database_path)
        except InvalidCsv as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.get("/api/batches/{batch_id}")
    def batch_details(batch_id: str) -> BatchView:
        return get_batch(batch_id, db_path=database_path)

    @api.get("/api/batches/{batch_id}/cases")
    def batch_cases(
        batch_id: str,
        status: CaseStatus | None = None,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> CasePage:
        return list_cases(
            batch_id, status=status, page=page, page_size=page_size, db_path=database_path
        )

    @api.post("/api/cases/{case_id}/review")
    def post_review(case_id: str, request: ReviewRequest) -> CaseView:
        return review_case(case_id, request.stage, request.decision, db_path=database_path)

    @api.post("/api/batches/{batch_id}/process", status_code=202)
    async def process(batch_id: str):
        queued = enqueue_batch(batch_id, db_path=database_path)
        api.state.worker.notify()
        return {**get_batch(batch_id, db_path=database_path).model_dump(mode="json"), **queued}

    @api.post("/api/batches/{batch_id}/export", status_code=202)
    async def export(batch_id: str):
        exported = create_export(batch_id, db_path=database_path)
        api.state.worker.notify()
        return {"created": True, **exported} if exported else {"created": False, "export_id": None, "case_count": 0}

    @api.get("/api/batches/{batch_id}/exports")
    def exports(batch_id: str):
        return {"items": list_exports(batch_id, db_path=database_path)}

    @api.get("/api/exports/{export_id}/download")
    def download(export_id: str):
        name, content = download_export(export_id, db_path=database_path)
        return Response(content, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @api.post("/api/exports/{export_id}/retry", status_code=202)
    async def retry(export_id: str):
        exported = retry_export(export_id, db_path=database_path)
        api.state.worker.notify()
        return exported

    return api


app = create_app()
