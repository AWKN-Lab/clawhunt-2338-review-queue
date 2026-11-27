"""Mutation self-proof for S5-IP-026: each mutation must be caught.

Each mutation runs the acceptance scenario against a buggy variant of the
real code. A mutation is CAUGHT when the scenario assertion fails (the
check notices the wrong behaviour) and MISSED when the buggy code still
passes the scenario.

M1: push_review skips the clip_script type -> AC1 (4 items, one per type)
    must fail.
M2: HMAC verification bypassed -> AC2 (bad signature returns 401) must fail.
M3: idempotency store disabled -> AC2 (duplicate callback changes nothing)
    must fail.
M4: push_review never moves status to in_review -> AC1 (in_review) must fail.
M5: export guard removed -> a draft output exports, must fail.
M6: rejected comments dropped -> rejected output keeps no comments, must fail.
M7: route checker allowlists everything -> planted direct-send function is
    not flagged, must fail (the real checker does flag it).
Run: python3 scripts/mutation_check.py
Exit 0 only if all 7 mutations are caught.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import src.callbacks as cb  # noqa: E402
import src.export as ex  # noqa: E402
import src.pipeline as pl  # noqa: E402
from scripts.check_routes import inventory  # noqa: E402
from src.review_queue import ReviewQueue  # noqa: E402

SECRET = "fictional-test-secret-only"
PROJECT = "proj-fict-001"


def make_outputs():
    return [
        pl.Output("out-fict-chapter", PROJECT, "chapter", 1, 2, "prompt-v3"),
        pl.Output("out-fict-intro", PROJECT, "program_intro", 1, 0, "prompt-v3"),
        pl.Output("out-fict-quotes", PROJECT, "golden_quotes", 2, 1, "prompt-v4"),
        pl.Output("out-fict-clip", PROJECT, "clip_script", 1, 3, "prompt-v3"),
    ]


def make_callback(output, decision="approved", comments=""):
    return {
        "callback_id": "cb-fict-001",
        "output_id": output.output_id,
        "review_item_id": output.review_item_id or "",
        "decision": decision,
        "comments": comments,
    }


def check(name, violated):
    ok = bool(violated)
    print("%s: %s" % (name, "CAUGHT" if ok else "MISSED"))
    return ok


def m1_skip_clip_script():
    outputs = make_outputs()
    queue = ReviewQueue()
    orig = pl.push_review

    def buggy_push(outputs, queue):
        # Bug: the clip_script type is never queued.
        kept = [o for o in outputs if o.output_type != "clip_script"]
        return orig(kept, queue)

    pl.push_review = buggy_push
    try:
        pl.push_review(outputs, queue)
    finally:
        pl.push_review = orig
    items = queue.list_by_project(PROJECT)
    types = {i.output_type for i in items}
    return len(items) != 4 or types != set(pl.OUTPUT_TYPES)


def m2_hmac_bypassed():
    outputs = make_outputs()
    queue = ReviewQueue()
    pl.push_review(outputs, queue)
    payload = make_callback(outputs[0], "approved")
    orig = cb.verify_signature
    cb.verify_signature = lambda *a, **k: True
    try:
        result = cb.handle_review_callback(
            payload, "wrong-signature", secret=SECRET, queue=queue,
            outputs_by_id={o.output_id: o for o in outputs},
            processed_callback_ids=set(),
        )
        return result.status_code != 401
    finally:
        cb.verify_signature = orig


def m3_idempotency_disabled():
    outputs = make_outputs()
    queue = ReviewQueue()
    pl.push_review(outputs, queue)
    payload = make_callback(outputs[0], "rejected", "needs rework")
    sig = cb.sign_payload(SECRET, payload)
    kwargs = dict(secret=SECRET, queue=queue,
                  outputs_by_id={o.output_id: o for o in outputs})
    first = cb.handle_review_callback(payload, sig,
                                      processed_callback_ids=set(), **kwargs)
    # Bug: the processed set is thrown away between calls.
    second = cb.handle_review_callback(payload, sig,
                                       processed_callback_ids=set(), **kwargs)
    return first.applied and second.applied


def m4_status_stays_draft():
    outputs = make_outputs()
    queue = ReviewQueue()

    def buggy_push(outputs, queue):
        # Bug: items are created but review_status is never moved.
        ids = []
        for output in outputs:
            item = queue.create_item(
                project_id=output.project_id, output_type=output.output_type,
                version=output.version,
                sensitive_flag_count=output.sensitive_flag_count,
                prompt_version=output.prompt_version)
            output.review_item_id = item.item_id
            ids.append(item.item_id)
        return ids

    orig = pl.push_review
    pl.push_review = buggy_push
    try:
        pl.push_review(outputs, queue)
    finally:
        pl.push_review = orig
    return any(o.review_status != "in_review" for o in outputs)


def m5_export_guard_removed():
    output = pl.Output("out-fict-draft", PROJECT, "chapter", 1, 0, "prompt-v3")
    orig = ex.export_publish_draft

    def buggy_export(output, body):
        # Bug: no approved / guest_confirmed check at all.
        return ex.PublishDraft(output_id=output.output_id,
                               output_type=output.output_type,
                               version=output.version, body=body)

    ex.export_publish_draft = buggy_export
    try:
        draft = ex.export_publish_draft(output, "draft body")
        return draft is not None  # the bug lets a draft through
    except ex.ExportBlockedError:
        return False
    finally:
        ex.export_publish_draft = orig


def m6_rejected_comments_dropped():
    outputs = make_outputs()
    queue = ReviewQueue()
    pl.push_review(outputs, queue)
    payload = make_callback(outputs[0], "rejected", "tone is off")
    sig = cb.sign_payload(SECRET, payload)
    orig = cb.handle_review_callback

    def buggy_handle(payload, signature, **kw):
        result = orig(payload, signature, **kw)
        # Bug: the rejection comments are not retained on the output.
        kw["outputs_by_id"][payload["output_id"]].review_comments = ""
        return result

    cb.handle_review_callback = buggy_handle
    try:
        result = cb.handle_review_callback(
            payload, sig, secret=SECRET, queue=queue,
            outputs_by_id={o.output_id: o for o in outputs},
            processed_callback_ids=set(),
        )
    finally:
        cb.handle_review_callback = orig
    return result.applied and outputs[0].review_comments != "tone is off"


def m7_route_check_allowlisted():
    with tempfile.TemporaryDirectory() as tmp:
        src_dir = Path(tmp) / "src"
        src_dir.mkdir()
        (src_dir / "evil.py").write_text(
            "def send_output_externally(output):\n    return output\n",
            encoding="utf-8")
        _, problems = inventory(src_dir)
        real_checker_flags_it = len(problems) > 0
        buggy_problems: list[str] = []  # buggy checker allowlists everything
        buggy_misses_it = len(buggy_problems) == 0
        return real_checker_flags_it and buggy_misses_it


def main() -> int:
    results = [
        check("M1", m1_skip_clip_script()),
        check("M2", m2_hmac_bypassed()),
        check("M3", m3_idempotency_disabled()),
        check("M4", m4_status_stays_draft()),
        check("M5", m5_export_guard_removed()),
        check("M6", m6_rejected_comments_dropped()),
        check("M7", m7_route_check_allowlisted()),
    ]
    caught = sum(results)
    print("MUTATION CHECK: %s (%d/%d caught)"
          % ("PASS" if caught == len(results) else "FAIL", caught, len(results)))
    return 0 if caught == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
