#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

python3 -u - <<'PY'
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path("scripts").resolve()))
from staff_config import load_staff_tokens

BASE = os.environ.get("BASE", "http://localhost:8080").rstrip("/")
TOKENS = load_staff_tokens(Path(".env"))


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def request(path, data=None, content_type=None, role="officer"):
    headers = {"Content-Type": content_type} if content_type else {}
    if path not in ("/api/health", "/api/ready"):
        headers["Authorization"] = "Bearer " + TOKENS[role]
    with urlopen(Request(BASE + path, data=data, headers=headers), timeout=8) as response:
        return response.read()


def poll(label, probe, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = probe()
        if result:
            return result
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {label} after {timeout}s")


def ready():
    try:
        request("/api/ready")
        return True
    except OSError:
        return False


def run():
    timeout = int(os.environ.get("SMOKE_TIMEOUT", "180"))
    require(timeout > 0, "SMOKE_TIMEOUT must be a positive number of seconds")
    print(f"Waiting for API readiness at {BASE}")
    poll("API readiness", ready, timeout)

    print("Uploading data/account_applications.csv")
    sample = Path("../data/account_applications.csv")
    boundary = uuid4().hex
    payload = (f"--{boundary}\r\n"
               f'Content-Disposition: form-data; name="file"; filename="{sample.name}"\r\n'
               "Content-Type: text/csv\r\n\r\n").encode()
    payload += sample.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    batch = json.loads(request("/api/batches", payload, f"multipart/form-data; boundary={boundary}"))
    accepted, rejected = batch["accepted"], batch["rejected"]
    require(accepted > 0 and rejected >= 0 and accepted + rejected == batch["input_rows"],
            f"Inconsistent import counts: accepted={accepted}, rejected={rejected}")
    batch_path = f"/api/batches/{batch['batch_id']}"
    print(f"Starting OCR for {batch['batch_id']} ({accepted} accepted, {rejected} rejected)")
    request(batch_path + "/process", b"")
    previous = None

    def processed():
        nonlocal previous
        progress = json.loads(request(batch_path))
        counts = progress["status_counts"]
        if counts != previous:
            print(f"OCR progress {counts}")
            previous = counts
        require(progress["total_cases"] == accepted and sum(counts.values()) == accepted,
                "Batch totals do not match the accepted import count")
        return counts.get("ocr_done", 0) + counts.get("ocr_failed", 0) == accepted

    poll("OCR completion", processed, timeout)
    cases = json.loads(request(batch_path + "/cases?status=ocr_done&page=1&page_size=1"))
    require(cases["total"] > 0 and cases["items"], "No OCR-successful case is available for review")
    case_id = cases["items"][0]["case_id"]
    for stage in (1, 2):
        print(f"Approving case {case_id} at stage {stage}")
        body = json.dumps({"stage": stage, "decision": "approve"}).encode()
        reviewed = json.loads(request(f"/api/cases/{case_id}/review", body, "application/json",
                                      role="supervisor" if stage == 2 else "officer"))
        require(reviewed["status"] == f"stage{stage}_approved", f"Stage {stage} approval was not recorded")
    audit = json.loads(request(f"/api/cases/{case_id}/reviews"))
    require(audit["history_complete"] and len(audit["items"]) == 2, "Review audit history is incomplete")
    require(audit["items"][0]["actor_id"] != audit["items"][1]["actor_id"], "Reviewers were not different people")

    print("Creating export and waiting for delivery")
    created = json.loads(request(batch_path + "/export", b""))
    export_id = created["export_id"]
    require(export_id and created["case_count"] == 1, "Export must contain exactly one approved case")

    def delivered():
        collection = json.loads(request(batch_path + "/exports"))
        for item in collection["items"]:
            if item["export_id"] != export_id:
                continue
            status = item["delivery_status"]
            require(status != "failed", f"Delivery failed for {export_id}")
            if status == "delivered":
                return item

    item = poll("export delivery", delivered, timeout)
    receipt = item.get("receipt")
    require(receipt and receipt.get("delivery_id") and receipt.get("idempotency_key")
            and receipt.get("file_name") == item["file_name"],
            "Delivered export has no valid receipt")
    download = request(f"/api/exports/{export_id}/download")
    case_ids = [row["case_id"] for row in csv.DictReader(download.decode("utf-8-sig").splitlines())]
    require(case_ids == [case_id], "Downloaded CSV does not identify exactly the approved case")
    digest = hashlib.sha256(download).hexdigest()
    require(digest == item["sha256"] == receipt["sha256"], "Downloaded CSV hash does not match the receipt")

    deliveries = json.loads(subprocess.check_output(
        ["docker", "compose", "exec", "-T", "mock_onboarding", "python", "-c",
         "import sys, urllib.request; "
         "sys.stdout.buffer.write(urllib.request.urlopen("
         "'http://127.0.0.1:9200/debug/deliveries', timeout=5).read())"], timeout=15,
    ))
    matches = [delivery for delivery in deliveries
               if delivery["idempotency_key"] == receipt["idempotency_key"]
               or delivery["file_name"] == item["file_name"]]
    require(len(matches) == 1, f"Expected exactly one matching ingestion, found {len(matches)}")
    observed = matches[0]
    require(all(observed[field] == receipt[field]
                for field in ("delivery_id", "idempotency_key", "file_name", "sha256")),
            "The stored receipt differs from onboarding's record")
    print(f"Delivered {export_id} with receipt {receipt['delivery_id']} and SHA-256 {digest}")


try:
    run()
except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
    sys.exit(f"Smoke test failed: {exc}")
PY
