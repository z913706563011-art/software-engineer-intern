"""Standard-library staff configuration, shared with local setup tools."""
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re

@dataclass(frozen=True)
class Principal:
    user_id: str
    roles: frozenset[str]


class StaffAuth:
    def __init__(self, entries):
        self.entries = entries

    @classmethod
    def from_env(cls):
        try:
            text = os.environ.get("STAFF_IDENTITIES_JSON")
            if text is None:
                default = Path(__file__).resolve().parents[2] / ".local/staff-identities.json"
                text = Path(os.environ.get("STAFF_IDENTITIES_FILE", str(default))).read_text(encoding="utf-8")
            return cls.from_text(text)
        except (OSError, ValueError, TypeError):
            raise ValueError("Invalid or missing STAFF_IDENTITIES_JSON / STAFF_IDENTITIES_FILE configuration") from None

    @classmethod
    def from_text(cls, text):
        try:
            values = json.loads(text)
            if not isinstance(values, list) or not values:
                raise ValueError
            entries, users, hashes = [], set(), set()
            for value in values:
                if not isinstance(value, dict) or set(value) != {"user_id", "roles", "token_sha256"}:
                    raise ValueError
                user, roles, digest = value["user_id"], value["roles"], value["token_sha256"]
                if (not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", user)
                        or not isinstance(roles, list) or not roles
                        or any(role not in ("officer", "supervisor") for role in roles)
                        or len(set(roles)) != len(roles)
                        or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                        or user in users or digest in hashes):
                    raise ValueError
                users.add(user)
                hashes.add(digest)
                entries.append((digest, Principal(user, frozenset(roles))))
            return cls(tuple(entries))
        except (OSError, ValueError, TypeError, KeyError):
            raise ValueError("Invalid or missing STAFF_IDENTITIES_JSON / STAFF_IDENTITIES_FILE configuration") from None

    def authenticate(self, token):
        if not isinstance(token, str) or not 16 <= len(token) <= 512:
            return None
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        for expected, principal in self.entries:
            if hmac.compare_digest(digest, expected):
                return principal
        return None


