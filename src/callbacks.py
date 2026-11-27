"""Review-result callback handling for S5-IP-026 (ClawHunt #2338 sample).

POST /api/ip/review-callbacks behaviour, as a pure function so the tests
run without a web server: verify the HMAC signature, write the review
result back to the output, and ignore duplicate callbacks (idempotent).

This is a pure-function simulation of the callback: there is no real HTTP
route in this sample. Production mounts handle_review_callback at
POST /api/ip/review-callbacks; the interface shape is unchanged.

The signing secret is read only from the environment variable
REVIEW_CALLBACK_SECRET; it is never logged and never stored in a file.

Idempotency and state rules (M1 fix, 2026-11-28 rework):
- callback_id is a mandatory idempotency key: an empty, missing or
  whitespace-only callback_id is rejected with 400 and changes nothing.
- A callback_id seen before is a replay: 200, applied False, no change.
- approved / rejected are terminal states: once an output is in a
  terminal state, a callback with a *different* callback_id is rejected
  with 409 and changes nothing. Only a replay of the original callback
  (same callback_id) still returns 200 duplicate-ignored.
- On approval the callback snapshots the approved content and version
  (approved_body / approved_version) so export can bind to it (M2).
- Submission binding (M12 fix, 2026-11-28 rework round 2; M18 fix,
  2026-11-28 rework round 3): push_review binds submit_body /
  submit_version at submission time. A callback only applies when the
  output's current body and version still equal that binding; content
  or a version changed after submission is rejected with 409, changes
  nothing, and does not consume the callback_id, so the same callback
  can succeed once the submitted content is restored or the output is
  submitted again. A missing binding (submit_version is None: the
  output never went through push_review) is rejected with 409 as well,
  changes nothing, and does not consume the callback_id. The approval
  snapshot is taken directly from the binding (submit_body /
  submit_version), never whatever the body happens to be at callback
  time.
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
TERMINAL_STATUSES = ("approved", "rejected")


@dataclass
class CallbackResult:
    status_code: int  # 200 ok | 400 bad request | 401 bad signature
                      # 404 unknown item | 409 terminal state conflict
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
    if not isinstance(callback_id, str) or not callback_id.strip():
        return CallbackResult(
            400, False, "callback_id is required (idempotency key)")

    if callback_id in processed_callback_ids:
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

    if output.review_status in TERMINAL_STATUSES or item.status in TERMINAL_STATUSES:
        return CallbackResult(
            409, False,
            "review item already in terminal state %s" % output.review_status)

    # Submission binding (M12, M18): this callback was issued for the
    # version submitted for review. A missing binding (submit_version
    # is None: the output never went through push_review) has nothing
    # to approve: reject it (409), change nothing, and do not consume
    # the callback_id, so the same callback can still apply once the
    # output is submitted for review. If the content or version changed
    # after submission, the callback no longer refers to the current
    # output: reject it (409) the same way, so the same callback can
    # still apply once the submitted content is restored or the output
    # is submitted again.
    if output.submit_version is None:
        return CallbackResult(
            409, False,
            "missing submission binding: output was never submitted "
            "for review (submit_version is None); submit it first")
    if (output.body != output.submit_body
            or output.version != output.submit_version):
        return CallbackResult(
            409, False,
            "content or version changed after submission for review "
            "(submitted version %s)" % output.submit_version)

    if decision == "approved":
        output.review_status = "approved"
        item.status = "approved"
        # Snapshot the submitted binding directly (M18): the approval
        # covers exactly what was submitted for review, never whatever
        # the body happens to be at callback time.
        output.approved_body = output.submit_body
        output.approved_version = output.submit_version
    else:
        output.review_status = "rejected"
        output.review_comments = payload.get("comments", "")
        item.status = "rejected"
        output.approved_body = ""
        output.approved_version = None

    processed_callback_ids.add(callback_id)
    return CallbackResult(200, True, "applied")
