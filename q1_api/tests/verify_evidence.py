"""Validate independent captured evidence; this module never queries the application.

Usage: python q1_api/tests/verify_evidence.py --evidence-dir PATH
PATH contains crosscheck-input.json and its exported CSV. Results are written to
PATH/verification.json. Missing or malformed evidence fails its dependent checks.
Runtime/container and CI checks (V09/V11) are recorded separately by the operator.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path


def object_value(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def list_value(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list")
    return value


def text_value(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


def count_value(value, label):
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a nonnegative integer")
    return value


def same_json_value(left, right):
    """Compare nested captured values without Python's bool/number coercion."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            same_json_value(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(
            same_json_value(first, second) for first, second in zip(left, right))
    return left == right


def section(bundle, key):
    return object_value(object_value(bundle, "bundle")[key], key)


def records(value, label):
    return [object_value(row, f"{label}[{index}]")
            for index, row in enumerate(list_value(value, label))]


def db_records(bundle):
    return records(object_value(bundle, "bundle")["db_cases"], "db_cases")


def string_list(value, label):
    return [text_value(item, f"{label}[{index}]")
            for index, item in enumerate(list_value(value, label))]


def export_path(bundle, evidence_dir):
    name = text_value(section(bundle, "export")["csv_file"], "export.csv_file")
    root = Path(evidence_dir).resolve()
    target = (root / name).resolve()
    if not target.is_relative_to(root):
        raise ValueError("export.csv_file must stay inside evidence_dir")
    if not target.is_file():
        raise ValueError("export.csv_file must name an existing regular file")
    return target


def check_import(bundle, _directory):
    imported = section(bundle, "import_result")
    total = count_value(imported["input_rows"], "import_result.input_rows")
    accepted = count_value(imported["accepted"], "import_result.accepted")
    rejected = count_value(imported["rejected"], "import_result.rejected")
    rejected_rows = set()
    for error in records(imported["errors"], "import_result.errors"):
        line = error["line"] if "line" in error else error["row"]
        if type(line) is not int or line < 2:
            raise ValueError("import error line/row must be an integer >= 2, excluding booleans")
        text_value(error["reason"], "import error reason")
        rejected_rows.add(line)
    actual_rows = len(db_records(bundle))
    expected = {"accepted_plus_rejected": total, "db_case_count": accepted,
                "distinct_rejected_rows": rejected}
    actual = {"accepted_plus_rejected": accepted + rejected, "db_case_count": actual_rows,
              "distinct_rejected_rows": len(rejected_rows)}
    return expected, actual, actual == expected


def check_api_counts(bundle, _directory):
    database = db_records(bundle)
    expected_counts = Counter(text_value(row["status"], "db_cases.status") for row in database)
    api = section(bundle, "api_batch")
    supplied = object_value(api["status_counts"], "api_batch.status_counts")
    actual_counts = {}
    for status, count in supplied.items():
        text_value(status, "api_batch.status_counts key")
        count_value(count, f"api_batch.status_counts.{status}")
        if count:
            actual_counts[status] = count
    expected = {"total_cases": len(database), "status_counts": dict(sorted(expected_counts.items()))}
    actual = {"total_cases": count_value(api["total_cases"], "api_batch.total_cases"),
              "status_counts": dict(sorted(actual_counts.items()))}
    return expected, actual, actual == expected


def check_invalid_reviews(bundle, _directory):
    reviews = records(object_value(bundle, "bundle")["invalid_reviews"], "invalid_reviews")
    if all("testcase" in row for row in reviews):
        scheme = "testcase"
    elif all("stage" in row and "decision" in row for row in reviews):
        scheme = "request"
    else:
        scheme = "status"
    identities = []
    invalid = []
    for index, row in enumerate(reviews):
        before = text_value(row["before_status"], "review.before_status")
        after = text_value(row["after_status"], "review.after_status")
        code = count_value(row["status_code"], "review.status_code")
        if scheme == "testcase":
            identity = ["testcase", text_value(row["testcase"], "review.testcase")]
        elif scheme == "request":
            stage = count_value(row["stage"], "review.stage")
            decision = text_value(row["decision"], "review.decision")
            identity = ["request", stage, decision, before]
        else:
            identity = ["status", before, code, after]
        identities.append(json.dumps(identity))
        if code != 409 or before != after:
            invalid.append(index)
    actual = {"review_count": len(reviews), "distinct_testcases": len(set(identities)),
              "identity_scheme": scheme, "non_409_or_changed_state_indices": invalid}
    return {"minimum_distinct_testcases": 3, "all_409_and_unchanged": True}, actual, (
        len(set(identities)) >= 3 and not invalid)


