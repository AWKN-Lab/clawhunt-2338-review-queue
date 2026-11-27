"""Pipeline push_review step for S5-IP-026 (ClawHunt #2338 sample).

push_review creates exactly one L1 review item per output type and moves
each output from draft to in_review, saving the review_item_id.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from src.review_queue import ReviewQueue

# The four output types of the personal-IP content assistant pipeline.
# Keys are stable identifiers; labels are the platform's Chinese names.
OUTPUT_TYPES: dict[str, str] = {
    "chapter": "章节",
    "program_intro": "节目介绍",
    "golden_quotes": "金句候选集",
    "clip_script": "切片脚本",
}


@dataclass
class Output:
    """One AI-produced output awaiting review."""

    output_id: str
    project_id: str
    output_type: str
    version: int
    sensitive_flag_count: int
    prompt_version: str
    review_status: str = "draft"  # draft | in_review | approved | rejected
    review_item_id: str | None = None
    guest_confirmed: bool = False
    review_comments: str = ""
    body: str = ""  # content as submitted for review
    # Snapshot bound at submission for review (M12 fix, 2026-11-28
    # rework round 2): the exact content and version that were submitted.
    # The approval callback only approves this bound version; content or
    # a version changed after submission is rejected (409) until the
    # output is submitted again. The approval snapshot (approved_body /
    # approved_version) is taken from this bound version, never from
    # whatever the current body happens to be at callback time.
    submit_body: str = ""
    submit_version: int | None = None
    # Snapshot taken by the approval callback: the exact content and
    # version that were approved. Export is bound to this snapshot (M2);
    # any later edit or version bump voids it until re-approved.
    approved_body: str = ""
    approved_version: int | None = None


def push_review(outputs: list[Output], queue: ReviewQueue) -> list[str]:
    """Create one L1 review item per output; return the new item ids.

    Each output moves draft -> in_review and records its review_item_id.
    Re-pushing an output that is already in_review (regeneration after a
    rejection goes through regenerate(), not here) does not create a
    duplicate item: the existing item id is returned.
    """
    item_ids: list[str] = []
    for output in outputs:
        if output.output_type not in OUTPUT_TYPES:
            raise ValueError("unknown output_type: %s" % output.output_type)
        if output.review_status == "in_review" and output.review_item_id:
            item_ids.append(output.review_item_id)
            continue
        item = queue.create_item(
            project_id=output.project_id,
            output_type=output.output_type,
            version=output.version,
            sensitive_flag_count=output.sensitive_flag_count,
            prompt_version=output.prompt_version,
        )
        output.review_status = "in_review"
        output.review_item_id = item.item_id
        # Bind the submitted content and version (M12): the review item
        # refers to exactly this body at exactly this version. A later
        # edit or version bump does not move the binding; the callback
        # rejects it until the output is submitted again.
        output.submit_body = output.body
        output.submit_version = output.version
        item_ids.append(item.item_id)
    return item_ids


def regenerate(output: Output, queue: ReviewQueue) -> str:
    """Re-generate a rejected output: new review round, back to in_review.

    Only rejected outputs may regenerate; anything else is a caller error.
    """
    if output.review_status != "rejected":
        raise ValueError(
            "only a rejected output can regenerate, got %s" % output.review_status
        )
    output.review_status = "draft"
    output.review_item_id = None
    output.review_comments = ""
    output.approved_body = ""
    output.approved_version = None
    # The old submission binding is void; push_review binds the new
    # (regenerated) content and version when the new round is submitted.
    output.submit_body = ""
    output.submit_version = None
    return push_review([output], queue)[0]
