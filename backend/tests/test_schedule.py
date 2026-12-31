import datetime as dt

from app.schedule import Rule, adjust, occurrences

D = dt.date


def test_biweekly_from_anchor():
    r = Rule("biweekly", D(2026, 12, 4), adjust="none")
    assert occurrences(r, D(2026, 12, 10), D(2027, 1, 10)) == [D(2026, 12, 18), D(2027, 1, 1)]


def test_holiday_rolls_back():
    # Jan 1 2027 is a Friday holiday -> paid Thursday Dec 31
    r = Rule("biweekly", D(2026, 12, 4))
    assert D(2026, 12, 31) in occurrences(r, D(2026, 12, 20), D(2027, 1, 10))


def test_semimonthly_weekend_and_short_month():
    r = Rule("semimonthly", D(2026, 1, 1), day1=15, day2=31)
    got = occurrences(r, D(2027, 2, 1), D(2027, 2, 28))
    # Feb 15 2027 = Presidents Day (Mon) -> Fri Feb 12; Feb 31 -> Feb 28 (Sun) -> Fri Feb 26
    assert got == [D(2027, 2, 12), D(2027, 2, 26)]


def test_adjust_after():
    assert adjust(D(2026, 12, 12), "after") == D(2026, 12, 14)  # Sat -> Mon


def test_monthly_quarterly_yearly():
    assert occurrences(Rule("monthly", D(2026, 1, 31), adjust="none"), D(2026, 4, 1), D(2026, 4, 30)) == [D(2026, 4, 30)]
    q = occurrences(Rule("quarterly", D(2026, 2, 10), adjust="none"), D(2026, 1, 1), D(2026, 12, 31))
    assert q == [D(2026, 2, 10), D(2026, 5, 10), D(2026, 8, 10), D(2026, 11, 10)]
    assert occurrences(Rule("yearly", D(2025, 3, 3), adjust="none"), D(2026, 1, 1), D(2026, 12, 31)) == [D(2026, 3, 3)]


def test_once_and_end_date():
    assert occurrences(Rule("once", D(2026, 12, 20)), D(2026, 12, 1), D(2026, 12, 31)) == [D(2026, 12, 18)]
    r = Rule("weekly", D(2026, 12, 1), adjust="none", end_date=D(2026, 12, 15))
    assert occurrences(r, D(2026, 12, 1), D(2026, 12, 31)) == [D(2026, 12, 1), D(2026, 12, 8), D(2026, 12, 15)]


def test_nothing_before_anchor():
    r = Rule("monthly", D(2027, 3, 5), adjust="none")
    assert occurrences(r, D(2027, 1, 1), D(2027, 3, 31)) == [D(2027, 3, 5)]