def check_completed_cases(bundle, _directory):
    database = db_records(bundle)
    successful = {"ocr_done", "stage1_approved", "stage2_approved", "exported"}
    allowed = successful | {"ocr_failed", "stage1_rejected", "stage2_rejected"}
    problems = [] if database else [{"problem": "completed-run evidence contains no cases"}]
    for row in database:
        case_id = text_value(row["case_id"], "db_cases.case_id")
        text_value(row["case_ref"], "db_cases.case_ref")
        status = text_value(row["status"], "db_cases.status")
        image = text_value(row["image_ref"], "db_cases.image_ref")
        if status not in allowed:
            problems.append({"case_id": case_id, "problem": "pending or unknown status"})
        if status in successful and not (
            isinstance(row.get("ocr_fields"), dict) and row["ocr_fields"]
        ):
            problems.append({"case_id": case_id, "problem": "successful case has no OCR fields"})
        if "badscan" in image.lower():
            reason = row.get("ocr_failure_reason")
            if status != "ocr_failed" or not isinstance(reason, str) or not reason.strip():
                problems.append({"case_id": case_id,
                                 "problem": "unreadable image must be ocr_failed with ocr_failure_reason"})
    return {"allowed_statuses": sorted(allowed), "no_case_problems": True}, {
        "case_count": len(database), "problems": problems}, not problems


def recovery_rows(value, label):
    output = {}
    for row in records(value, label):
        reference = text_value(row["case_ref"], f"{label}.case_ref")
        if reference in output:
            raise ValueError(f"{label} contains duplicate case_ref: {reference}")
        status = text_value(row["status"], f"{label}.status")
        if status not in {"ocr_done", "ocr_failed", "stage1_approved", "stage2_approved",
                          "stage1_rejected", "stage2_rejected", "exported"}:
            raise ValueError(f"{label} contains an unfinished or unknown case")
        fields = row["ocr_fields"]
        if fields is not None:
            object_value(fields, f"{label}.ocr_fields")
        if status != "ocr_failed" and not fields:
            raise ValueError(f"{label} successful OCR must have fields")
        output[reference] = {
            "case_ref": reference,
            "status": status,
            "ocr_fields": fields,
        }
    return [output[key] for key in sorted(output)]


def check_recovery(bundle, _directory):
    recovery = section(bundle, "recovery")
    clean = recovery_rows(recovery["clean"], "recovery.clean")
    recovered = recovery_rows(recovery["recovered"], "recovery.recovered")
    if not clean or not recovered:
        raise ValueError("recovery must contain observed cases from both runs")
    return clean, recovered, same_json_value(clean, recovered)


def csv_case_ids(path):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if not reader.fieldnames or reader.fieldnames.count("case_id") != 1:
            raise ValueError("export CSV must have exactly one case_id column")
        output = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("export CSV row does not match its columns")
            output.append(text_value(row["case_id"], "CSV case_id"))
        return output


def check_membership(bundle, directory):
    exported = section(bundle, "export")
    text_value(exported["export_id"], "export.export_id")
    expected = string_list(exported["expected_case_ids"], "export.expected_case_ids")
    database_ids = string_list(exported["db_case_ids"], "export.db_case_ids")
    file_ids = csv_case_ids(export_path(bundle, directory))
    database = db_records(bundle)
    non_exported = []
    for case_id in expected:
        selected = [row for row in database if row.get("case_id") == case_id]
        if len(selected) != 1 or selected[0].get("status") != "exported":
            non_exported.append(case_id)
    unique = all(len(items) == len(set(items)) for items in (expected, database_ids, file_ids))
    actual = {"db_case_ids": sorted(database_ids), "csv_case_ids": sorted(file_ids),
              "all_sources_unique": unique, "missing_or_non_exported_db_case_ids": non_exported}
    return {"case_ids": sorted(expected), "all_sources_unique": True,
            "selected_db_status": "exported"}, actual, (
        unique and set(expected) == set(database_ids) == set(file_ids) and not non_exported)


