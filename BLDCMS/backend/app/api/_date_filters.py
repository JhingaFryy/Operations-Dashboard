"""Query-string date filters -> the naive-UTC bounds the services compare against.

See app.core.ist_time.parse_filter_bound: a plain date means that IST calendar day (inclusive), a
timestamp keeps its existing meaning. Unparseable text is a 422, as FastAPI's own datetime parsing was.
"""

from datetime import datetime

from fastapi import HTTPException, status

from app.core.ist_time import parse_filter_bound


def filter_bounds(date_from: str | None, date_to: str | None) -> tuple[datetime | None, datetime | None]:
    try:
        return parse_filter_bound(date_from, end=False), parse_filter_bound(date_to, end=True)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="date_from / date_to must be a date (YYYY-MM-DD) or an ISO-8601 timestamp.",
        ) from None
