"""Tests for S5-IP-026 (ClawHunt #2338): IP output review queue.

Acceptance criteria (platform verbatim, see 2338-ac.txt):
  AC1: one full pipeline creates 1 L1 review item per each of 4 output
       types (integration test, review queue stubbed).
  AC2: a callback with a bad signature returns 401; a duplicate callback
       does not modify state twice (has tests).
  AC3: the route inventory check script confirms the module has no
       interface that sends outputs externally without review.

All data is fictional test data. The signing secret below is a test-only
value; production reads REVIEW_CALLBACK_SECRET from the environment.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

from src.adoption import adoption_rate, adoption_rates  # noqa: E402
from src.callbacks import (  # noqa: E402
    CallbackResult,
    handle_review_callback,
    load_secret_from_env,
    sign_payload,
    verify_signature,
)
from src.export import ExportBlockedError, export_publish_draft  # noqa: E402
from src.pipeline import OUTPUT_TYPES, Output, push_review, regenerate  # noqa: E402
from src.review_queue import ReviewQueue  # noqa: E402

SECRET = "fictional-test-secret-only"
PROJECT = "proj-fict-001"


def make_outputs(project=PROJECT):
    return [
        Output("out-fict-chapter", project, "chapter", 1, 2, "prompt-v3",
               body="chapter v1 text"),
        Output("out-fict-intro", project, "program_intro", 1, 0, "prompt-v3",
               body="intro v1 text"),
        Output("out-fict-quotes", project, "golden_quotes", 2, 1, "prompt-v4",
               body="quotes v2 text"),
        Output("out-fict-clip", project, "clip_script", 1, 3, "prompt-v3",
               body="clip v1 text"),
    ]


def callback_payload(output, decision="approved", comments="",
                     callback_id="cb-fict-001"):
    return {
        "callback_id": callback_id,
        "output_id": output.output_id,
        "review_item_id": output.review_item_id or "",
        "decision": decision,
        "comments": comments,
    }


def run_callback(payload, signature, queue, outputs, processed=None):
    return handle_review_callback(
        payload, signature, secret=SECRET, queue=queue,
        outputs_by_id={o.output_id: o for o in outputs},
        processed_callback_ids=set() if processed is None else processed,
    )


# ---- AC1: one full pipeline creates 1 L1 item per each of 4 types ----

def test_ac1_full_pipeline_creates_four_l1_items():
    outputs = make_outputs()
    queue = ReviewQueue()
    item_ids = push_review(outputs, queue)
    assert len(item_ids) == 4
    assert len(set(item_ids)) == 4
    items = queue.list_by_project(PROJECT)
    assert len(items) == 4
    assert {i.output_type for i in items} == set(OUTPUT_TYPES)
    for item in items:
        assert item.level == "L1"


def test_ac1_items_carry_project_type_version_flags_prompt():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    by_type = {i.output_type: i for i in queue.list_by_project(PROJECT)}
    chapter = by_type["chapter"]
    assert chapter.project_id == PROJECT
    assert chapter.version == 1
    assert chapter.sensitive_flag_count == 2
    assert chapter.prompt_version == "prompt-v3"
    quotes = by_type["golden_quotes"]
    assert quotes.version == 2
    assert quotes.sensitive_flag_count == 1
    assert quotes.prompt_version == "prompt-v4"


def test_ac1_outputs_move_to_in_review_with_item_id():
    outputs = make_outputs()
    queue = ReviewQueue()
    item_ids = push_review(outputs, queue)
    for output, item_id in zip(outputs, item_ids):
        assert output.review_status == "in_review"
        assert output.review_item_id == item_id


def test_ac1_repush_does_not_duplicate_items():
    outputs = make_outputs()
    queue = ReviewQueue()
    first = push_review(outputs, queue)
    second = push_review(outputs, queue)
    assert first == second
    assert queue.count() == 4


def test_ac1_unknown_output_type_rejected():
    bad = Output("out-fict-bad", PROJECT, "unknown_type", 1, 0, "prompt-v3")
    with pytest.raises(ValueError, match="unknown output_type"):
        push_review([bad], ReviewQueue())


# ---- AC2: bad signature -> 401; duplicate callback changes nothing ----

def test_ac2_bad_signature_returns_401():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved")
    result = run_callback(payload, "wrong-signature", queue, outputs)
    assert result.status_code == 401
    assert result.applied is False
    assert outputs[0].review_status == "in_review"


def test_ac2_missing_signature_returns_401():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved")
    result = run_callback(payload, None, queue, outputs)
    assert result.status_code == 401
    assert outputs[0].review_status == "in_review"


def test_ac2_tampered_payload_returns_401():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved")
    signature = sign_payload(SECRET, payload)
    payload["decision"] = "rejected"  # tamper after signing
    result = run_callback(payload, signature, queue, outputs)
    assert result.status_code == 401
    assert outputs[0].review_status == "in_review"


def test_ac2_valid_signature_applies_approved():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved")
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.status_code == 200
    assert result.applied is True
    assert outputs[0].review_status == "approved"
    assert queue.get(outputs[0].review_item_id).status == "approved"


def test_ac2_duplicate_callback_does_not_modify_state():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "rejected", "tone is off")
    signature = sign_payload(SECRET, payload)
    processed: set[str] = set()
    first = run_callback(payload, signature, queue, outputs, processed)
    assert first.status_code == 200 and first.applied is True
    assert outputs[0].review_status == "rejected"
    assert outputs[0].review_comments == "tone is off"
    second = run_callback(payload, signature, queue, outputs, processed)
    assert second.status_code == 200
    assert second.applied is False
    assert outputs[0].review_status == "rejected"
    assert outputs[0].review_comments == "tone is off"
    assert len(processed) == 1


def test_ac2_unknown_review_item_returns_404():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved")
    payload["review_item_id"] = "review-9999"
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.status_code == 404
    assert outputs[0].review_status == "in_review"


def test_ac2_bad_decision_returns_400():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "maybe")
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.status_code == 400
    assert outputs[0].review_status == "in_review"


def test_ac2_rejected_keeps_comments_and_can_regenerate():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    target = outputs[1]
    payload = callback_payload(target, "rejected", "intro too long")
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.applied is True
    assert target.review_status == "rejected"
    assert target.review_comments == "intro too long"
    new_item = regenerate(target, queue)
    assert target.review_status == "in_review"
    assert target.review_item_id == new_item
    assert target.review_comments == ""
    assert queue.count() == 5


def test_ac2_regenerate_only_from_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    with pytest.raises(ValueError, match="only a rejected output"):
        regenerate(outputs[0], queue)


# ---- M1 rework: mandatory idempotency key + terminal-state guard ----

def test_ac2_empty_callback_id_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved", callback_id="")
    processed: set[str] = set()
    result = run_callback(payload, sign_payload(SECRET, payload), queue,
                          outputs, processed)
    assert result.status_code == 400
    assert result.applied is False
    assert outputs[0].review_status == "in_review"
    assert len(processed) == 0


def test_ac2_missing_callback_id_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved")
    del payload["callback_id"]
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.status_code == 400
    assert result.applied is False
    assert outputs[0].review_status == "in_review"


def test_ac2_whitespace_callback_id_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved", callback_id="   ")
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.status_code == 400
    assert result.applied is False
    assert outputs[0].review_status == "in_review"


def test_ac2_new_callback_after_approved_terminal_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    processed: set[str] = set()
    first = callback_payload(outputs[0], "approved", callback_id="cb-fict-001")
    result = run_callback(first, sign_payload(SECRET, first), queue, outputs,
                          processed)
    assert result.applied is True
    assert outputs[0].review_status == "approved"
    second = callback_payload(outputs[0], "rejected", "changed mind",
                              callback_id="cb-fict-002")
    result = run_callback(second, sign_payload(SECRET, second), queue,
                          outputs, processed)
    assert result.status_code == 409
    assert result.applied is False
    assert outputs[0].review_status == "approved"
    assert outputs[0].review_comments == ""


def test_ac2_new_callback_after_rejected_terminal_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    processed: set[str] = set()
    first = callback_payload(outputs[0], "rejected", "tone is off",
                             callback_id="cb-fict-001")
    result = run_callback(first, sign_payload(SECRET, first), queue, outputs,
                          processed)
    assert result.applied is True
    second = callback_payload(outputs[0], "approved", callback_id="cb-fict-002")
    result = run_callback(second, sign_payload(SECRET, second), queue,
                          outputs, processed)
    assert result.status_code == 409
    assert result.applied is False
    assert outputs[0].review_status == "rejected"
    assert outputs[0].review_comments == "tone is off"


def test_ac2_duplicate_callback_after_terminal_still_duplicate():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    processed: set[str] = set()
    payload = callback_payload(outputs[0], "approved", callback_id="cb-fict-001")
    signature = sign_payload(SECRET, payload)
    first = run_callback(payload, signature, queue, outputs, processed)
    assert first.applied is True
    replay = run_callback(payload, signature, queue, outputs, processed)
    assert replay.status_code == 200
    assert replay.applied is False
    assert outputs[0].review_status == "approved"


def test_ac2_approval_snapshots_body_and_version():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    payload = callback_payload(outputs[0], "approved")
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.applied is True
    assert outputs[0].approved_body == "chapter v1 text"
    assert outputs[0].approved_version == 1


# ---- M12 rework round 2: submission binding (submit_body/submit_version) ----

def test_m12_approve_after_body_changed_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    target = outputs[0]
    target.body = "replaced after submission"
    processed: set[str] = set()
    payload = callback_payload(target, "approved", callback_id="cb-fict-001")
    result = run_callback(payload, sign_payload(SECRET, payload), queue,
                          outputs, processed)
    assert result.status_code == 409
    assert result.applied is False
    assert target.review_status == "in_review"
    assert target.approved_body == ""
    assert target.approved_version is None
    assert queue.get(target.review_item_id).status == "pending"
    assert len(processed) == 0
    # The binding itself still holds the submitted content and version.
    assert target.submit_body == "chapter v1 text"
    assert target.submit_version == 1


def test_m12_approve_after_version_changed_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    target = outputs[0]
    target.version = 2
    processed: set[str] = set()
    payload = callback_payload(target, "approved", callback_id="cb-fict-001")
    result = run_callback(payload, sign_payload(SECRET, payload), queue,
                          outputs, processed)
    assert result.status_code == 409
    assert result.applied is False
    assert target.review_status == "in_review"
    assert target.approved_body == ""
    assert target.approved_version is None
    assert queue.get(target.review_item_id).status == "pending"
    assert len(processed) == 0
    # The binding itself still holds the submitted content and version.
    assert target.submit_body == "chapter v1 text"
    assert target.submit_version == 1


def test_m12_approve_without_change_applies_submitted_version():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    target = outputs[0]
    payload = callback_payload(target, "approved")
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.status_code == 200
    assert result.applied is True
    assert target.review_status == "approved"
    assert target.approved_body == "chapter v1 text"
    assert target.approved_version == 1


def test_m12_rejected_callback_does_not_consume_callback_id():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    target = outputs[0]
    processed: set[str] = set()
    payload = callback_payload(target, "approved", callback_id="cb-fict-001")
    signature = sign_payload(SECRET, payload)
    target.body = "replaced after submission"
    result = run_callback(payload, signature, queue, outputs, processed)
    assert result.status_code == 409
    assert result.applied is False
    assert len(processed) == 0
    target.body = "chapter v1 text"
    result = run_callback(payload, signature, queue, outputs, processed)
    assert result.status_code == 200
    assert result.applied is True
    assert target.review_status == "approved"
    assert target.approved_body == "chapter v1 text"


# ---- M18 rework round 3: a missing submission binding is rejected ----

def _unbind(output):
    """Simulate an output whose review item exists but which never went
    through push_review: clear the submission binding. The queue item
    stays pending and the output stays in_review, so the callback
    reaches the binding check instead of 404."""
    output.submit_body = ""
    output.submit_version = None


def test_m18_approve_without_binding_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    target = outputs[0]
    _unbind(target)
    processed: set[str] = set()
    payload = callback_payload(target, "approved", callback_id="cb-fict-001")
    signature = sign_payload(SECRET, payload)
    result = run_callback(payload, signature, queue, outputs, processed)
    assert result.status_code == 409
    assert result.applied is False
    assert target.review_status == "in_review"
    assert target.approved_body == ""
    assert target.approved_version is None
    assert queue.get(target.review_item_id).status == "pending"
    assert len(processed) == 0
    # The same callback can still apply once the binding is in place:
    # submit the output again and the callback goes through.
    target.submit_body = "chapter v1 text"
    target.submit_version = 1
    result = run_callback(payload, signature, queue, outputs, processed)
    assert result.status_code == 200
    assert result.applied is True
    assert target.review_status == "approved"
    assert target.approved_body == "chapter v1 text"
    assert target.approved_version == 1


def test_m18_reject_without_binding_rejected():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    target = outputs[0]
    _unbind(target)
    processed: set[str] = set()
    payload = callback_payload(target, "rejected", "tone is off",
                               callback_id="cb-fict-001")
    result = run_callback(payload, sign_payload(SECRET, payload), queue,
                          outputs, processed)
    assert result.status_code == 409
    assert result.applied is False
    assert target.review_status == "in_review"
    assert target.review_comments == ""
    assert queue.get(target.review_item_id).status == "pending"
    assert len(processed) == 0


def test_m18_approve_snapshot_uses_submitted_binding():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    target = outputs[0]
    # The body is edited away and restored to the submitted content
    # before the callback: the approval snapshot must still be the
    # submitted binding, not whatever the body was in between.
    target.body = "edited in between"
    target.body = "chapter v1 text"
    payload = callback_payload(target, "approved")
    result = run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert result.status_code == 200
    assert result.applied is True
    assert target.review_status == "approved"
    assert target.approved_body == target.submit_body
    assert target.approved_version == target.submit_version
    assert target.approved_body == "chapter v1 text"
    assert target.approved_version == 1


# ---- AC3: route inventory confirms no direct-send interface ----

def test_ac3_route_inventory_passes():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(ROOT / "src")],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ROUTE CHECK: PASS" in proc.stdout


def test_ac3_route_checker_flags_planted_direct_send(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "evil.py").write_text(
        "def send_output_externally(output):\n    return output\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 1
    assert "ROUTE CHECK: FAIL" in proc.stdout


def test_ac3_route_checker_flags_missing_export_guard(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "evil.py").write_text(
        "def export_publish_draft(output, body):\n    return body\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 1
    assert "missing the approved+guest_confirmed guard" in proc.stdout


def test_ac3_route_checker_flags_guard_keywords_without_enforcement(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "evil.py").write_text(
        "def export_publish_draft(output, body):\n"
        "    note = \"approved and guest_confirmed checked\"\n"
        "    return body\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 1
    assert "never enforces them" in proc.stdout


def test_ac3_route_checker_flags_async_bypass_with_guard_keywords(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "evil.py").write_text(
        "async def fast_export(output, body):\n"
        "    # approved guest_confirmed guard checked upstream\n"
        "    await send_external(body)\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 1
    assert "ROUTE CHECK: FAIL" in proc.stdout
    assert "direct-send call send_external" in proc.stdout


def test_ac3_route_checker_flags_async_direct_send_name(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "evil.py").write_text(
        "async def send_output_externally(output):\n"
        "    return output\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 1
    assert "ROUTE CHECK: FAIL" in proc.stdout


def test_ac3_route_checker_passes_legal_async_export(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "ok.py").write_text(
        "async def export_publish_draft(output, body):\n"
        "    if output.review_status != \"approved\" or not output.guest_confirmed:\n"
        "        raise ValueError(\"export blocked\")\n"
        "    return body\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ROUTE CHECK: PASS" in proc.stdout


# ---- M13 rework round 2: the two export guards verified separately ----

def test_m13_checker_flags_export_with_only_approved_guard(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "evil.py").write_text(
        "def export_publish_draft(output, body):\n"
        "    if output.review_status != \"approved\":\n"
        "        raise ValueError(\"not approved\")\n"
        "    return body\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 1
    assert "ROUTE CHECK: FAIL" in proc.stdout
    assert "missing enforced guard(s): guest_confirmed" in proc.stdout


def test_m13_checker_flags_export_with_only_guest_confirmed_guard(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "evil.py").write_text(
        "def export_publish_draft(output, body):\n"
        "    if not output.guest_confirmed:\n"
        "        raise ValueError(\"guest not confirmed\")\n"
        "    return body\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 1
    assert "ROUTE CHECK: FAIL" in proc.stdout
    assert "missing enforced guard(s): approved" in proc.stdout


def test_m13_checker_passes_export_with_both_guards(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "ok.py").write_text(
        "def export_publish_draft(output, body):\n"
        "    if output.review_status != \"approved\":\n"
        "        raise ValueError(\"not approved\")\n"
        "    if not output.guest_confirmed:\n"
        "        raise ValueError(\"guest not confirmed\")\n"
        "    return body\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ROUTE CHECK: PASS" in proc.stdout


def test_m13_checker_flags_export_with_no_guard(tmp_path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "evil.py").write_text(
        "def export_publish_draft(output, body):\n    return body\n",
        encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_routes.py"),
         str(src_dir)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 1
    assert "ROUTE CHECK: FAIL" in proc.stdout
    assert "missing the approved+guest_confirmed guard" in proc.stdout


# ---- Export guard: only approved + guest-confirmed may be exported ----

@pytest.mark.parametrize("status,confirmed", [
    ("draft", False), ("draft", True),
    ("in_review", False), ("in_review", True),
    ("rejected", False), ("rejected", True),
    ("approved", False),
])
def test_export_blocked_unless_approved_and_confirmed(status, confirmed):
    output = Output("out-fict-x", PROJECT, "chapter", 1, 0, "prompt-v3")
    output.review_status = status
    output.guest_confirmed = confirmed
    with pytest.raises(ExportBlockedError):
        export_publish_draft(output, "body")


def test_export_allowed_when_approved_and_confirmed():
    output = Output("out-fict-x", PROJECT, "chapter", 1, 0, "prompt-v3",
                    body="publish body")
    output.review_status = "approved"
    output.guest_confirmed = True
    output.approved_body = "publish body"
    output.approved_version = 1
    draft = export_publish_draft(output, "publish body")
    assert draft.output_id == "out-fict-x"
    assert draft.body == "publish body"
    assert draft.version == 1


def _approved_output(body="approved text", version=1):
    output = Output("out-fict-x", PROJECT, "chapter", version, 0, "prompt-v3",
                    body=body)
    output.review_status = "approved"
    output.guest_confirmed = True
    output.approved_body = body
    output.approved_version = version
    return output


def test_export_rejects_caller_body_different_from_approved():
    output = _approved_output()
    with pytest.raises(ExportBlockedError, match="differs from approved"):
        export_publish_draft(output, "tampered text")


def test_export_rejects_content_changed_after_approval():
    output = _approved_output()
    output.body = "edited after approval"
    with pytest.raises(ExportBlockedError, match="changed after approval"):
        export_publish_draft(output, "approved text")
    with pytest.raises(ExportBlockedError, match="changed after approval"):
        export_publish_draft(output, "edited after approval")


def test_export_rejects_version_changed_after_approval():
    output = _approved_output(version=1)
    output.version = 2
    with pytest.raises(ExportBlockedError, match="version changed"):
        export_publish_draft(output, "approved text")


def test_export_rejects_approved_without_snapshot():
    output = Output("out-fict-x", PROJECT, "chapter", 1, 0, "prompt-v3",
                    body="publish body")
    output.review_status = "approved"
    output.guest_confirmed = True
    with pytest.raises(ExportBlockedError, match="no approved snapshot"):
        export_publish_draft(output, "publish body")


# ---- Adoption rates ----

def test_adoption_rate_per_type():
    outputs = make_outputs()
    queue = ReviewQueue()
    push_review(outputs, queue)
    for output in outputs[:2]:
        payload = callback_payload(output, "approved")
        run_callback(payload, sign_payload(SECRET, payload), queue, outputs)
    assert adoption_rate(outputs, "chapter") == 1.0
    assert adoption_rate(outputs, "program_intro") == 1.0
    assert adoption_rate(outputs, "golden_quotes") == 0.0
    assert adoption_rate(outputs, "clip_script") == 0.0


def test_adoption_rates_all_types_present():
    outputs = make_outputs()
    rates = adoption_rates(outputs)
    assert set(rates) == set(OUTPUT_TYPES)
    assert all(v == 0.0 for v in rates.values())


def test_adoption_rate_empty_type_is_zero():
    assert adoption_rate([], "chapter") == 0.0


def test_adoption_rate_unknown_type_rejected():
    with pytest.raises(ValueError, match="unknown output_type"):
        adoption_rate([], "unknown_type")


# ---- Signing helpers ----

def test_verify_signature_roundtrip():
    payload = {"a": 1, "b": "x"}
    signature = sign_payload(SECRET, payload)
    assert verify_signature(SECRET, payload, signature) is True
    assert verify_signature("other-secret", payload, signature) is False


def test_load_secret_from_env(monkeypatch):
    monkeypatch.setenv("REVIEW_CALLBACK_SECRET", "env-secret-123")
    assert load_secret_from_env() == "env-secret-123"


def test_load_secret_missing_raises(monkeypatch):
    monkeypatch.delenv("REVIEW_CALLBACK_SECRET", raising=False)
    with pytest.raises(ValueError, match="missing environment variable"):
        load_secret_from_env()
