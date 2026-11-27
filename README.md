# clawhunt-2338-review-queue

ClawHunt #2338 sample repository (task code S5-IP-026): 会员空间平台 · IP 产出物推送复核队列与审核结果回写。

Personal-IP content assistant outputs (chapter, program intro, golden-quote
set, clip script) join the platform review queue: the pipeline push_review
step creates one L1 review item per output, the output moves draft to
in_review, review-result callbacks write the result back, and only an
approved, guest-confirmed output can be exported as a publish draft. The
module provides no interface that sends an AI output externally without
review.

## Files

- src/review_queue.py: in-memory review queue stub (integration point for the real queue)
- src/pipeline.py: push_review (one L1 item per output type) and regenerate (rejected outputs only)
- src/callbacks.py: review-result callback handling, HMAC-SHA256 verification,
  mandatory callback_id idempotency key, terminal-state guard
  (approved/rejected cannot be rewritten by a different callback_id),
  approval snapshots approved_body / approved_version for export binding
- src/export.py: export_publish_draft, guarded by approved + guest_confirmed
  and bound to the approved snapshot (caller body, current body and version
  must all match the approved snapshot)
- src/adoption.py: adoption-rate statistics per output type (approved / total)
- scripts/check_routes.py: route inventory check (acceptance criterion 3),
  covers sync and async functions and requires the export guard to be an
  actually enforced conditional raise, not mere guard keywords
- scripts/mutation_check.py: mutation self-proof (14 mutations, all must be caught)
- tests/test_review_queue.py: test suite (58 tests, including the 3 platform
  acceptance criteria)
- review_config.yaml: review level, output types, callback path, export guard
- data/output_types.md: the four output types and what each review item carries

## Run and test

```bash
bash setup.sh
```

One-command self-test, four steps: 1/4 pytest; 2/4 mutation self-proof;
3/4 route inventory check; 4/4 MANIFEST check. All passing prints
`SELFTEST: PASS`. First run creates a venv inside the repo and installs
pytest.

Direct runs:

```bash
python3 -m pytest -q tests/                 # test suite (58 tests)
python3 scripts/mutation_check.py           # mutation self-proof (14 mutations)
python3 scripts/check_routes.py             # route inventory check
```

## Acceptance criteria mapping

1. One full pipeline creates 1 L1 review item per each of 4 output types:
   see test_ac1_full_pipeline_creates_four_l1_items,
   test_ac1_items_carry_project_type_version_flags_prompt,
   test_ac1_outputs_move_to_in_review_with_item_id (review queue stubbed).
2. Bad-signature callback returns 401, duplicate callback does not modify
   state twice: see test_ac2_bad_signature_returns_401,
   test_ac2_missing_signature_returns_401,
   test_ac2_tampered_payload_returns_401,
   test_ac2_duplicate_callback_does_not_modify_state. Rework 2026-11-28:
   callback_id is a mandatory idempotency key (empty/missing/whitespace
   returns 400), see test_ac2_empty_callback_id_rejected,
   test_ac2_missing_callback_id_rejected,
   test_ac2_whitespace_callback_id_rejected; approved/rejected are
   terminal states a different callback_id cannot rewrite (409), see
   test_ac2_new_callback_after_approved_terminal_rejected,
   test_ac2_new_callback_after_rejected_terminal_rejected, while a replay
   of the original callback still returns 200 duplicate-ignored, see
   test_ac2_duplicate_callback_after_terminal_still_duplicate. Approval
   snapshots the approved content and version, see
   test_ac2_approval_snapshots_body_and_version.
   Rework round 2 2026-11-28 (M12): submission binds content and
   version. push_review records submit_body / submit_version at
   submission time; the approval callback only approves that bound
   version, see test_m12_approve_without_change_applies_submitted_version.
   Content replaced or a version bumped after submission gets 409 and
   changes nothing, see
   test_m12_approve_after_body_changed_rejected,
   test_m12_approve_after_version_changed_rejected; the rejected
   callback does not consume the callback_id, so the same callback can
   still apply once the submitted content is restored, see
   test_m12_rejected_callback_does_not_consume_callback_id. The
   approval snapshot is therefore always the submitted version, never
   whatever the body happens to be at callback time.
   Rework round 3 2026-11-28 (M18): a missing submission binding is
   rejected outright. An output that never went through push_review
   (submit_version is None) gets 409 on approval and on rejection
   alike, changes nothing, and does not consume the callback_id, so
   the same callback can still apply once the output is submitted for
   review, see test_m18_approve_without_binding_rejected,
   test_m18_reject_without_binding_rejected. The approval snapshot is
   taken directly from the binding (submit_body / submit_version),
   see test_m18_approve_snapshot_uses_submitted_binding.
3. Route inventory check confirms no interface sends outputs externally
   without review: see test_ac3_route_inventory_passes,
   test_ac3_route_checker_flags_planted_direct_send,
   test_ac3_route_checker_flags_missing_export_guard,
   test_ac3_route_checker_flags_guard_keywords_without_enforcement.
   Rework 2026-11-28: the checker covers async functions and requires the
   guard to be enforced by a conditional raise; a guard-keyword async
   function that actually sends is caught, see
   test_ac3_route_checker_flags_async_bypass_with_guard_keywords,
   test_ac3_route_checker_flags_async_direct_send_name, and a legal async
   export with a real guard passes, see
   test_ac3_route_checker_passes_legal_async_export.
   Rework round 2 2026-11-28 (M13): the two export guards are verified
   separately. The approved guard and the guest_confirmed guard each
   need their own enforced conditional raise; enforcing only one is
   flagged and the missing guard is named, see
   test_m13_checker_flags_export_with_only_approved_guard,
   test_m13_checker_flags_export_with_only_guest_confirmed_guard;
   both guards enforced passes, see
   test_m13_checker_passes_export_with_both_guards, and neither guard
   is flagged, see test_m13_checker_flags_export_with_no_guard.

Export binding (rework 2026-11-28): export_publish_draft only exports the
approved snapshot's body and version; a caller body, a post-approval edit,
or a version bump that differs from the snapshot is refused, see
test_export_rejects_caller_body_different_from_approved,
test_export_rejects_content_changed_after_approval,
test_export_rejects_version_changed_after_approval,
test_export_rejects_approved_without_snapshot.

## Boundaries and integration points

- Sample uses a scripted in-memory review queue stub, not the real platform
  queue; production swaps ReviewQueue for the real queue client at the
  push_review call site, interface shape unchanged.
- Callback verification is a pure function simulation; there is no real
  HTTP route in this sample. Production mounts it at
  POST /api/ip/review-callbacks and reads the secret from the
  REVIEW_CALLBACK_SECRET environment variable. The secret is never logged
  or stored in a file.
- Callback_id is a mandatory idempotency key; approved/rejected are
  terminal states. Export is bound to the approved snapshot: only the
  approved body at the approved version can be exported.
- Submission binds content and version (rework round 2, M12; round 3,
  M18): only the version submitted for review can be approved; content
  or a version changed after submission is rejected with 409. A
  missing binding (submit_version is None: the output never went
  through push_review) is rejected with 409 on approval and on
  rejection alike, without consuming the callback_id. The approval
  snapshot is taken directly from the binding (submit_body /
  submit_version). A tampered output is fixed by restoring the
  submitted content or by submitting it again (regenerate after
  rejection starts a new round and rebinds).
- Adoption rate is approved / total per output type; a type with no
  outputs scores 0.0.
- All data is fictional test data. No real personal information, company
  information, or customer names appear anywhere in this repository.