def check_hash_and_key(bundle, directory):
    exported = section(bundle, "export")
    receipt = object_value(exported["receipt"], "export.receipt")
    digest = hashlib.sha256(export_path(bundle, directory).read_bytes()).hexdigest()
    key = text_value(exported["idempotency_key"], "export.idempotency_key")
    database_digest = text_value(exported["sha256"], "export.sha256")
    receipt_digest = text_value(receipt["sha256"], "export.receipt.sha256")
    receipt_key = text_value(receipt["idempotency_key"], "export.receipt.idempotency_key")
    return {"actual_file_sha256": digest, "export_key": key}, {
        "db_sha256": database_digest, "receipt_sha256": receipt_digest,
        "receipt_key": receipt_key}, (
        digest == database_digest == receipt_digest and key == receipt_key)


def check_single_delivery(bundle, _directory):
    exported = section(bundle, "export")
    key = text_value(exported["idempotency_key"], "export.idempotency_key")
    receipt = object_value(exported["receipt"], "export.receipt")
    delivery_id = text_value(receipt["delivery_id"], "export.receipt.delivery_id")
    matches = []
    for row in records(exported["debug_deliveries"], "export.debug_deliveries"):
        recorded_key = text_value(row["idempotency_key"], "debug.idempotency_key")
        recorded_id = text_value(row["delivery_id"], "debug.delivery_id")
        if recorded_key == key:
            matches.append(recorded_id)
    return {"matching_ingestions": 1, "delivery_id": delivery_id}, {
        "matching_ingestions": len(matches), "delivery_ids": matches}, (
        matches == [delivery_id])


def backup_rows(value, label):
    output = {}
    for row in records(value, label):
        case_id = text_value(row["case_id"], f"{label}.case_id")
        text_value(row["status"], f"{label}.status")
        if case_id in output:
            raise ValueError(f"{label} contains duplicate case_id: {case_id}")
        output[case_id] = row
    return [output[key] for key in sorted(output)]


def check_backup(bundle, _directory):
    backup = section(bundle, "backup")
    before = string_list(backup["before"], "backup.before")
    after = string_list(backup["after"], "backup.after")
    if not before:
        raise ValueError("backup.before must include a newly created successful backup")
    source = backup_rows(backup["source_cases"], "backup.source_cases")
    restored = backup_rows(backup["restored_cases"], "backup.restored_cases")
    expected_names = sorted(before)[-7:]
    unique = len(before) == len(set(before)) and len(after) == len(set(after))
    return {"retained_files": expected_names, "source_cases": source}, {
        "retained_files": after, "restored_cases": restored,
        "backup_names_unique": unique}, (
        unique and after == expected_names and same_json_value(source, restored))


CHECKS = [
    ("V01", check_import), ("V02", check_api_counts), ("V03", check_invalid_reviews),
    ("V04", check_completed_cases), ("V05", check_recovery), ("V06", check_membership),
    ("V07", check_hash_and_key), ("V08", check_single_delivery), ("V10", check_backup),
]


def verify_bundle(bundle: dict, evidence_dir: Path) -> list[dict]:
    """Return all check outcomes, including failures for absent/malformed inputs."""
    results = []
    for check_id, operation in CHECKS:
        try:
            expected, actual, passed = operation(bundle, evidence_dir)
        except (KeyError, TypeError, ValueError, OSError, UnicodeError, csv.Error) as error:
            expected = "Complete, well-formed evidence satisfying this check"
            actual = {"error": f"{type(error).__name__}: {error}"}
            passed = False
        results.append({"check_id": check_id, "expected": expected,
                        "actual": actual, "passed": bool(passed)})
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", required=True, type=Path)
    directory = parser.parse_args(argv).evidence_dir
    input_error = None
    try:
        bundle = json.loads((directory / "crosscheck-input.json").read_text(encoding="utf-8-sig"))
        object_value(bundle, "crosscheck-input.json")
    except (OSError, ValueError, UnicodeError) as error:
        bundle = {}
        input_error = f"{type(error).__name__}: {error}"
    results = verify_bundle(bundle, directory)
    failed = sum(not row["passed"] for row in results)
    report = {"passed": failed == 0, "checks": results}
    if input_error:
        report["input_error"] = input_error
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "verification.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        print(f"FAIL: cannot write verification.json: {error}")
        return 1
    for row in results:
        print(f"{'PASS' if row['passed'] else 'FAIL'} {row['check_id']}")
    print(f"{'FAIL' if failed else 'PASS'}: {len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
