"""DEV-02 work breakdown rules: Epic -> User Story -> Task -> Sub-task."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Unprocessable
from app.models import WorkItemType

# Allowed parent types per child type; missing key = customer item (no parent, use 'implements' links).
ALLOWED_PARENTS: dict[WorkItemType, frozenset[WorkItemType]] = {
    WorkItemType.epic: frozenset(),
    WorkItemType.story: frozenset({WorkItemType.epic}),
    WorkItemType.task: frozenset({WorkItemType.story, WorkItemType.epic}),
    WorkItemType.subtask: frozenset({WorkItemType.task}),
}


def check_parent(child: WorkItemType, parent: WorkItemType) -> None:
    allowed = ALLOWED_PARENTS.get(child)
    if allowed is None:
        raise Unprocessable("Customer items are connected to epics with an 'implements' link, not a parent")
    if parent not in allowed:
        names = ", ".join(sorted(a.value for a in allowed)) or "none (top level)"
        raise Unprocessable(f"A {child.value} can only have a parent of type: {names}")


async def check_no_cycle(db: AsyncSession, child_id: UUID, parent_id: UUID) -> None:
    cycle = (await db.execute(text("""
        WITH RECURSIVE up AS (SELECT id, parent_id, 0 AS d FROM tickets WHERE id = :p
                              UNION ALL SELECT t.id, t.parent_id, up.d + 1 FROM tickets t JOIN up ON t.id = up.parent_id
                              WHERE up.d < 10)
        SELECT 1 FROM up WHERE id = :c LIMIT 1"""), {"p": parent_id, "c": child_id})).first()
    if cycle:
        raise Unprocessable("This parent would create a cycle in the hierarchy")
