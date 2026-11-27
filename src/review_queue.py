"""Review queue stub for S5-IP-026 (ClawHunt #2338 sample).

The real platform review queue is replaced by an in-memory stub; the
pipeline only depends on the stub's create/get surface, and the README
records the integration point. All data is fictional test data.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field


@dataclass
class ReviewItem:
    """One L1 review queue entry for a single AI output."""

    item_id: str
    project_id: str
    output_type: str
    version: int
    sensitive_flag_count: int
    prompt_version: str
    level: str = "L1"
    status: str = "pending"  # pending | approved | rejected


class ReviewQueue:
    """In-memory stand-in for the platform review queue (stub)."""

    def __init__(self) -> None:
        self._items: dict[str, ReviewItem] = {}
        self._counter = itertools.count(1)

    def create_item(self, *, project_id: str, output_type: str, version: int,
                    sensitive_flag_count: int, prompt_version: str) -> ReviewItem:
        item = ReviewItem(
            item_id="review-%04d" % next(self._counter),
            project_id=project_id,
            output_type=output_type,
            version=version,
            sensitive_flag_count=sensitive_flag_count,
            prompt_version=prompt_version,
        )
        self._items[item.item_id] = item
        return item

    def get(self, item_id: str) -> ReviewItem | None:
        return self._items.get(item_id)

    def list_by_project(self, project_id: str) -> list[ReviewItem]:
        return [i for i in self._items.values() if i.project_id == project_id]

    def count(self) -> int:
        return len(self._items)
