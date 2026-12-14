"""One reading of a stored timestamp (app.core.ist_time), and the storage contract behind it.

BL-DCMS's tables are `timestamp without time zone` and hold UTC wall clock; display converts to
Asia/Kolkata at the edge. The live defect was that the rdcms database carries a database-level
`TimeZone = Asia/Kolkata`, so PostgreSQL began rendering now() - and casting aware datetimes - into
IST before storing them. A 19:27 IST submission was stored as 19:27 and then read back as 19:27
UTC, which the Dashboard printed as "23 Sep 2026, 00:57 IST" (12:57 AM in the old 12-hour form).

The fix is at the source: app/database/database.py pins the connection's timezone to UTC, so the
storage contract holds whatever the database or role default says. These tests pin both halves -
the reading here, and that pin.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.ist_time import IST, as_aware, format_ist, format_ist_date_and_time, to_ist, to_utc

NAIVE_UTC = datetime(2026, 9, 22, 13, 57, 56)      # the canonical storage of a 19:27 IST submission
AWARE_UTC = datetime(2026, 9, 22, 10, 35, 57, tzinfo=timezone.utc)


def test_a_naive_stored_timestamp_is_read_as_utc():
    assert as_aware(NAIVE_UTC) == NAIVE_UTC.replace(tzinfo=timezone.utc)
    assert to_utc(NAIVE_UTC) == NAIVE_UTC.replace(tzinfo=timezone.utc)
    assert to_ist(NAIVE_UTC) == datetime(2026, 9, 22, 19, 27, 56, tzinfo=IST)


def test_an_aware_timestamp_is_left_alone():
    assert as_aware(AWARE_UTC) is AWARE_UTC
    assert to_utc(AWARE_UTC) == AWARE_UTC
    assert to_ist(AWARE_UTC) == AWARE_UTC.astimezone(IST)


@pytest.mark.parametrize("value,expected", [
    (AWARE_UTC, "22 Sep 2026, 16:05 IST"),
    (NAIVE_UTC, "22 Sep 2026, 19:27 IST"),
    (datetime(2026, 9, 22, 18, 35), "23 Sep 2026, 00:05 IST"),      # just after midnight: 00, never 12 AM / 24
    (datetime(2026, 9, 23, 6, 35), "23 Sep 2026, 12:05 IST"),
    (datetime(2026, 9, 23, 7, 35), "23 Sep 2026, 13:05 IST"),
    (datetime(2026, 10, 22, 18, 30), "23 Oct 2026, 00:00 IST"),     # exactly midnight IST
    (datetime(2026, 10, 23, 6, 30), "23 Oct 2026, 12:00 IST"),      # noon
    (datetime(2026, 10, 23, 8, 35), "23 Oct 2026, 14:05 IST"),      # afternoon
    (datetime(2026, 10, 22, 20, 45), "23 Oct 2026, 02:15 IST"),     # UTC evening -> next IST date
    (datetime(2026, 10, 23, 18, 29), "23 Oct 2026, 23:59 IST"),     # last minute of the IST day
    (None, "—"),
])
def test_format_ist_matches_the_dashboard(value, expected):
    assert format_ist(value) == expected


def test_format_ist_with_seconds_and_pdf_pair():
    assert format_ist(AWARE_UTC, with_seconds=True) == "22 Sep 2026, 16:05:57 IST"
    assert format_ist_date_and_time(NAIVE_UTC) == ("22-Sep-2026", "19:27 IST")
    assert format_ist_date_and_time(None) == ("—", "—")


def test_the_pdf_service_uses_the_shared_reading():
    from app.services.pdf_service import PdfService

    assert PdfService._format_ist_date_time(None, NAIVE_UTC) == ("22-Sep-2026", "19:27 IST")


def test_display_never_depends_on_the_machines_own_timezone(monkeypatch):
    """format_ist() converts explicitly; it must not read the process's local zone."""
    import time

    for zone in ("UTC", "America/New_York", "Asia/Kolkata"):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        assert format_ist(AWARE_UTC) == "22 Sep 2026, 16:05 IST", zone
        assert format_ist(NAIVE_UTC) == "22 Sep 2026, 19:27 IST", zone
    monkeypatch.undo()
    time.tzset()


def test_a_session_expiry_round_trips_through_naive_utc_storage():
    """expires_at is written aware-UTC and read back naive; the comparison must survive that."""
    from app.services import session_service

    now = datetime.now(timezone.utc)
    stored_naive = (now + timedelta(hours=1)).astimezone(timezone.utc).replace(tzinfo=None)

    assert to_utc(stored_naive) > now
    assert to_utc(stored_naive) - now < timedelta(hours=2)
    assert hasattr(session_service, "to_utc")


def test_an_already_expired_session_is_still_expired():
    now = datetime.now(timezone.utc)
    stored_naive = (now - timedelta(minutes=5)).replace(tzinfo=None)
    assert to_utc(stored_naive) < now


def test_the_postgres_connection_is_pinned_to_utc():
    """The storage contract's real enforcement point - see app/database/database.py."""
    import app.database.database as database

    assert database._CONNECT_ARGS in ({}, {"options": "-c timezone=utc"})
    source = (
        __import__("pathlib").Path(database.__file__).read_text()
    )
    assert '{"options": "-c timezone=utc"} if DATABASE_URL.startswith("postgres")' in source


# ---------------------------------------------------------------- 24-hour, date filters, PDFs ---

def test_no_am_pm_anywhere_in_a_full_day():
    """Every minute of an IST day renders on a 00-23 clock: no AM/PM, no 24:00."""
    start = datetime(2026, 10, 22, 18, 30, tzinfo=timezone.utc)      # 23 Oct 00:00 IST
    for minute in range(0, 24 * 60, 7):
        text = format_ist(start + timedelta(minutes=minute))
        hour = int(text.split(", ")[1][:2])
        assert "AM" not in text and "PM" not in text and 0 <= hour <= 23, text
        assert text.startswith("23 Oct 2026, "), text


def test_a_date_filter_means_the_ist_calendar_day():
    from app.core.ist_time import parse_filter_bound

    # "from 23 Oct" starts at 23 Oct 00:00 IST = 22 Oct 18:30 UTC; "to 23 Oct" includes all of it.
    assert parse_filter_bound("2026-10-23", end=False) == datetime(2026, 10, 22, 18, 30)
    assert parse_filter_bound("2026-10-23", end=True) == datetime(2026, 10, 23, 18, 29, 59, 999999)
    assert parse_filter_bound(None, end=False) is None and parse_filter_bound("  ", end=True) is None


def test_a_timestamp_filter_keeps_its_existing_meaning():
    from app.core.ist_time import parse_filter_bound

    # Offset-less = UTC (what Android 1.8 and earlier send); an offset is authoritative.
    assert parse_filter_bound("2026-10-23T00:00:00", end=False) == datetime(2026, 10, 23, 0, 0)
    assert parse_filter_bound("2026-10-23T05:30:00+05:30", end=True) == datetime(2026, 10, 23, 0, 0)
    assert parse_filter_bound("2026-10-22T20:45:00Z", end=False) == datetime(2026, 10, 22, 20, 45)
    with pytest.raises(ValueError):
        parse_filter_bound("23/10/2026", end=False)


def test_pdf_cells_print_the_ist_date_of_a_timestamp():
    from app.services.pdf_service import PdfService

    service = PdfService.__new__(PdfService)
    # Stored 22 Oct 20:45 UTC is 23 Oct 02:15 IST: the printed date is the IST one.
    assert service._format_value(datetime(2026, 10, 22, 20, 45)) == "2026-10-23"
    assert service._format_value(None) == "—"
