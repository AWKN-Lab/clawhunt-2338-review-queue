"""Publish-draft export guard for S5-IP-026 (ClawHunt #2338 sample).

The module provides no interface that sends an AI output externally
without review. The only export path is export_publish_draft(), and it
refuses everything except an output that is both approved and
guest-confirmed.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.pipeline import Output


class ExportBlockedError(ValueError):
    """Raised when an output must not become a publish draft."""


@dataclass
class PublishDraft:
    output_id: str
    output_type: str
    version: int
    body: str


def export_publish_draft(output: Output, body: str) -> PublishDraft:
    """Export an approved, guest-confirmed output as a publish draft.

    Every other state is refused: draft, in_review and rejected outputs
    never leave the review queue through this module.
    """
    if output.review_status != "approved":
        raise ExportBlockedError(
            "output %s is %s, not approved" % (output.output_id, output.review_status)
        )
    if not output.guest_confirmed:
        raise ExportBlockedError(
            "output %s is approved but the guest has not confirmed it"
            % output.output_id
        )
    return PublishDraft(
        output_id=output.output_id,
        output_type=output.output_type,
        version=output.version,
        body=body,
    )
