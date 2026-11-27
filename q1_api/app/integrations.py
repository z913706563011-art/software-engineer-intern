"""Vendor contracts, validated configuration, and bounded HTTP retries."""
import asyncio
from dataclasses import dataclass
from datetime import date
import math
import os
from pathlib import Path
import re
import time

import httpx


@dataclass(frozen=True)
class RetryPolicy:
    connect: float
    read: float
    attempts: int
    backoff: float

    @classmethod
    def from_env(cls, prefix: str):
        values = []
        for suffix, default in (("CONNECT_TIMEOUT", "2"), ("READ_TIMEOUT", "3"),
                                ("MAX_ATTEMPTS", "3"), ("BACKOFF", "0.5")):
            name = f"{prefix}_{suffix}"
            try:
                value = int(os.environ.get(name, default)) if suffix == "MAX_ATTEMPTS" else float(os.environ.get(name, default))
                if not math.isfinite(value) or value < 0 or (suffix != "BACKOFF" and value == 0):
                    raise ValueError
            except (ValueError, OverflowError) as error:
                raise ValueError(f"Invalid {name}") from error
            values.append(value)
        return cls(*values)

    @property
    def timeout(self):
        return httpx.Timeout(self.read, connect=self.connect)


@dataclass(frozen=True)
class Settings:
    ocr_url: str
    onboarding_url: str
    ocr: RetryPolicy
    onboarding: RetryPolicy
    seed_sample: bool
    sample_path: str

    @classmethod
    def from_env(cls):
        seed = os.environ.get("SEED_SAMPLE", "0")
        if seed not in ("0", "1"):
            raise ValueError("Invalid SEED_SAMPLE; use 0 or 1")
        urls = []
        for name, default in (("OCR_URL", "http://localhost:9100/ocr/parse"),
                              ("ONBOARDING_URL", "http://localhost:9200/ingest")):
            value = os.environ.get(name, default)
            try:
                parsed = httpx.URL(value)
                if parsed.scheme not in ("http", "https") or not parsed.host:
                    raise ValueError
            except (ValueError, httpx.InvalidURL) as error:
                raise ValueError(f"Invalid {name}; use an HTTP(S) service URL") from error
            urls.append(value)
        default_sample = Path(__file__).resolve().parents[2] / "data" / "account_applications.csv"
        return cls(*urls,
                   RetryPolicy.from_env("OCR"), RetryPolicy.from_env("ONBOARDING"),
                   seed == "1", os.environ.get("SAMPLE_DATA_PATH", str(default_sample)))


def finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate_ocr(value):
    if not isinstance(value, dict):
        raise ValueError("OCR response must be an object")
    fields = {}
    for key in ("id_number", "full_name", "dob", "issue_date"):
        field = value.get(key)
        if not isinstance(field, str) or not field.strip():
            raise ValueError(f"Missing or invalid OCR {key}")
        if key in ("dob", "issue_date"):
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", field):
                raise ValueError(f"Invalid OCR {key} date format")
            date.fromisoformat(field)
        fields[key] = field
    confidence = value.get("confidence")
    if not finite_number(confidence) or not 0 <= confidence <= 1:
        raise ValueError("Invalid OCR confidence")
    fields["confidence"] = confidence
    return fields


def validate_receipt(value, export):
    if not isinstance(value, dict):
        raise ValueError("Receipt must be an object")
    for field in ("sha256", "idempotency_key", "file_name"):
        if value.get(field) != export[field]:
            raise ValueError(f"Receipt {field} does not match export")
    if not isinstance(value.get("delivery_id"), str) or not value["delivery_id"].strip():
        raise ValueError("Receipt delivery_id is missing")
    if type(value.get("attempts")) is not int or value["attempts"] < 1:
        raise ValueError("Receipt attempts is invalid")
    if not finite_number(value.get("ingested_at")):
        raise ValueError("Receipt ingested_at is invalid")
    return value


async def request_result(client, url, policy, validate, audit, **kwargs):
    """Return validated data or a staff-visible reason; cancellation stays recoverable."""
    for attempt in range(1, policy.attempts + 1):
        started = time.monotonic()
        transient = False
        data, reason, outcome = None, None, "invalid_response"
        try:
            response = await asyncio.wait_for(
                client.post(url, timeout=policy.timeout, **kwargs),
                timeout=policy.connect + policy.read,
            )
            if response.status_code == 200:
                data = validate(response.json())
                outcome = "ok"
            else:
                try:
                    detail = response.json().get("error", response.text)
                except (ValueError, AttributeError):
                    detail = response.text
                reason = str(detail)[:500]
                transient = response.status_code == 500
                outcome = f"http_{response.status_code}"
                if response.status_code != 422:
                    reason = f"HTTP {response.status_code}: {reason}"
        except (httpx.TimeoutException, asyncio.TimeoutError) as error:
            reason, outcome, transient = f"timeout: {str(error) or 'attempt deadline exceeded'}", "timeout", True
        except httpx.TransportError as error:
            reason, outcome, transient = f"network error: {error}", "network_error", True
        except httpx.DecodingError as error:
            reason = f"Invalid vendor response encoding: {error}"[:500]
        except (ValueError, TypeError) as error:
            reason = f"Invalid vendor response: {error}"[:500]
        await audit(attempt, outcome, reason, (time.monotonic() - started) * 1000)
        if data is not None:
            return data, None
        if not transient:
            return None, reason
        if attempt < policy.attempts:
            await asyncio.sleep(policy.backoff * 2 ** (attempt - 1))
    return None, f"Retries exhausted after {policy.attempts} attempts: {reason}"
