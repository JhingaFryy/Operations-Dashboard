"""One reading of a stored timestamp, for every backend consumer.

CANONICAL STORAGE IS UTC. BL-DCMS's own tables are `timestamp without time zone`, and every write
path is meant to land UTC wall clock in them:

  * `server_default=func.now()` - PostgreSQL's now() rendered in the CONNECTION's timezone, which
    app/database/database.py pins to UTC;
  * an aware `datetime.now(timezone.utc)` handed to psycopg2 - PostgreSQL casts timestamptz to
    timestamp using that same connection timezone.

So a naive value read back out is UTC, and that is what this module assumes. Display converts to
Asia/Kolkata at the edge (here and in the Dashboard's formatDate.ts); nothing stores local time.

Operations Dashboard's tables are `timestamp with time zone`, so anything already aware is an
absolute instant and is left exactly as it is.

KNOWN DEFECT IN HISTORICAL DATA - the database carried `ALTER DATABASE ... SET TimeZone` to
Asia/Kolkata at some point, so rows written between roughly 22 Aug 2026 and the deployment of this
fix hold IST wall clock in these naive columns. They read (and display) 5h30m late until a reviewed
migration shifts them back to UTC. That window is data to reconcile, not something to guess per row
here - a row cannot be told apart from a legitimately-UTC row by inspection.
"""

from datetime import date, datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def log_timestamp(epoch: Optional[float] = None) -> str:
    """Every NEW log line: aware IST ISO-8601 with the explicit offset, "2026-12-08T10:17:13.123+05:30"."""
    import time as _time
    return datetime.fromtimestamp(_time.time() if epoch is None else epoch, tz=IST).isoformat(timespec="milliseconds")


def as_aware(dt: Optional[datetime]) -> Optional[datetime]:
    """A stored timestamp as a real instant: naive values are UTC (canonical), aware values stand."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def to_ist(dt: Optional[datetime]) -> Optional[datetime]:
    """The same instant, expressed in Asia/Kolkata."""
    aware = as_aware(dt)
    return None if aware is None else aware.astimezone(IST)


def to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """The same instant, expressed in UTC - for comparisons against datetime.now(timezone.utc)."""
    aware = as_aware(dt)
    return None if aware is None else aware.astimezone(timezone.utc)


# 24-HOUR CLOCK, ALWAYS: %H is 00-23 by definition (midnight is "00:00", never "24:00" or "12 AM"),
# and every pattern here is fixed text - no locale-dependent time format is ever used.
TIME_FORMAT = "%H:%M"
TIME_FORMAT_SECONDS = "%H:%M:%S"


def format_ist(dt: Optional[datetime], with_seconds: bool = False, placeholder: str = "—") -> str:
    """"23 Oct 2026, 14:05 IST" (or "23 Oct 2026, 14:05:09 IST") - the same shape the Dashboard renders."""
    ist_dt = to_ist(dt)
    if ist_dt is None:
        return placeholder
    return ist_dt.strftime(f"%d %b %Y, {TIME_FORMAT_SECONDS if with_seconds else TIME_FORMAT} IST")


def format_ist_date_and_time(dt: Optional[datetime], placeholder: str = "—") -> tuple[str, str]:
    """("23-Oct-2026", "14:05 IST") - the two-column form the checksheet PDFs print."""
    ist_dt = to_ist(dt)
    if ist_dt is None:
        return placeholder, placeholder
    return ist_dt.strftime("%d-%b-%Y"), f"{ist_dt.strftime(TIME_FORMAT)} IST"


# ---------------------------------------------------------------- IST calendar days ------------
# Operational reporting is read by people standing in the shed, so "today", daily counts and the
# 30-day trend mean an ASIA/KOLKATA calendar day - never a UTC one. Storage stays UTC; the day
# boundary is derived here, at query time.
#
# The boundary that matters: 2026-09-22 19:00 UTC is 2026-09-23 00:30 IST, so that event belongs to
# 23 Sep for daily counts. Equivalently, an IST day runs from 18:30 UTC (previous day) to 18:30 UTC.

IST_OFFSET = timedelta(hours=5, minutes=30)


def ist_date_of(dt: Optional[datetime]) -> Optional[date]:
    """The Asia/Kolkata calendar date a stored timestamp falls on."""
    ist_dt = to_ist(dt)
    return None if ist_dt is None else ist_dt.date()


def ist_today(now: Optional[datetime] = None) -> date:
    """Today's date in Asia/Kolkata, independent of the server's own timezone."""
    return (now or datetime.now(timezone.utc)).astimezone(IST).date()


def ist_day_bounds(day: date) -> tuple[datetime, datetime]:
    """[start, end) for one IST calendar day, as NAIVE UTC - the frame the columns are stored in.

    Naive rather than aware on purpose: these are compared against `timestamp without time zone`
    columns, and a naive bound means the same thing on PostgreSQL and on the SQLite used by the
    tests, with no dependence on either engine's session timezone.
    """
    start_ist = datetime(day.year, day.month, day.day, tzinfo=IST)
    start_utc = start_ist.astimezone(timezone.utc).replace(tzinfo=None)
    return start_utc, start_utc + timedelta(days=1)


# ---------------------------------------------------------------- date filters -----------------
# A list filter's `date_from` / `date_to` arrive as query text. A DATE ("2026-10-23", what the
# Dashboard's date pickers send) is a person asking for an IST calendar day, so it becomes that day's
# IST bounds - "to 23 Oct" includes all of 23 Oct IST. Anything carrying a time keeps the meaning it
# always had: an offset is authoritative, an offset-less timestamp is UTC (canonical storage), so no
# existing caller's request changes meaning. Results are NAIVE UTC, the frame the columns are in.

def parse_filter_bound(raw: Optional[str], *, end: bool) -> Optional[datetime]:
    """Raises ValueError for text that is neither a date nor an ISO-8601 timestamp."""
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        start, next_start = ist_day_bounds(date.fromisoformat(text))
        return next_start - timedelta(microseconds=1) if end else start
    value = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T", 1))
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value
