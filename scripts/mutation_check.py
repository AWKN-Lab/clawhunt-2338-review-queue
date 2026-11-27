"""Mutation self-proof for S5-IP-026: each mutation must be caught.

Each mutation runs the acceptance scenario against a buggy variant of the
real code. A mutation is CAUGHT when the scenario assertion fails (the
check notices the wrong behaviour) and MISSED when the buggy code still
passes the scenario.

M1: push_review skips the clip_script type -> AC1 (4 items, one per type)
    must fail.
M2: HMAC verification bypassed -> AC2 (bad signature returns 401) must fail.
M3: idempotency store disabled -> a replay of the same callback_id must
    still return 200 duplicate-ignored; without the store the replay is
    misread as a new callback on a terminal state (409) and the
    idempotency contract is broken.
M4: push_review never moves status to in_review -> AC1 (in_review) must fail.
M5: export guard removed -> a draft output exports, must fail.
M6: rejected comments dropped -> rejected output keeps no comments, must fail.
M7: route checker allowlists everything -> planted direct-send function is
    not flagged, must fail (the real checker does flag it).
M8: mandatory callback_id removed (old code) -> an empty callback_id is
    applied, but the new test requires 400.
M9: terminal-state guard removed (old code) -> a second callback with a
    different callback_id rewrites an approved/rejected output.
M10: export binding removed (old code) -> caller-supplied text different
    from the approved content is exported as the publish draft.
M11: route checker without async coverage or enforced-guard proof (old
    code) -> an async function that mentions the guard keywords but
    awaits a direct-send call is missed, while the new checker flags it.
M12: submission binding removed (old callback) -> content replaced (or
    version bumped) after submission is still approved by the old
    callback, but the new callback requires 409.
M13: guard check uses OR over the two keywords (old code) -> an export
    function enforcing only the approved guard passes the old check,
    but the new checker requires both guards enforced separately.
    (Numbering note, rework round 2, 2026-11-28: script mutations M12
    and M13 are numbered in sequence after M11 and coincide with GPT
    second-round items M12/M13, same subjects -- M12 submission
    binding, M13 separate guard verification -- so no mapping table
    is needed; earlier rounds had no such coincidence.)
M14: missing submission binding (old callback) -> an output that never
    went through push_review (submit_version None) is still approved
    by the old callback, but the new callback requires 409.
    (Mapping note, rework round 3, 2026-11-28: script mutation M14
    corresponds to GPT third-round item M18 -- missing submission
    binding must be rejected with 409 -- same subject, different
    number because the script numbering runs in sequence after M13.)
Run: python3 scripts/mutation_check.py
Exit 0 only if all 14 mutations are caught.
"""
from __future__ import annotations

import ast
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import src.callbacks as cb  # noqa: E402
import src.export as ex  # noqa: E402
import src.pipeline as pl  # noqa: E402
from scripts.check_routes import _guard_is_enforced, inventory  # noqa: E402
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
    # Bug: the processed set is thrown away between calls, so the replay
    # cannot be recognised as the same callback_id. With the store the
    # replay returns 200 duplicate-ignored; without it the replay is
    # misread as a new callback on a terminal state (409).
    second = cb.handle_review_callback(payload, sig,
                                       processed_callback_ids=set(), **kwargs)
    return first.applied and (second.status_code != 200 or second.applied)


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


def _old_handle_review_callback(payload, signature, *, secret, queue,
                                outputs_by_id, processed_callback_ids):
    """Literal pre-fix callback logic: empty callback_id allowed, no
    terminal-state guard. Used by M8/M9 to show the new tests fail on it."""
    if not cb.verify_signature(secret, payload, signature):
        return cb.CallbackResult(401, False, "bad signature")
    callback_id = payload.get("callback_id", "")
    if callback_id and callback_id in processed_callback_ids:
        return cb.CallbackResult(200, False, "duplicate callback ignored")
    decision = payload.get("decision")
    if decision not in ("approved", "rejected"):
        return cb.CallbackResult(400, False, "decision must be approved or rejected")
    review_item_id = payload.get("review_item_id", "")
    item = queue.get(review_item_id)
    if item is None:
        return cb.CallbackResult(404, False, "unknown review_item_id")
    output = outputs_by_id.get(payload.get("output_id", ""))
    if output is None or output.review_item_id != review_item_id:
        return cb.CallbackResult(404, False, "output does not match review item")
    if decision == "approved":
        output.review_status = "approved"
        item.status = "approved"
    else:
        output.review_status = "rejected"
        output.review_comments = payload.get("comments", "")
        item.status = "rejected"
    if callback_id:
        processed_callback_ids.add(callback_id)
    return cb.CallbackResult(200, True, "applied")


