from datetime import datetime, timezone
import json
import logging
from uuid import uuid4

from .auth import Principal, require_review_role
from .batches import case_view
from .db import RecordNotFound, transaction
from .models import CaseStatus, CaseView, ReviewHistory


REVIEW_TRANSITIONS: dict[tuple[int, str], tuple[CaseStatus, CaseStatus]] = {
    (1, "approve"): ("ocr_done", "stage1_approved"),
    (1, "reject"): ("ocr_done", "stage1_rejected"),
    (2, "approve"): ("stage1_approved", "stage2_approved"),
    (2, "reject"): ("stage1_approved", "stage2_rejected"),
}


class ReviewConflict(Exception):
    """The current case status does not allow the requested decision."""


class ReviewPermission(Exception):
    """The same authenticated person cannot perform both review stages."""


class ReviewInput(Exception):
    """Sensitive identifiers must not be copied into permanent review text."""


logger = logging.getLogger("uvicorn.error")


def review_case(case_id: str, stage: int, decision: str, *, actor: Principal,
                reason: str | None, request_id: str, db_path: str,
                request_id_from_client: bool = False) -> CaseView:
    require_review_role(actor, stage)
    required_status, target_status = REVIEW_TRANSITIONS[stage, decision]
    reason = reason.strip() if reason is not None else None
    if (decision == "reject" and not reason) or (reason is not None and len(reason) > 500):
        raise ValueError("Invalid review reason")
    with transaction(db_path, write=True) as connection:
        current = connection.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if current is None:
            raise RecordNotFound("Case not found")
        identifiers = {current["id_number"]}
        if current["ocr_fields"]:
            identifiers.add(json.loads(current["ocr_fields"]).get("id_number"))
        if any(identifier and (identifier in (reason or "") or
               (request_id_from_client and identifier in request_id)) for identifier in identifiers):
            raise ReviewInput("Do not copy identity document numbers into review notes or request IDs")
        if current["status"] != required_status:
            raise ReviewConflict(f"Stage {stage} review requires {required_status}. Current status is {current['status']}.")
        if stage == 2:
            first = connection.execute("SELECT actor_id FROM review_events WHERE case_id=? AND stage=1 AND decision='approve'", (case_id,)).fetchone()
            if first is None:
                raise ReviewConflict("First-stage reviewer is unknown; re-import this legacy case for fresh review")
            if first["actor_id"] == actor.user_id:
                logger.warning(json.dumps({"event": "same_person_review_denied", "case_id": case_id,
                                           "actor_id": actor.user_id, "request_id": request_id}))
                raise ReviewPermission("A different person must perform the second review")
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
        connection.execute("""INSERT INTO review_events(event_id,case_id,actor_id,stage,decision,
            from_status,to_status,reason,occurred_at,request_id) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (uuid4().hex, case_id, actor.user_id, stage, decision, required_status, target_status,
             reason, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), request_id))
        return case_view(case)


def review_history(case_id: str, *, db_path: str) -> ReviewHistory:
    with transaction(db_path) as connection:
        case = connection.execute("SELECT status FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if case is None:
            raise RecordNotFound("Case not found")
        events = [dict(row) for row in connection.execute("SELECT * FROM review_events WHERE case_id=? ORDER BY stage", (case_id,))]
        gap = connection.execute("SELECT 1 FROM review_history_gaps WHERE case_id=?", (case_id,)).fetchone()
        expected = {"stage1_approved": 1, "stage1_rejected": 1, "stage2_approved": 2,
                    "stage2_rejected": 2, "exported": 2}.get(case["status"], 0)
        return ReviewHistory(case_id=case_id, history_complete=gap is None and len(events) == expected, items=events)
