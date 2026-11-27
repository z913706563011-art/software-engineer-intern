"""Cross-source checker tests use literal business records and actual file bytes."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest


CHECKER = Path(__file__).with_name("verify_evidence.py")
CSV_BYTES = b"case_id,case_ref\nC-1,REF-1\nC-2,REF-2\n"
CSV_SHA256 = "496237d73de38a2b3c7c033c75838b2ba997c4c684c9db484a82dde2fd683db0"
CHECK_IDS = {"V01", "V02", "V03", "V04", "V05", "V06", "V07", "V08", "V10"}


def verify(bundle, directory):
    assert CHECKER.is_file(), "Evidence checker implementation is missing"
    spec = importlib.util.spec_from_file_location("evidence_checker_under_test", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {row["check_id"]: row for row in module.verify_bundle(bundle, directory)}


@pytest.fixture
def evidence(tmp_path):
    (tmp_path / "export.csv").write_bytes(CSV_BYTES)
    fields = {"id_number": "TEST-ID-123456", "full_name": "Test Applicant 0001",
              "dob": "1990-01-02", "issue_date": "2020-01-02", "confidence": 0.95}
    receipt = {"delivery_id": "DLV-0001", "idempotency_key": "export-001",
               "file_name": "export.csv", "sha256": CSV_SHA256,
               "ingested_at": 1700000000, "attempts": 2}
    clean = [{"case_ref": "REF-1", "status": "ocr_done", "ocr_fields": fields},
             {"case_ref": "REF-3", "status": "ocr_failed", "ocr_fields": {}}]
    source = [{"case_id": "C-1", "status": "exported", "nested": {"review": [1, 2]}},
              {"case_id": "C-3", "status": "ocr_failed"}]
    bundle = {
        "import_result": {"input_rows": 4, "accepted": 3, "rejected": 1,
                          "errors": [{"line": 5, "reason": "invalid date"}]},
        "api_batch": {"total_cases": 3,
                      "status_counts": {"exported": 2, "ocr_failed": 1, "pending": 0}},
        "db_cases": [
            {"case_id": "C-1", "case_ref": "REF-1", "status": "exported",
             "image_ref": "scan1.jpg", "ocr_fields": copy.deepcopy(fields)},
            {"case_id": "C-2", "case_ref": "REF-2", "status": "exported",
             "image_ref": "scan2.jpg", "ocr_fields": copy.deepcopy(fields)},
            {"case_id": "C-3", "case_ref": "REF-3", "status": "ocr_failed",
             "image_ref": "SCAN_BADSCAN_3.jpg", "ocr_failure_reason": "cannot read scan"},
        ],
        "invalid_reviews": [
            {"before_status": "pending", "status_code": 409, "after_status": "pending",
             "stage": 2, "decision": "approve", "testcase": "stage2_before_ocr"},
            {"before_status": "ocr_failed", "status_code": 409, "after_status": "ocr_failed",
             "stage": 1, "decision": "approve", "testcase": "failed_ocr_review"},
            {"before_status": "stage1_approved", "status_code": 409,
             "after_status": "stage1_approved", "stage": 1, "decision": "approve",
             "testcase": "duplicate_stage1"},
        ],
        "export": {"export_id": "EXP-001", "expected_case_ids": ["C-1", "C-2"],
                   "db_case_ids": ["C-2", "C-1"], "csv_file": "export.csv",
                   "sha256": CSV_SHA256, "idempotency_key": "export-001",
                   "receipt": receipt, "debug_deliveries": [copy.deepcopy(receipt)]},
        "recovery": {"clean": clean, "recovered": list(reversed(copy.deepcopy(clean)))},
        "backup": {"before": [f"backup-{n:02}.sqlite3" for n in range(9, 0, -1)],
                   "after": [f"backup-{n:02}.sqlite3" for n in range(3, 10)],
                   "source_cases": source,
                   "restored_cases": list(reversed(copy.deepcopy(source)))},
    }
    return tmp_path, bundle


def test_matching_independent_sources_pass_all_nine_checks(evidence):
    directory, bundle = evidence
    results = verify(bundle, directory)
    assert set(results) == CHECK_IDS
    assert all(row["passed"] is True for row in results.values()), results
    assert all({"check_id", "expected", "actual", "passed"} <= row.keys()
               for row in results.values())


@pytest.mark.parametrize("errors", [
    [], [{}], [{"line": 5}], [{"reason": "invalid date"}],
    [{"line": 1, "reason": "invalid date"}],
    [{"line": True, "reason": "invalid date"}],
    [{"line": "5", "reason": "invalid date"}],
    [{"line": 5.0, "reason": "invalid date"}],
    [{"row": False, "reason": "invalid date"}],
    [{"line": 5, "reason": ""}], [{"line": 5, "reason": "  "}],
    [{"line": 5, "reason": 1}], [{"line": 5, "reason": None}],
    [{"line": 4, "reason": "invalid date"}, {"line": 5, "reason": "missing name"}],
])
def test_import_errors_must_identify_exactly_the_rejected_rows(evidence, errors):
    directory, bundle = evidence
    bundle["import_result"]["errors"] = errors
    assert verify(bundle, directory)["V01"]["passed"] is False


@pytest.mark.parametrize("row_key", ["line", "row"])
def test_import_can_report_multiple_reasons_for_one_rejected_row(evidence, row_key):
    directory, bundle = evidence
    bundle["import_result"]["errors"] = [
        {row_key: 5, "reason": "invalid date"}, {row_key: 5, "reason": "missing name"}]
    assert verify(bundle, directory)["V01"]["passed"] is True


@pytest.mark.parametrize("mutation,check", [
    ("import_counts", "V01"), ("api_counts", "V02"),
    ("duplicate_review", "V03"), ("accepted_invalid_review", "V03"),
    ("changed_invalid_review", "V03"), ("pending_case", "V04"),
    ("unknown_status", "V04"), ("success_missing_ocr", "V04"),
    ("badscan_missing_reason", "V04"), ("badscan_wrong_status", "V04"),
    ("recovery_changed", "V05"), ("recovery_duplicate_ref", "V05"),
    ("export_db_member", "V06"), ("export_duplicate_id", "V06"),
    ("selected_not_exported", "V06"), ("wrong_hash", "V07"),
    ("wrong_receipt_key", "V07"), ("duplicate_ingestion", "V08"),
    ("wrong_delivery_id", "V08"), ("wrong_retention", "V10"),
    ("restore_changed", "V10"), ("duplicate_backup_name", "V10"),
])
def test_inconsistent_business_evidence_fails_target_check(evidence, mutation, check):
    directory, bundle = evidence
    if mutation == "import_counts":
        bundle["import_result"]["accepted"] = 2
    elif mutation == "api_counts":
        bundle["api_batch"]["status_counts"]["exported"] = 1
    elif mutation == "duplicate_review":
        bundle["invalid_reviews"] = [bundle["invalid_reviews"][0]] * 3
    elif mutation == "accepted_invalid_review":
        bundle["invalid_reviews"][0]["status_code"] = 200
    elif mutation == "changed_invalid_review":
        bundle["invalid_reviews"][0]["after_status"] = "stage2_approved"
    elif mutation == "pending_case":
        bundle["db_cases"][0]["status"] = "pending"
    elif mutation == "unknown_status":
        bundle["db_cases"][0]["status"] = "processing_forever"
    elif mutation == "success_missing_ocr":
        del bundle["db_cases"][0]["ocr_fields"]
    elif mutation == "badscan_missing_reason":
        del bundle["db_cases"][2]["ocr_failure_reason"]
    elif mutation == "badscan_wrong_status":
        bundle["db_cases"][2]["status"] = "stage1_rejected"
    elif mutation == "recovery_changed":
        bundle["recovery"]["recovered"][1]["ocr_fields"]["full_name"] = "Different"
    elif mutation == "recovery_duplicate_ref":
        bundle["recovery"]["recovered"].append(copy.deepcopy(bundle["recovery"]["recovered"][0]))
    elif mutation == "export_db_member":
        bundle["export"]["db_case_ids"] = ["C-1"]
    elif mutation == "export_duplicate_id":
        bundle["export"]["expected_case_ids"] = ["C-1", "C-2", "C-2"]
    elif mutation == "selected_not_exported":
        bundle["db_cases"][0]["status"] = "stage2_approved"
    elif mutation == "wrong_hash":
        bundle["export"]["sha256"] = "0" * 64
    elif mutation == "wrong_receipt_key":
        bundle["export"]["receipt"]["idempotency_key"] = "other-export"
    elif mutation == "duplicate_ingestion":
        bundle["export"]["debug_deliveries"].append(copy.deepcopy(bundle["export"]["receipt"]))
    elif mutation == "wrong_delivery_id":
        bundle["export"]["debug_deliveries"][0]["delivery_id"] = "DLV-9999"
    elif mutation == "wrong_retention":
        bundle["backup"]["after"] = [f"backup-{n:02}.sqlite3" for n in range(2, 9)]
    elif mutation == "restore_changed":
        bundle["backup"]["restored_cases"][1]["nested"]["review"] = [1]
    elif mutation == "duplicate_backup_name":
        bundle["backup"]["before"].append("backup-09.sqlite3")
    assert verify(bundle, directory)[check]["passed"] is False


@pytest.mark.parametrize("content", [
    b"case_id,case_ref\nC-1,REF-1\n",
    b"case_id,case_ref\nC-1,REF-1\nC-2,REF-2\nC-2,REF-2\n",
    b"case_ref\nREF-1\nREF-2\n",
    b"case_id,case_ref\n,REF-1\nC-2,REF-2\n",
])
def test_csv_membership_is_read_from_real_file(evidence, content):
    directory, bundle = evidence
    (directory / "export.csv").write_bytes(content)
    assert verify(bundle, directory)["V06"]["passed"] is False


def test_missing_csv_fails_membership_and_hash_checks(evidence):
    directory, bundle = evidence
    (directory / "export.csv").unlink()
    results = verify(bundle, directory)
    assert results["V06"]["passed"] is False
    assert results["V07"]["passed"] is False


def test_hash_uses_actual_bytes_even_when_csv_membership_is_unchanged(evidence):
    directory, bundle = evidence
    (directory / "export.csv").write_bytes(CSV_BYTES.replace(b"\n", b"\r\n"))
    results = verify(bundle, directory)
    assert results["V06"]["passed"] is True
    assert results["V07"]["passed"] is False


@pytest.mark.parametrize("absolute", [False, True])
def test_csv_cannot_escape_evidence_directory(evidence, absolute):
    directory, bundle = evidence
    outside = directory.parent / (directory.name + "-outside.csv")
    outside.write_bytes(CSV_BYTES)
    bundle["export"]["csv_file"] = str(outside) if absolute else "../" + outside.name
    results = verify(bundle, directory)
    assert results["V06"]["passed"] is False
    assert results["V07"]["passed"] is False


@pytest.mark.parametrize("key,check", [
    ("import_result", "V01"), ("api_batch", "V02"), ("invalid_reviews", "V03"),
    ("db_cases", "V04"), ("recovery", "V05"), ("export", "V06"), ("backup", "V10"),
])
def test_missing_section_is_failed_not_skipped(evidence, key, check):
    directory, bundle = evidence
    del bundle[key]
    assert verify(bundle, directory)[check]["passed"] is False


@pytest.mark.parametrize("bad_value", [None, [], "invalid", 0])
def test_malformed_sections_fail_without_crashing(evidence, bad_value):
    directory, bundle = evidence
    for key in bundle:
        bundle[key] = bad_value
    results = verify(bundle, directory)
    assert set(results) == CHECK_IDS
    assert not any(row["passed"] for row in results.values())


def test_review_distinctness_uses_explicit_testcase_when_statuses_match(evidence):
    directory, bundle = evidence
    for review in bundle["invalid_reviews"]:
        review["before_status"] = review["after_status"] = "pending"
    assert verify(bundle, directory)["V03"]["passed"] is True


def test_review_distinctness_falls_back_to_stage_and_decision(evidence):
    directory, bundle = evidence
    for review, (stage, decision) in zip(
        bundle["invalid_reviews"], [(1, "approve"), (1, "reject"), (2, "approve")]
    ):
        del review["testcase"]
        review["before_status"] = review["after_status"] = "pending"
        review["stage"], review["decision"] = stage, decision
    assert verify(bundle, directory)["V03"]["passed"] is True


def test_review_distinctness_can_use_three_distinct_status_triples(evidence):
    directory, bundle = evidence
    for review in bundle["invalid_reviews"]:
        for key in ("testcase", "stage", "decision"):
            del review[key]
    assert verify(bundle, directory)["V03"]["passed"] is True


def test_review_mixed_optional_metadata_does_not_turn_one_request_into_three(evidence):
    directory, bundle = evidence
    identical = {"before_status": "pending", "status_code": 409, "after_status": "pending"}
    bundle["invalid_reviews"] = [
        {**identical, "testcase": "same_request", "stage": 1, "decision": "approve"},
        {**identical, "stage": 1, "decision": "approve"}, identical,
    ]
    assert verify(bundle, directory)["V03"]["passed"] is False


def test_review_uses_one_common_request_scheme_when_only_some_have_labels(evidence):
    directory, bundle = evidence
    del bundle["invalid_reviews"][1]["testcase"]
    del bundle["invalid_reviews"][2]["testcase"]
    assert verify(bundle, directory)["V03"]["passed"] is True


@pytest.mark.parametrize("original,replacement", [(True, 1), (False, 0), (1, 1.0)])
def test_recovery_comparison_preserves_nested_json_value_types(evidence, original, replacement):
    directory, bundle = evidence
    bundle["recovery"]["clean"][0]["ocr_fields"]["audit"] = [{"checked": original}]
    bundle["recovery"]["recovered"][1]["ocr_fields"]["audit"] = [{"checked": replacement}]
    assert verify(bundle, directory)["V05"]["passed"] is False


@pytest.mark.parametrize("original,replacement", [(True, 1), (False, 0), (1, 1.0)])
def test_backup_comparison_preserves_nested_json_value_types(evidence, original, replacement):
    directory, bundle = evidence
    bundle["backup"]["source_cases"][0]["nested"]["review"] = [original]
    bundle["backup"]["restored_cases"][1]["nested"]["review"] = [replacement]
    assert verify(bundle, directory)["V10"]["passed"] is False


def test_empty_recovery_lists_are_missing_evidence_not_proof_of_recovery(evidence):
    directory, bundle = evidence
    bundle["recovery"] = {"clean": [], "recovered": []}
    assert verify(bundle, directory)["V05"]["passed"] is False


def test_recovery_accepts_null_ocr_fields_for_failed_cases(evidence):
    directory, bundle = evidence
    bundle["recovery"]["clean"][1]["ocr_fields"] = None
    bundle["recovery"]["recovered"][0]["ocr_fields"] = None
    assert verify(bundle, directory)["V05"]["passed"] is True


def test_recovery_preserves_null_versus_empty_object(evidence):
    directory, bundle = evidence
    bundle["recovery"]["clean"][1]["ocr_fields"] = None
    assert verify(bundle, directory)["V05"]["passed"] is False


def test_recovery_requires_fields_for_successful_cases(evidence):
    directory, bundle = evidence
    bundle["recovery"]["clean"][0]["ocr_fields"] = None
    bundle["recovery"]["recovered"][1]["ocr_fields"] = None
    assert verify(bundle, directory)["V05"]["passed"] is False


def test_matching_pending_rows_do_not_prove_completed_recovery(evidence):
    directory, bundle = evidence
    bundle["recovery"]["clean"][0]["status"] = "pending"
    bundle["recovery"]["recovered"][1]["status"] = "pending"
    assert verify(bundle, directory)["V05"]["passed"] is False


def test_empty_backup_lists_do_not_prove_a_successful_backup(evidence):
    directory, bundle = evidence
    bundle["backup"]["before"] = bundle["backup"]["after"] = []
    assert verify(bundle, directory)["V10"]["passed"] is False


def test_other_export_deliveries_do_not_count_as_duplicate_ingestion(evidence):
    directory, bundle = evidence
    bundle["export"]["debug_deliveries"].append(
        {"idempotency_key": "another-export", "delivery_id": "DLV-0002"})
    assert verify(bundle, directory)["V08"]["passed"] is True


def test_backup_with_fewer_than_seven_keeps_all(evidence):
    directory, bundle = evidence
    bundle["backup"]["before"] = ["backup-02.sqlite3", "backup-01.sqlite3"]
    bundle["backup"]["after"] = ["backup-01.sqlite3", "backup-02.sqlite3"]
    assert verify(bundle, directory)["V10"]["passed"] is True


def run_cli(directory):
    assert CHECKER.is_file(), "Evidence checker implementation is missing"
    return subprocess.run([sys.executable, str(CHECKER), "--evidence-dir", str(directory)],
                          cwd=directory, capture_output=True, text=True, timeout=10)


@pytest.mark.parametrize("valid", [True, False])
def test_cli_writes_machine_readable_results_and_exit_status(evidence, valid):
    directory, bundle = evidence
    if not valid:
        bundle["api_batch"]["total_cases"] = 99
    (directory / "crosscheck-input.json").write_text(json.dumps(bundle), encoding="utf-8")
    result = run_cli(directory)
    assert result.returncode == (0 if valid else 1), result.stderr
    report = json.loads((directory / "verification.json").read_text(encoding="utf-8"))
    assert report["passed"] is valid
    assert len(report["checks"]) == 9
    assert ("PASS" if valid else "FAIL") in result.stdout
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("content", [None, "{not json", "[]"])
def test_cli_missing_or_malformed_input_is_nonzero_with_failed_report(evidence, content):
    directory, _ = evidence
    if content is not None:
        (directory / "crosscheck-input.json").write_text(content, encoding="utf-8")
    result = run_cli(directory)
    assert result.returncode == 1
    report = json.loads((directory / "verification.json").read_text(encoding="utf-8"))
    assert report["passed"] is False
    assert any(check["passed"] is False for check in report["checks"])
    assert "FAIL" in result.stdout
    assert "Traceback" not in result.stderr


def test_cli_path_escape_is_nonzero_even_if_external_file_matches_hash(evidence):
    directory, bundle = evidence
    outside = directory.parent / (directory.name + "-outside.csv")
    outside.write_bytes(CSV_BYTES)
    bundle["export"]["csv_file"] = str(outside)
    (directory / "crosscheck-input.json").write_text(json.dumps(bundle), encoding="utf-8")
    result = run_cli(directory)
    assert result.returncode == 1
    checks = json.loads((directory / "verification.json").read_text())["checks"]
    assert {row["check_id"] for row in checks if not row["passed"]} == {"V06", "V07"}