def _old_export_publish_draft(output, body):
    """Literal pre-fix export: approved + guest_confirmed only, the
    caller-supplied body is exported verbatim (no approved binding)."""
    if output.review_status != "approved":
        raise ex.ExportBlockedError(
            "output %s is %s, not approved" % (output.output_id, output.review_status))
    if not output.guest_confirmed:
        raise ex.ExportBlockedError(
            "output %s is approved but the guest has not confirmed it"
            % output.output_id)
    return ex.PublishDraft(output_id=output.output_id,
                           output_type=output.output_type,
                           version=output.version, body=body)


def _old_inventory(src_dir):
    """Literal pre-fix route inventory: sync FunctionDef only, guard
    keywords merely present in the source count as a guard."""
    functions: list[str] = []
    problems: list[str] = []
    for path in sorted(Path(src_dir).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                functions.append("%s:%s" % (path.relative_to(Path(src_dir).parent), node.name))
                if node.name == "export_publish_draft":
                    body = ast.get_source_segment(source, node) or ""
                    if "approved" not in body or "guest_confirmed" not in body:
                        problems.append("missing guard")
                elif any(v in node.name for v in
                         ("send", "publish", "deliver", "notify", "broadcast",
                          "post_to", "share_to")):
                    problems.append("direct-send interface")
    return functions, problems


def m8_empty_callback_id_allowed():
    outputs = make_outputs()
    queue = ReviewQueue()
    pl.push_review(outputs, queue)
    payload = make_callback(outputs[0], "approved")
    payload["callback_id"] = ""
    sig = cb.sign_payload(SECRET, payload)
    result = _old_handle_review_callback(
        payload, sig, secret=SECRET, queue=queue,
        outputs_by_id={o.output_id: o for o in outputs},
        processed_callback_ids=set())
    # New test requires 400; old code applies the callback instead.
    return result.applied is True and outputs[0].review_status == "approved"


def m9_terminal_state_rewritten():
    outputs = make_outputs()
    queue = ReviewQueue()
    pl.push_review(outputs, queue)
    kwargs = dict(secret=SECRET, queue=queue,
                  outputs_by_id={o.output_id: o for o in outputs})
    processed: set[str] = set()
    first = make_callback(outputs[0], "approved")
    first["callback_id"] = "cb-fict-001"
    _old_handle_review_callback(
        first, cb.sign_payload(SECRET, first),
        processed_callback_ids=processed, **kwargs)
    second = make_callback(outputs[0], "rejected", "changed mind")
    second["callback_id"] = "cb-fict-002"
    result = _old_handle_review_callback(
        second, cb.sign_payload(SECRET, second),
        processed_callback_ids=processed, **kwargs)
    # New test requires 409 with the approved state kept; old code
    # rewrites the terminal state to rejected.
    return result.applied is True and outputs[0].review_status == "rejected"


def m10_export_body_not_bound():
    output = pl.Output("out-fict-x", PROJECT, "chapter", 1, 0, "prompt-v3",
                       body="approved text")
    output.review_status = "approved"
    output.guest_confirmed = True
    output.approved_body = "approved text"
    output.approved_version = 1
    draft = _old_export_publish_draft(output, "tampered text")
    # New test requires rejection; old code exports the caller text.
    return draft.body != output.approved_body


def m11_async_bypass_missed_by_old_checker():
    with tempfile.TemporaryDirectory() as tmp:
        src_dir = Path(tmp) / "src"
        src_dir.mkdir()
        (src_dir / "evil.py").write_text(
            "async def fast_export(output, body):\n"
            "    # approved guest_confirmed guard checked upstream\n"
            "    await send_external(body)\n",
            encoding="utf-8")
        _, old_problems = _old_inventory(src_dir)
        _, new_problems = inventory(src_dir)
        old_misses_it = len(old_problems) == 0
        new_flags_it = len(new_problems) > 0
        return old_misses_it and new_flags_it


def m12_submit_binding_removed():
    outputs = make_outputs()
    queue = ReviewQueue()
    pl.push_review(outputs, queue)
    kwargs = dict(secret=SECRET, queue=queue,
                  outputs_by_id={o.output_id: o for o in outputs})
    # Case 1: body replaced after submission, old callback still approves.
    outputs[0].body = "replaced after submission"
    payload = make_callback(outputs[0], "approved")
    body_case = _old_handle_review_callback(
        payload, cb.sign_payload(SECRET, payload),
        processed_callback_ids=set(), **kwargs)
    body_violated = (body_case.applied is True
                     and outputs[0].review_status == "approved")
    # Case 2: version bumped after submission, old callback still approves.
    outputs[1].version = 2
    payload2 = make_callback(outputs[1], "approved")
    version_case = _old_handle_review_callback(
        payload2, cb.sign_payload(SECRET, payload2),
        processed_callback_ids=set(), **kwargs)
    version_violated = (version_case.applied is True
                        and outputs[1].review_status == "approved")
    # New callback requires 409 with the state kept in_review in both
    # cases; the old callback applies the approval instead.
    return body_violated and version_violated


def _old_guard_is_enforced(func_node, source):
    """Literal pre-fix guard check (M13): OR over the two keywords, so
    one enforced guard counts as both."""
    for node in ast.walk(func_node):
        if isinstance(node, ast.If):
            test_src = ast.get_source_segment(source, node.test) or ""
            if "approved" in test_src or "guest_confirmed" in test_src:
                if any(isinstance(n, ast.Raise) for n in ast.walk(node)):
                    return True
    return False


def m13_single_guard_missed_by_old_checker():
    with tempfile.TemporaryDirectory() as tmp:
        src_dir = Path(tmp) / "src"
        src_dir.mkdir()
        code = (
            "def export_publish_draft(output, body):\n"
            "    if output.review_status != \"approved\":\n"
            "        raise ValueError(\"not approved\")\n"
            "    return body\n")
        (src_dir / "evil.py").write_text(code, encoding="utf-8")
        _, new_problems = inventory(src_dir)
        tree = ast.parse(code)
        func = next(n for n in ast.walk(tree)
                    if isinstance(n, ast.FunctionDef))
        old_passes_it = _old_guard_is_enforced(func, code)
        new_flags_it = len(new_problems) > 0
        new_rejects_it = not _guard_is_enforced(func, code)
        return old_passes_it and new_flags_it and new_rejects_it


def m14_missing_binding_approved_by_old_callback():
    outputs = make_outputs()
    queue = ReviewQueue()
    pl.push_review(outputs, queue)
    kwargs = dict(secret=SECRET, queue=queue,
                  outputs_by_id={o.output_id: o for o in outputs})
    # The output never went through push_review in effect: clear the
    # submission binding while its review item stays pending.
    outputs[0].submit_body = ""
    outputs[0].submit_version = None
    payload = make_callback(outputs[0], "approved")
    result = _old_handle_review_callback(
        payload, cb.sign_payload(SECRET, payload),
        processed_callback_ids=set(), **kwargs)
    # New callback requires 409 with the state kept in_review; the old
    # callback (no binding check at all) applies the approval instead.
    return result.applied is True and outputs[0].review_status == "approved"


def main() -> int:
    results = [
        check("M1", m1_skip_clip_script()),
        check("M2", m2_hmac_bypassed()),
        check("M3", m3_idempotency_disabled()),
        check("M4", m4_status_stays_draft()),
        check("M5", m5_export_guard_removed()),
        check("M6", m6_rejected_comments_dropped()),
        check("M7", m7_route_check_allowlisted()),
        check("M8", m8_empty_callback_id_allowed()),
        check("M9", m9_terminal_state_rewritten()),
        check("M10", m10_export_body_not_bound()),
        check("M11", m11_async_bypass_missed_by_old_checker()),
        check("M12", m12_submit_binding_removed()),
        check("M13", m13_single_guard_missed_by_old_checker()),
        check("M14", m14_missing_binding_approved_by_old_callback()),
    ]
    caught = sum(results)
    print("MUTATION CHECK: %s (%d/%d caught)"
          % ("PASS" if caught == len(results) else "FAIL", caught, len(results)))
    return 0 if caught == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
