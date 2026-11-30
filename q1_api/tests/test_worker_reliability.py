"""Worker health, database fault classification and nonblocking persistence."""
import asyncio
from contextlib import closing
import json
import sqlite3
import threading
import time

import httpx
import pytest

import app.db as database_module
import app.main as main_module
from app.db import init_db, transaction
from app.exports import create_export
from app.jobs import Worker
from app.main import create_app
from staff_helpers import headers


CSV = b"case_ref,applicant_name,id_number,dob,issue_date,image_ref\nPROBE,Test,TEST-ID-1,1990-01-01,2020-01-01,probe.jpg\n"
FIELDS = {"id_number": "TEST-ID-9", "full_name": "Parsed", "dob": "1990-01-01",
          "issue_date": "2020-01-01", "confidence": 0.9}


@pytest.fixture
async def api_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_SAMPLE", "0")

    async def vendor(transport, request):
        return httpx.Response(422, json={"error": "unreadable probe"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", vendor)
    app = create_app(str(tmp_path / "app.db"))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers()) as client:
            yield app, client


async def upload(client):
    response = await client.post("/api/batches", files={"file": ("probe.csv", CSV)})
    assert response.status_code == 201
    return "/api/batches/" + response.json()["batch_id"]


@pytest.mark.parametrize("fault", ["missing_table", "missing_locked_table", "readonly"])
async def test_permanent_database_errors_are_not_retried(tmp_path, fault):
    database = tmp_path / "app.db"
    init_db(str(database))
    worker = Worker(str(database), None, None)
    calls = 0

    def persist():
        nonlocal calls
        calls += 1
        if fault == "readonly":
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
                connection.execute("INSERT INTO metadata VALUES ('probe', 'value')")
        else:
            name = "locked_missing_table" if fault == "missing_locked_table" else "missing_table"
            with transaction(str(database), write=True) as connection:
                connection.execute(f"INSERT INTO {name} VALUES (1)")

    with pytest.raises(sqlite3.OperationalError):
        await asyncio.wait_for(worker.persist_result(persist), timeout=0.25)
    assert calls == 1


@pytest.mark.parametrize("action", ["process", "export", "retry"])
async def test_queue_database_wait_does_not_block_event_loop(api_client, tmp_path, action):
    app, client = api_client
    path = await upload(client)
    if action in ("export", "retry"):
        with transaction(str(tmp_path / "app.db"), write=True) as connection:
            connection.execute("UPDATE cases SET status='stage2_approved',ocr_fields=?", (json.dumps(FIELDS),))
    if action == "retry":
        exported = create_export(path.rsplit("/", 1)[-1], db_path=str(tmp_path / "app.db"))
        with transaction(str(tmp_path / "app.db"), write=True) as connection:
            connection.execute("UPDATE exports SET delivery_status='failed'")
        target = f"/api/exports/{exported['export_id']}/retry"
    else:
        target = path + "/" + action
    request = None
    with closing(sqlite3.connect(tmp_path / "app.db")) as locked:
        locked.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        timer = asyncio.create_task(asyncio.sleep(.02))
        request = asyncio.create_task(client.post(target))
        try:
            await timer
            timer_delay = time.monotonic() - started
            health = await client.get("/api/health")
        finally:
            locked.rollback()
            response = await request
    assert timer_delay < .35, f"SQLite blocked the event loop for {timer_delay:.3f}s"
    assert health.status_code == 200
    assert response.status_code == 202


async def test_worker_database_recovery_does_not_block_event_loop(tmp_path):
    database = tmp_path / "app.db"
    init_db(str(database))
    worker = Worker(str(database), None, None)
    with closing(sqlite3.connect(database)) as locked:
        locked.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        timer = asyncio.create_task(asyncio.sleep(.02))
        task = asyncio.create_task(worker.run())
        try:
            await timer
            timer_delay = time.monotonic() - started
        finally:
            locked.rollback()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert timer_delay < .35, f"Worker database access blocked the event loop for {timer_delay:.3f}s"


async def test_cancelled_database_operation_finishes_before_cancellation_returns(tmp_path):
    run_db = getattr(database_module, "run_db", None)
    assert run_db is not None, "Cancellation-safe threaded database runner is missing"
    database = tmp_path / "app.db"
    init_db(str(database))
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), threading.Event()

    def write():
        with transaction(str(database), write=True) as connection:
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(3):
                raise RuntimeError("test gate was not released")
            connection.execute("INSERT INTO metadata VALUES ('cancelled_write','committed')")

    task = asyncio.create_task(run_db(write))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        await asyncio.sleep(.02)
        still_draining = not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    assert still_draining, "Cancellation abandoned an active SQLite transaction"
    with transaction(str(database)) as connection:
        assert connection.execute("SELECT value FROM metadata WHERE key='cancelled_write'").fetchone()[0] == "committed"


