"""History date filters are IST calendar days, not UTC days.

"Arrived 23 Oct" must include an arrival at 23 Oct 00:30 IST (22 Oct 19:00 UTC) and exclude one at
22 Oct 23:30 IST (22 Oct 18:00 UTC); under the previous UTC-day bounds both were filed under 22 Oct.
"""

from datetime import date, datetime, timezone

from app.services.visit_history_service import _day_end, _day_start


def test_the_day_starts_at_ist_midnight():
    assert _day_start(date(2026, 10, 23)) == datetime(2026, 10, 22, 18, 30, tzinfo=timezone.utc)


def test_the_day_ends_just_before_the_next_ist_midnight():
    end = _day_end(date(2026, 10, 23))
    assert end < datetime(2026, 10, 23, 18, 30, tzinfo=timezone.utc)
    assert end > datetime(2026, 10, 23, 18, 29, 59, tzinfo=timezone.utc)


def test_arrivals_either_side_of_ist_midnight_fall_on_their_ist_dates():
    just_after = datetime(2026, 10, 22, 19, 0, tzinfo=timezone.utc)    # 23 Oct 00:30 IST
    just_before = datetime(2026, 10, 22, 18, 0, tzinfo=timezone.utc)   # 22 Oct 23:30 IST
    assert _day_start(date(2026, 10, 23)) <= just_after <= _day_end(date(2026, 10, 23))
    assert not (_day_start(date(2026, 10, 23)) <= just_before)
    assert _day_start(date(2026, 10, 22)) <= just_before <= _day_end(date(2026, 10, 22))
