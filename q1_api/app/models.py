from datetime import date, datetime
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator


CaseStatus = Literal[
    "pending",
    "ocr_done",
    "ocr_failed",
    "stage1_approved",
    "stage1_rejected",
    "stage2_approved",
    "stage2_rejected",
    "exported",
]
CASE_STATUSES = get_args(CaseStatus)


class OriginalData(BaseModel):
    case_ref: str
    applicant_name: str
    id_number: str
    dob: date
    issue_date: date
    image_ref: str


class RowError(BaseModel):
    line: int
    case_ref: str
    field: str
    reason: str


class ImportResult(BaseModel):
    batch_id: str
    input_rows: int
    accepted: int
    rejected: int
    errors: list[RowError]


class BatchView(ImportResult):
    status_counts: dict[CaseStatus, int]
    total_cases: int


class CaseView(OriginalData):
    case_id: str
    batch_id: str
    status: CaseStatus
    ocr_fields: dict[str, str | float] | None
    ocr_failure_reason: str | None


class CasePage(BaseModel):
    page: int
    page_size: int
    total: int
    items: list[CaseView]


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Annotated[int, Field(strict=True, ge=1, le=2)]
    decision: Literal["approve", "reject"]
    reason: Annotated[str | None, Field(max_length=500)] = None

    @model_validator(mode="after")
    def rejection_has_reason(self):
        self.reason = self.reason.strip() if self.reason is not None else None
        if self.decision == "reject" and not self.reason:
            raise ValueError("A nonempty reason is required for rejection")
        return self


class ReviewEvent(BaseModel):
    event_id: str
    case_id: str
    actor_id: str
    stage: Literal[1, 2]
    decision: Literal["approve", "reject"]
    from_status: CaseStatus
    to_status: CaseStatus
    reason: str | None
    occurred_at: datetime
    request_id: str


class ReviewHistory(BaseModel):
    case_id: str
    history_complete: bool
    items: list[ReviewEvent]
