"""Publish-draft export guard for S5-IP-026 (ClawHunt #2338 sample).

The module provides no interface that sends an AI output externally
without review. The only export path is export_publish_draft(), and it
refuses everything except an output that is both approved and
guest-confirmed.

Export is bound to the approved version and its content (M2 fix,
2026-11-28 rework): the approval callback snapshots approved_body and
approved_version, and export refuses whenever the caller-supplied body,
the output's current body, or the output's version differs from that
snapshot. A caller cannot substitute different text after approval, and
an edit or version bump after approval voids the export until the
output is reviewed and approved again.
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
    never leave the review queue through this module. The exported draft
    always carries the approved snapshot's body and version, never
    caller-supplied text.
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
    if output.approved_version is None:
        raise ExportBlockedError(
            "output %s is approved but has no approved snapshot"
            % output.output_id
        )
    if output.version != output.approved_version:
        raise ExportBlockedError(
            "output %s version changed after approval (%s != approved %s)"
            % (output.output_id, output.version, output.approved_version)
        )
    if output.body != output.approved_body:
        raise ExportBlockedError(
            "output %s content changed after approval" % output.output_id
        )
    if body != output.approved_body:
        raise ExportBlockedError(
            "caller body differs from approved content for output %s"
            % output.output_id
        )
    return PublishDraft(
        output_id=output.output_id,
        output_type=output.output_type,
        version=output.approved_version,
        body=output.approved_body,
    )
