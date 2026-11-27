"""Adoption-rate statistics for S5-IP-026 (ClawHunt #2338 sample).

Adoption rate per output type = approved count / total count of outputs
of that type. A type with no outputs scores 0.0 (no division by zero).
"""
from __future__ import annotations

from src.pipeline import OUTPUT_TYPES, Output


def adoption_rate(outputs: list[Output], output_type: str) -> float:
    if output_type not in OUTPUT_TYPES:
        raise ValueError("unknown output_type: %s" % output_type)
    typed = [o for o in outputs if o.output_type == output_type]
    if not typed:
        return 0.0
    approved = sum(1 for o in typed if o.review_status == "approved")
    return approved / len(typed)


def adoption_rates(outputs: list[Output]) -> dict[str, float]:
    return {t: adoption_rate(outputs, t) for t in OUTPUT_TYPES}
