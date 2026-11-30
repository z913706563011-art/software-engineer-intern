"""Securities account identity verification: API entry point.

Keep the ASGI entry point importable as `app.main:app` from q1_api/.
Organize application modules within this package. The repository README
defines fixed paths and names in section 2.
"""
import os
import sqlite3
import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
import httpx

from .batches import InvalidCsv, get_batch, import_batch, list_cases
from .db import (DEFAULT_DB_PATH, DatabaseBusy, DatabaseOperations, DatabaseUnavailable,
                 RecordNotFound, init_db, transaction)
from .models import BatchView, CasePage, CaseStatus, CaseView, ImportResult, ReviewHistory, ReviewRequest
from .reviews import ReviewConflict, ReviewInput, ReviewPermission, review_case, review_history
from .exports import ExportConflict, create_export, download_export, list_exports, retry_export
from .integrations import Settings
from .jobs import Worker, enqueue_batch, seed_sample
from .auth import Principal, StaffAuth, authenticate_staff, correlation_id, require_review_role


logger = logging.getLogger("uvicorn.error")


def create_app(db_path: str | None = None) -> FastAPI:
    database_path = db_path or os.environ.get("DATABASE_PATH") or str(DEFAULT_DB_PATH)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.staff_auth = StaffAuth.from_env()
        settings = Settings.from_env()
        database = DatabaseOperations()
        application.state.database = database
        application.state.stopping = False
        async with httpx.AsyncClient(trust_env=False) as client:
            task = None
            try:
                await database.run(init_db, database_path)
                await database.run(seed_sample, database_path, settings)
                worker = Worker(database_path, settings, client, database=database)
                application.state.worker = worker
                task = asyncio.create_task(worker.run(), name="identity-worker")
                application.state.worker_task = task

                def observe_worker_exit(finished):
                    error = None if finished.cancelled() else finished.exception()
                    if error is not None:
                        logger.error("Background worker failed; repair the cause and restart the API",
                                     exc_info=(type(error), error, error.__traceback__))
                    elif not application.state.stopping:
                        logger.error("Background worker stopped unexpectedly; restart the API")

                task.add_done_callback(observe_worker_exit)
                yield
            finally:
                application.state.stopping = True
                if task is not None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                # Also drain DB operations owned by cancelled HTTP callers before
                # completing lifespan shutdown or closing the outgoing client.
                await database.close()

    api = FastAPI(title="Securities Account Identity Verification", lifespan=lifespan)
    api.state.db_path = database_path
    staff = APIRouter(prefix="/api", dependencies=[Depends(authenticate_staff)])

    def require_worker():
        task = getattr(api.state, "worker_task", None)
        database = getattr(api.state, "database", None)
        if (getattr(api.state, "stopping", True) or task is None or task.done()
                or database is None or database.is_cancelling(task)):
            raise HTTPException(status_code=503, detail="Background processing unavailable; retry after recovery")

    async def db_call(operation, *args, **kwargs):
        database = getattr(api.state, "database", None)
        if database is None or getattr(api.state, "stopping", True):
            raise DatabaseUnavailable("Database operations are stopping")
        return await database.run(operation, *args, **kwargs)

    async def queue_write(operation, *args, **kwargs):
        require_worker()
        try:
            result = await db_call(operation, *args, **kwargs)
            require_worker()
            return result
        finally:
            # The DB scope drains a transaction even if the HTTP caller left.
            # Its durable work must still wake the executor after completion.
            api.state.worker.notify()

    @api.exception_handler(RecordNotFound)
    async def not_found(_: Request, error: RecordNotFound):
        return JSONResponse(status_code=404, content={"detail": str(error)})

    @api.exception_handler(DatabaseBusy)
    async def database_busy(_: Request, _error: DatabaseBusy):
        return JSONResponse(status_code=503, content={"detail": "Database busy, retry shortly"})

    @api.exception_handler(DatabaseUnavailable)
    async def database_stopping(_: Request, _error: DatabaseUnavailable):
        return JSONResponse(status_code=503, content={"detail": "Database operations unavailable; retry after recovery"})

    @api.exception_handler(ReviewConflict)
    @api.exception_handler(ExportConflict)
    async def review_conflict(_: Request, error: ReviewConflict):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @api.exception_handler(ReviewPermission)
    async def review_forbidden(_: Request, error: ReviewPermission):
        return JSONResponse(status_code=403, content={"detail": str(error)})

    @api.exception_handler(ReviewInput)
    async def invalid_review_text(_: Request, error: ReviewInput):
        return JSONResponse(status_code=422, content={"detail": str(error)})

    @api.get("/api/health")
    def health():
        return {"status": "ok"}

    @api.get("/api/ready")
    async def ready():
        def check_database():
            with transaction(database_path) as connection:
                connection.execute("SELECT 1 FROM batches LIMIT 1").fetchone()

        try:
            await db_call(check_database)
        except (DatabaseBusy, sqlite3.Error) as exc:
            raise HTTPException(status_code=503, detail="Database unavailable") from exc
        require_worker()
        return {"status": "ready"}

    @staff.post("/batches", status_code=201)
    async def post_batch(file: Annotated[UploadFile, File()]) -> ImportResult:
        try:
            return await db_call(lambda: import_batch(file.file.read(), db_path=database_path))
        except InvalidCsv as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @staff.get("/batches/{batch_id}")
    async def batch_details(batch_id: str) -> BatchView:
        return await db_call(get_batch, batch_id, db_path=database_path)

    @staff.get("/batches/{batch_id}/cases")
    async def batch_cases(
        batch_id: str,
        status: CaseStatus | None = None,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> CasePage:
        return await db_call(
            list_cases, batch_id, status=status, page=page, page_size=page_size, db_path=database_path
        )

    @staff.post("/cases/{case_id}/review")
    async def post_review(case_id: str, request: ReviewRequest,
                          actor: Annotated[Principal, Depends(authenticate_staff)],
                          http_request: Request, response: Response) -> CaseView:
        require_review_role(actor, request.stage)
        request_id = correlation_id(http_request.headers.get("X-Request-ID"))
        current_token = http_request.headers["Authorization"].split(None, 1)[1]
        if current_token in (request.reason or "") or current_token in request_id:
            raise ReviewInput("Do not copy credentials into review notes or request IDs")
        response.headers["X-Request-ID"] = request_id
        return await db_call(review_case, case_id, request.stage, request.decision, actor=actor,
                             reason=request.reason, request_id=request_id, db_path=database_path,
                             request_id_from_client=http_request.headers.get("X-Request-ID") == request_id)

    @staff.get("/cases/{case_id}/reviews")
    async def case_review_history(case_id: str) -> ReviewHistory:
        return await db_call(review_history, case_id, db_path=database_path)

    @staff.post("/batches/{batch_id}/process", status_code=202)
    async def process(batch_id: str):
        def queue_and_read():
            queued = enqueue_batch(batch_id, db_path=database_path)
            return {**get_batch(batch_id, db_path=database_path).model_dump(mode="json"), **queued}

        return await queue_write(queue_and_read)

    @staff.post("/batches/{batch_id}/export", status_code=202)
    async def export(batch_id: str):
        exported = await queue_write(create_export, batch_id, db_path=database_path)
        return {"created": True, **exported} if exported else {"created": False, "export_id": None, "case_count": 0}

    @staff.get("/batches/{batch_id}/exports")
    async def exports(batch_id: str):
        return {"items": await db_call(list_exports, batch_id, db_path=database_path)}

    @staff.get("/exports/{export_id}/download")
    async def download(export_id: str):
        name, content = await db_call(download_export, export_id, db_path=database_path)
        return Response(content, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @staff.post("/exports/{export_id}/retry", status_code=202)
    async def retry(export_id: str):
        return await queue_write(retry_export, export_id, db_path=database_path)

    api.include_router(staff)
    return api


app = create_app()
