"""Real-process acceptance evidence; run explicitly, not part of unit pytest."""
import argparse
import csv
import io
import hashlib
import json
import os
from pathlib import Path
import socket
import secrets
import sqlite3
import subprocess
import sys
import time
import uuid

import httpx
from verify_evidence import verify_bundle


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def cases(db):
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute("SELECT * FROM cases ORDER BY case_ref")]
    for row in rows:
        if isinstance(row.get("ocr_fields"), str):
            row["ocr_fields"] = json.loads(row["ocr_fields"])
    return rows


def normalized(rows):
    return [
        {key: row.get(key) for key in ("case_ref", "status", "ocr_fields")}
        for row in sorted(rows, key=lambda row: row["case_ref"])
    ]


def until(predicate, label, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.03)
    raise TimeoutError(label)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    evidence = args.evidence_dir.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    runtime = root / ".local" / "live-runtime" / uuid.uuid4().hex
    runtime.mkdir(parents=True, exist_ok=True)
    clean_db, recovered_db = runtime / "clean.db", runtime / "recovered.db"
    processes, handles = [], []
    result = {"checks": [], "configuration": {}, "passed": False,
              "crash_method": "taskkill /T /F" if os.name == "nt" else "SIGKILL"}

    def start(name, command, cwd, settings):
        handle = (runtime / (name + ".log")).open("w", encoding="utf-8")
        handles.append(handle)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        env.update(settings)
        process = subprocess.Popen(
            command, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        processes.append(process)
        return process

    def stop(process):
        if process.poll() is None:
            if os.name == "nt":
                killed = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                        capture_output=True, timeout=15)
                if killed.returncode and process.poll() is None:
                    raise RuntimeError(f"Could not stop owned process {process.pid}")
            else:
                process.kill()
            process.wait(timeout=10)

    def record(name, details=None):
        result["checks"].append({"name": name, "passed": True, "details": details})

    ocr_port, onboarding_port, api_port = free_port(), free_port(), free_port()
    ocr_base = f"http://127.0.0.1:{ocr_port}"
    onboarding_base = f"http://127.0.0.1:{onboarding_port}"
    api_base = f"http://127.0.0.1:{api_port}"
    settings = {
        "OCR_URL": ocr_base + "/ocr/parse", "ONBOARDING_URL": onboarding_base + "/ingest",
        "OCR_CONNECT_TIMEOUT": "1", "OCR_READ_TIMEOUT": "0.5", "OCR_MAX_ATTEMPTS": "3", "OCR_BACKOFF": "0.05",
        "ONBOARDING_CONNECT_TIMEOUT": "1", "ONBOARDING_READ_TIMEOUT": "3", "ONBOARDING_MAX_ATTEMPTS": "3", "ONBOARDING_BACKOFF": "0.05",
        "SEED_SAMPLE": "0",
    }
    tokens = {role: secrets.token_urlsafe(32) for role in ("officer", "supervisor")}
    identities = json.dumps([
        {"user_id": "live-" + role, "roles": [role],
         "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
        for role, token in tokens.items()
    ])
    supervisor_headers = {"Authorization": "Bearer " + tokens["supervisor"]}
    result["configuration"] = {**settings, "ocr_mock": {"fail": 0, "hang": 1, "delay_seconds": 0.1},
                               "onboarding_mock": {"fail": 0, "lost": 1, "delay_seconds": 10}}
    invalid_reviews = []
    try:
        with (httpx.Client(trust_env=False, timeout=10,
                           headers={"Authorization": "Bearer " + tokens["officer"]}) as client,
              httpx.Client(trust_env=False, timeout=10) as provider_client):
            def online(url):
                try:
                    return provider_client.get(url).status_code == 200
                except httpx.HTTPError:
                    return False

            start("ocr", [sys.executable, "mock_ocr/server.py", "--port", str(ocr_port)], root,
                  {"OCR_FAIL_RATE": "0", "OCR_HANG_RATE": "1", "OCR_HANG_SECONDS": "0.1"})
            start("onboarding", [sys.executable, "mock_onboarding/server.py", "--port", str(onboarding_port)], root,
                  {"ONBOARDING_FAIL_RATE": "0", "ONBOARDING_LOST_RATE": "1", "ONBOARDING_LOST_SECONDS": "10"})
            until(lambda: online(ocr_base + "/online"), "OCR startup", 25)
            until(lambda: online(onboarding_base + "/online"), "onboarding startup", 25)

            def launch_api(name, db):
                proc = start(name, [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port)],
                             root / "q1_api", {**settings, "DATABASE_PATH": str(db), "STAFF_IDENTITIES_JSON": identities})
                until(lambda: online(api_base + "/api/ready"), "API startup", 25)
                return proc

            def upload():
                data = (root / "data/account_applications.csv").read_bytes()
                response = client.post(api_base + "/api/batches", files={"file": ("applications.csv", data, "text/csv")})
                response.raise_for_status()
                body = response.json()
                assert (body["input_rows"], body["accepted"], body["rejected"]) == (50, 43, 7)
                return body

            def process_batch(batch):
                before = time.monotonic()
                response = client.post(api_base + f"/api/batches/{batch}/process")
                response.raise_for_status()
                progress = client.get(api_base + f"/api/batches/{batch}").json()
                assert progress["status_counts"].get("pending", 0) > 0
                return {"response_seconds": time.monotonic() - before, "progress": progress}

            def finished(db):
                rows = cases(db)
                return rows if rows and not any(row["status"] == "pending" for row in rows) else False

            def invalid(db, case_id, stage, decision, testcase):
                before = next(row["status"] for row in cases(db) if row["case_id"] == case_id)
                response = client.post(api_base + f"/api/cases/{case_id}/review",
                                       json={"stage": stage, "decision": decision, "reason": "Acceptance rejection" if decision == "reject" else None},
                                       headers=supervisor_headers if stage == 2 else None)
                after = next(row["status"] for row in cases(db) if row["case_id"] == case_id)
                invalid_reviews.append({"testcase": testcase, "stage": stage, "decision": decision,
                                        "before_status": before, "status_code": response.status_code, "after_status": after})
                assert response.status_code == 409 and before == after

            baseline = launch_api("api-clean", clean_db)
            assert provider_client.get(api_base + "/api/batches/unknown").status_code == 401
            clean_import = upload()
            clean_progress = process_batch(clean_import["batch_id"])
            clean_rows = until(lambda: finished(clean_db), "clean OCR completion")
            assert sum(row["status"] == "ocr_done" for row in clean_rows) == 38
            assert sum(row["status"] == "ocr_failed" for row in clean_rows) == 5
            save(evidence / "clean-db-cases.json", clean_rows)
            stop(baseline)
            record("clean_real_ocr_run", clean_progress)

            interrupted = launch_api("api-interrupted", recovered_db)
            imported = upload()
            initial_rows = cases(recovered_db)
            invalid(recovered_db, initial_rows[0]["case_id"], 1, "approve", "pending_review")
            process_batch(imported["batch_id"])
            ids = {row["case_id"] for row in initial_rows}
            until(lambda: any(row["case_id"] in ids for row in provider_client.get(ocr_base + "/debug/requests").json()), "a live OCR request")
            interrupted_snapshot = cases(recovered_db)
            assert any(row["status"] == "pending" for row in interrupted_snapshot)
            save(evidence / "interrupted-db-cases.json", interrupted_snapshot)
            stop(interrupted)
            resumed = launch_api("api-resumed", recovered_db)
            response = client.post(api_base + f"/api/batches/{imported['batch_id']}/process")
            response.raise_for_status()
            recovered_rows = until(lambda: finished(recovered_db), "recovered OCR completion")
            recovery = {"clean": normalized(clean_rows), "recovered": normalized(recovered_rows)}
            assert recovery["clean"] == recovery["recovered"]
            save(evidence / "recovery-comparison.json", recovery)
            save(evidence / "ocr-requests.json", provider_client.get(ocr_base + "/debug/requests").json())
            record("real_worker_interruption_and_recovery", {"interrupted_pending": sum(row["status"] == "pending" for row in interrupted_snapshot)})

            good = [row for row in recovered_rows if row["status"] == "ocr_done"]
            bad = [row for row in recovered_rows if row["status"] == "ocr_failed"]
            invalid(recovered_db, bad[0]["case_id"], 1, "approve", "failed_ocr_review")
            invalid(recovered_db, good[0]["case_id"], 2, "approve", "skip_stage1")
            first = client.post(api_base + f"/api/cases/{good[0]['case_id']}/review", json={"stage": 1, "decision": "approve"})
            first.raise_for_status()
            invalid(recovered_db, good[0]["case_id"], 1, "approve", "repeat_stage1")
            for index, row in enumerate(good):
                if index != 0:
                    response = client.post(api_base + f"/api/cases/{row['case_id']}/review", json={"stage": 1, "decision": "reject" if index == 1 else "approve", "reason": "Acceptance stage 1 rejection" if index == 1 else None})
                    response.raise_for_status()
                if index == 1:
                    invalid(recovered_db, row["case_id"], 2, "approve", "stage1_rejection_terminal")
                    continue
                response = client.post(api_base + f"/api/cases/{row['case_id']}/review", json={"stage": 2, "decision": "reject" if index == 2 else "approve", "reason": "Acceptance stage 2 rejection" if index == 2 else None}, headers=supervisor_headers)
                response.raise_for_status()
                if index == 2:
                    invalid(recovered_db, row["case_id"], 2, "approve", "stage2_rejection_terminal")
            expected_ids = [row["case_id"] for row in cases(recovered_db) if row["status"] == "stage2_approved"]
            assert len(expected_ids) == 36
            histories = [client.get(api_base + f"/api/cases/{row['case_id']}/reviews").json() for row in good]
            assert all(item["history_complete"] for item in histories)
            events = [event for item in histories for event in item["items"]]
            assert len(events) == 75
            assert all(event["actor_id"] == ("live-officer" if event["stage"] == 1 else "live-supervisor") for event in events)
            save(evidence / "review-audit.json", histories)
            record("both_review_stages_and_rejection_boundaries", {"approved": 36, "invalid_409_cases": len(invalid_reviews), "authenticated_review_events": len(events)})

            response = client.post(api_base + f"/api/batches/{imported['batch_id']}/export")
            response.raise_for_status()
            save(evidence / "initial-export-response.json", response.json())
            first_ingestion = until(lambda: provider_client.get(onboarding_base + "/debug/deliveries").json(), "provider ingestion")
            def export_snapshot():
                with sqlite3.connect(recovered_db) as conn:
                    conn.row_factory = sqlite3.Row
                    return dict(conn.execute("""SELECT export_id,idempotency_key,sha256,delivery_status,receipt
                                                FROM exports""").fetchone())

            before_stop = export_snapshot()
            assert before_stop["delivery_status"] == "delivering" and before_stop["receipt"] is None
            stop(resumed)
            after_stop = export_snapshot()
            assert after_stop == before_stop
            save(evidence / "delivery-at-interruption.json", {"before_stop": before_stop, "after_stop": after_stop})
            save(evidence / "delivery-before-restart.json", first_ingestion)
            launch_api("api-delivery-restart", recovered_db)
            assert [client.get(api_base + f"/api/cases/{row['case_id']}/reviews").json() for row in good] == histories

            def exports():
                response = client.get(api_base + f"/api/batches/{imported['batch_id']}/exports")
                response.raise_for_status()
                body = response.json()
                if isinstance(body, list):
                    return body
                return body.get("items", body.get("exports", []))

            delivered = until(lambda: next((item for item in exports() if item["delivery_status"] == "delivered"), None), "delivery recovery")
            assert delivered["receipt"].get("deduplicated") is True
            assert delivered["export_id"] == after_stop["export_id"]
            assert delivered["idempotency_key"] == after_stop["idempotency_key"]
            assert delivered["sha256"] == after_stop["sha256"]
            response = client.get(api_base + f"/api/exports/{delivered['export_id']}/download")
            response.raise_for_status()
            (evidence / "export.csv").write_bytes(response.content)
            assert len(list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))) == 36
            repeat = client.post(api_base + f"/api/batches/{imported['batch_id']}/export")
            repeat.raise_for_status()
            assert len(exports()) == 1
            with sqlite3.connect(recovered_db) as conn:
                conn.row_factory = sqlite3.Row
                db_ids = [row[0] for row in conn.execute("SELECT case_id FROM export_cases WHERE export_id=?", (delivered["export_id"],))]
                audits = [dict(row) for row in conn.execute("SELECT * FROM integration_attempts ORDER BY id")]
            provider = provider_client.get(onboarding_base + "/debug/deliveries").json()
            assert len(provider) == 1
            final_rows = cases(recovered_db)
            api_batch = client.get(api_base + f"/api/batches/{imported['batch_id']}").json()
            bundle = {
                "import_result": imported, "api_batch": api_batch, "db_cases": final_rows,
                "invalid_reviews": invalid_reviews, "recovery": recovery,
                "export": {"export_id": delivered["export_id"], "expected_case_ids": expected_ids,
                           "db_case_ids": db_ids, "csv_file": "export.csv", "sha256": after_stop["sha256"],
                           "idempotency_key": after_stop["idempotency_key"],
                           "receipt": delivered["receipt"], "debug_deliveries": provider},
            }
            save(evidence / "crosscheck-input.json", bundle)
            checks = [row for row in verify_bundle(bundle, evidence) if row["check_id"] != "V10"]
            crosscheck = {"scope": "Q2", "passed": all(row["passed"] for row in checks),
                          "checks": checks,
                          "deferred": [{"check_id": "V10", "reason": "Backup and restore acceptance belongs to Q3"}]}
            save(evidence / "q2-verification.json", crosscheck)
            save(evidence / "integration-attempts.json", audits)
            assert len(checks) == 8 and crosscheck["passed"]
            result["cross_source_checks"] = len(checks)
            save(evidence / "debug-deliveries.json", provider)
            record("lost_response_plus_app_restart_keeps_export_identity", delivered)
            record("second_export_excludes_exported_cases", repeat.json())
            result["passed"] = True
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        for process in reversed(processes):
            stop(process)
        for handle in handles:
            handle.close()
        result["owned_processes_exited"] = all(proc.poll() is not None for proc in processes)
        save(evidence / "live-acceptance.json", result)
        print(json.dumps({"passed": result["passed"], "checks": len(result["checks"]), "error": result.get("error")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
