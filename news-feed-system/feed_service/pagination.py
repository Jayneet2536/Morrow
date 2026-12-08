from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Query

Cursor = Annotated[str | None, Query(max_length=100)]


def parse_cursor(cursor: str | None) -> tuple[datetime | None, UUID | None]:
    if cursor is None:
        return None, None
    try:
        timestamp, row_id = cursor.split("|", maxsplit=1)
        when = datetime.fromisoformat(timestamp)
        if when.utcoffset() is None:
            raise ValueError("Timestamp must include a timezone")
        return when.astimezone(timezone.utc), UUID(row_id)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, "Invalid pagination cursor") from exc


def next_cursor(rows: list[dict], limit: int, timestamp_field: str) -> str | None:
    if len(rows) <= limit:
        return None
    last = rows[limit - 1]
    return f"{last[timestamp_field].isoformat()}|{last['id']}"