async def test_cancelled_queue_request_still_wakes_the_worker(api_client, monkeypatch):
    app, client = api_client
    path = await upload(client)
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    original = main_module.enqueue_batch

    def gated_enqueue(*args, **kwargs):
        loop.call_soon_threadsafe(entered.set)
        release.wait(2)
        return original(*args, **kwargs)

    monkeypatch.setattr(main_module, "enqueue_batch", gated_enqueue)
    request = asyncio.create_task(client.post(path + "/process"))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        request.cancel()
        await asyncio.sleep(.02)
        still_draining = not request.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await request
        deadline = asyncio.get_running_loop().time() + 2
        while True:
            status = (await client.get(path)).json()["status_counts"]
            if status["ocr_failed"] == 1:
                break
            assert asyncio.get_running_loop().time() < deadline, "Committed job lost its wakeup after request cancellation"
            await asyncio.sleep(.01)
    finally:
        release.set()
        await asyncio.gather(request, return_exceptions=True)
    assert still_draining


async def test_worker_failure_during_queue_write_is_not_reported_as_accepted(api_client, monkeypatch, tmp_path):
    app, client = api_client
    path = await upload(client)
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    original = main_module.enqueue_batch

    def gated_enqueue(*args, **kwargs):
        loop.call_soon_threadsafe(entered.set)
        if not release.wait(3):
            raise RuntimeError("test gate was not released")
        return original(*args, **kwargs)

    monkeypatch.setattr(main_module, "enqueue_batch", gated_enqueue)
    request = asyncio.create_task(client.post(path + "/process"))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        app.state.worker_task.cancel()
        await asyncio.gather(app.state.worker_task, return_exceptions=True)
        release.set()
        response = await request
    finally:
        release.set()
        await asyncio.gather(request, return_exceptions=True)
    assert response.status_code == 503
    with transaction(str(tmp_path / "app.db")) as connection:
        assert connection.execute("SELECT count(*) FROM ocr_jobs WHERE state='queued'").fetchone()[0] == 1


@pytest.mark.parametrize("exit_kind", ["exception", "cancel", "return"])
async def test_stopped_worker_is_not_ready_and_cannot_accept_more_work(tmp_path, monkeypatch, caplog, exit_kind):
    monkeypatch.setenv("SEED_SAMPLE", "0")
    started, finish = asyncio.Event(), asyncio.Event()
    tasks = []

    async def stopped_worker(self):
        tasks.append(asyncio.current_task())
        started.set()
        await finish.wait()
        if exit_kind == "exception":
            raise RuntimeError("controlled background failure")
        if exit_kind == "cancel":
            raise asyncio.CancelledError

    monkeypatch.setattr(Worker, "run", stopped_worker)
    app = create_app(str(tmp_path / "app.db"))
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    exit_error = None
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers()) as client:
            await asyncio.wait_for(started.wait(), 1)
            path = await upload(client)
            assert (await client.get("/api/ready")).status_code == 200
            finish.set()
            await asyncio.gather(tasks[0], return_exceptions=True)
            ready = await client.get("/api/ready")
            health = await client.get("/api/health")
            responses = [await client.post(url) for url in
                         (path + "/process", path + "/export", "/api/exports/unknown/retry")]
            with transaction(str(tmp_path / "app.db")) as connection:
                job_count = connection.execute("SELECT count(*) FROM ocr_jobs").fetchone()[0]
                export_count = connection.execute("SELECT count(*) FROM exports").fetchone()[0]
    finally:
        finish.set()
        try:
            await lifespan.__aexit__(None, None, None)
        except RuntimeError as error:
            exit_error = error
    assert ready.status_code == 503, "A stopped executor must not report ready"
    assert health.status_code == 200
    assert [response.status_code for response in responses] == [503, 503, 503]
    assert job_count == export_count == 0
    assert any(record.levelno >= 40 and "worker" in record.message.lower() for record in caplog.records)
    assert exit_error is None, "Worker failure was already logged; shutdown should still finish cleanly"


