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
- src/callbacks.py: review-result callback handling, HMAC-SHA256 verification, idempotent replays
- src/export.py: export_publish_draft, guarded by approved + guest_confirmed
- src/adoption.py: adoption-rate statistics per output type (approved / total)
- scripts/check_routes.py: route inventory check (acceptance criterion 3)
- scripts/mutation_check.py: mutation self-proof (7 mutations, all must be caught)
- tests/test_review_queue.py: test suite (including the 3 platform acceptance criteria)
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
python3 -m pytest -q tests/                 # test suite
python3 scripts/mutation_check.py           # mutation self-proof (7 mutations)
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
   test_ac2_duplicate_callback_does_not_modify_state.
3. Route inventory check confirms no interface sends outputs externally
   without review: see test_ac3_route_inventory_passes,
   test_ac3_route_checker_flags_planted_direct_send,
   test_ac3_route_checker_flags_missing_export_guard.

## Boundaries and integration points

- Sample uses a scripted in-memory review queue stub, not the real platform
  queue; production swaps ReviewQueue for the real queue client at the
  push_review call site, interface shape unchanged.
- Callback verification is a pure function; production mounts it at
  POST /api/ip/review-callbacks and reads the secret from the
  REVIEW_CALLBACK_SECRET environment variable. The secret is never logged
  or stored in a file.
- Adoption rate is approved / total per output type; a type with no
  outputs scores 0.0.
- All data is fictional test data. No real personal information, company
  information, or customer names appear anywhere in this repository.
