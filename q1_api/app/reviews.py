from .batches import case_view
from .db import RecordNotFound, transaction
from .models import CaseStatus, CaseView


REVIEW_TRANSITIONS: dict[tuple[int, str], tuple[CaseStatus, CaseStatus]] = {
    (1, "approve"): ("ocr_done", "stage1_approved"),
    (1, "reject"): ("ocr_done", "stage1_rejected"),
    (2, "approve"): ("stage1_approved", "stage2_approved"),
    (2, "reject"): ("stage1_approved", "stage2_rejected"),
}


class ReviewConflict(Exception):
    """The current case status does not allow the requested decision."""


def review_case(case_id: str, stage: int, decision: str, *, db_path: str) -> CaseView:
    required_status, target_status = REVIEW_TRANSITIONS[stage, decision]
    with transaction(db_path, write=True) as connection:
        updated = connection.execute(
            "UPDATE cases SET status = ? WHERE case_id = ? AND status = ?",
            (target_status, case_id, required_status),
        )
        case = connection.execute(
            "SELECT * FROM cases WHERE case_id = ?", (case_id,)
        ).fetchone()
        if case is None:
            raise RecordNotFound("Case not found")
        if updated.rowcount != 1:
            raise ReviewConflict(
                f"Stage {stage} review requires {required_status}. Current status is {case['status']}."
            )
        return case_view(case)
