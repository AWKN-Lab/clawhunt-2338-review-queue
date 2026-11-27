"""Review-result callback handling for S5-IP-026 (ClawHunt #2338 sample).

POST /api/ip/review-callbacks behaviour, as a pure function so the tests
run without a web server: verify the HMAC signature, write the review
result back to the output, and ignore duplicate callbacks (idempotent).

The signing secret is read only from the environment variable
REVIEW_CALLBACK_SECRET; it is never logged and never stored in a file.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass

from src.pipeline import Output
from src.review_queue import ReviewQueue

SECRET_ENV_VAR = "REVIEW_CALLBACK_SECRET"


@dataclass
class CallbackResult:
    status_code: int  # 200 ok | 400 bad decision | 401 bad signature | 404 unknown item
    applied: bool  # True only when this callback changed state
    message: str


def load_secret_from_env() -> str:
    secret = os.environ.get(SECRET_ENV_VAR, "")
    if not secret:
        raise ValueError("missing environment variable %s" % SECRET_ENV_VAR)
    return secret


def sign_payload(secret: str, payload: dict) -> str:
    """HMAC-SHA256 over the canonical JSON (sorted keys, compact)."""
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, payload: dict, signature: str | None) -> bool:
    if not signature:
        return False
    expected = sign_payload(secret, payload)
    return hmac.compare_digest(expected, signature)


def handle_review_callback(
    payload: dict,
    signature: str | None,
    *,
    secret: str,
    queue: ReviewQueue,
    outputs_by_id: dict[str, Output],
    processed_callback_ids: set[str],
) -> CallbackResult:
    """Apply one review callback. Duplicate callbacks change nothing."""
    if not verify_signature(secret, payload, signature):
        return CallbackResult(401, False, "bad signature")

    callback_id = payload.get("callback_id", "")
    if callback_id and callback_id in processed_callback_ids:
        return CallbackResult(200, False, "duplicate callback ignored")

    decision = payload.get("decision")
    if decision not in ("approved", "rejected"):
        return CallbackResult(400, False, "decision must be approved or rejected")

    review_item_id = payload.get("review_item_id", "")
    item = queue.get(review_item_id)
    if item is None:
        return CallbackResult(404, False, "unknown review_item_id")

    output = outputs_by_id.get(payload.get("output_id", ""))
    if output is None or output.review_item_id != review_item_id:
        return CallbackResult(404, False, "output does not match review item")

    if decision == "approved":
        output.review_status = "approved"
        item.status = "approved"
    else:
        output.review_status = "rejected"
        output.review_comments = payload.get("comments", "")
        item.status = "rejected"

    if callback_id:
        processed_callback_ids.add(callback_id)
    return CallbackResult(200, True, "applied")