async def test_permanent_audit_fault_stops_until_database_repair_and_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("SEED_SAMPLE", "0")
    entered, release = asyncio.Event(), asyncio.Event()
    calls, tasks = [], []
    original_run = Worker.run

    async def observe_worker(self):
        tasks.append(asyncio.current_task())
        return await original_run(self)

    async def vendor(transport, request):
        calls.append(json.loads(request.content)["image_ref"])
        entered.set()
        await release.wait()
        return httpx.Response(422, json={"error": "unreadable probe"})

    monkeypatch.setattr(Worker, "run", observe_worker)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", vendor)
    database = tmp_path / "app.db"
    app = create_app(str(database))
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    exit_error = None
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers()) as client:
            path = await upload(client)
            assert (await client.post(path + "/process")).status_code == 202
            await asyncio.wait_for(entered.wait(), 2)
            with transaction(str(database), write=True) as connection:
                connection.execute("DROP TABLE integration_attempts")
            release.set()
            await asyncio.wait_for(asyncio.gather(tasks[0], return_exceptions=True), 2)
            failed_ready = await client.get("/api/ready")
            rejected = await client.post(path + "/process")
            with transaction(str(database), write=True) as connection:
                connection.execute(next(statement for statement in database_module.SCHEMA
                                        if "CREATE TABLE IF NOT EXISTS integration_attempts" in statement))
            repaired_ready = await client.get("/api/ready")
    finally:
        release.set()
        try:
            await lifespan.__aexit__(None, None, None)
        except sqlite3.Error as error:
            exit_error = error
    assert failed_ready.status_code == rejected.status_code == repaired_ready.status_code == 503
    assert calls == ["probe.jpg"], "Permanent audit failure must not replay the known response in a loop"
    assert exit_error is None
    restarted = create_app(str(database))
    async with restarted.router.lifespan_context(restarted):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted), base_url="http://test", headers=headers()) as client:
            deadline = asyncio.get_running_loop().time() + 2
            while (await client.get(path)).json()["status_counts"]["ocr_failed"] != 1:
                assert asyncio.get_running_loop().time() < deadline
                await asyncio.sleep(.01)
            assert (await client.get("/api/ready")).status_code == 200
    assert calls == ["probe.jpg", "probe.jpg"]


async def test_worker_draining_cancellation_is_unavailable_before_task_finishes(api_client, monkeypatch):
    app, client = api_client
    path = await upload(client)
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    original = app.state.worker.claim

    def gated_claim(kind):
        loop.call_soon_threadsafe(entered.set)
        if not release.wait(3):
            raise RuntimeError("test gate was not released")
        return original(kind)

    monkeypatch.setattr(app.state.worker, "claim", gated_claim)
    app.state.worker.notify()
    try:
        await asyncio.wait_for(entered.wait(), 1)
        app.state.worker_task.cancel()
        await asyncio.sleep(.02)
        still_draining = not app.state.worker_task.done()
        ready = await client.get("/api/ready")
        responses = [await client.post(url) for url in
                     (path + "/process", path + "/export", "/api/exports/unknown/retry")]
    finally:
        release.set()
        await asyncio.gather(app.state.worker_task, return_exceptions=True)
    assert still_draining
    assert ready.status_code == 503
    assert [response.status_code for response in responses] == [503, 503, 503]


@pytest.mark.parametrize("operation", ["process", "review", "upload"])
async def test_shutdown_waits_for_cancelled_request_database_write(tmp_path, monkeypatch, operation):
    monkeypatch.setenv("SEED_SAMPLE", "0")
    app = create_app(str(tmp_path / "app.db"))
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    request, shutdown = None, None
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers()) as client:
            path = await upload(client)
            if operation == "review":
                with transaction(str(tmp_path / "app.db"), write=True) as connection:
                    connection.execute("UPDATE cases SET status='ocr_done'")
                    case_id = connection.execute("SELECT case_id FROM cases").fetchone()[0]
                name, target, kwargs = "review_case", f"/api/cases/{case_id}/review", {"json": {"stage": 1, "decision": "approve"}}
            elif operation == "upload":
                name, target, kwargs = "import_batch", "/api/batches", {"files": {"file": ("probe.csv", CSV)}}
            else:
                name, target, kwargs = "enqueue_batch", path + "/process", {}
            original = getattr(main_module, name)

            def gated_write(*args, **options):
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(3):
                    raise RuntimeError("test gate was not released")
                return original(*args, **options)

            monkeypatch.setattr(main_module, name, gated_write)
            request = asyncio.create_task(client.post(target, **kwargs))
            await asyncio.wait_for(entered.wait(), 1)
            request.cancel()
            await asyncio.sleep(.02)
            request_draining = not request.done()
            shutdown = asyncio.create_task(lifespan.__aexit__(None, None, None))
            await asyncio.sleep(.04)
            shutdown_waiting = not shutdown.done()
            ready = await client.get("/api/ready")
            release.set()
            await asyncio.gather(request, return_exceptions=True)
            await shutdown
        with transaction(str(tmp_path / "app.db")) as connection:
            if operation == "process":
                persisted = connection.execute("SELECT count(*) FROM ocr_jobs").fetchone()[0] == 1
            elif operation == "review":
                persisted = connection.execute("SELECT status FROM cases").fetchone()[0] == "stage1_approved"
            else:
                persisted = connection.execute("SELECT count(*) FROM batches").fetchone()[0] == 2
    finally:
        release.set()
        if request is not None:
            await asyncio.gather(request, return_exceptions=True)
        if shutdown is None:
            await lifespan.__aexit__(None, None, None)
        else:
            await asyncio.gather(shutdown, return_exceptions=True)
    assert request_draining, "Cancelled request abandoned its transaction"
    assert shutdown_waiting, "Lifespan ended before the request's SQLite write finished"
    assert ready.status_code == 503
    assert persisted
