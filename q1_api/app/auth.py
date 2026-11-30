"""FastAPI staff authentication and stage authorization."""
import json
import logging
import re
from uuid import uuid4
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .staff_settings import Principal, StaffAuth


bearer = HTTPBearer(auto_error=False, scheme_name="StaffBearer")
logger = logging.getLogger("uvicorn.error")


def correlation_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", value) else uuid4().hex


def authenticate_staff(request: Request,
                       credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Principal:
    config = getattr(request.app.state, "staff_auth", None)
    actor = None if config is None or credentials is None else config.authenticate(credentials.credentials)
    if actor is None:
        # Unauthenticated free text can itself contain copied secrets/IDs.
        request_id = uuid4().hex
        logger.warning(json.dumps({"event": "staff_auth_denied", "request_id": request_id,
                                   "route": getattr(request.scope.get("route"), "path", "/api")}))
        raise HTTPException(status_code=401, detail="Valid staff credentials required",
                            headers={"WWW-Authenticate": "Bearer", "X-Request-ID": request_id})
    return actor


def require_review_role(actor: Principal, stage: int):
    if ("officer" if stage == 1 else "supervisor") not in actor.roles:
        logger.warning(json.dumps({"event": "review_role_denied", "actor_id": actor.user_id, "stage": stage}))
        raise HTTPException(status_code=403, detail="Staff role does not permit this review stage")
