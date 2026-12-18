from datetime import date

import pytest
from django.core.exceptions import ValidationError

from events.series import _dates


def test_month_end_fallback_respects_inclusive_end_and_restores_original_day():
    assert _dates(date(2028, 1, 31), frequency="monthly", count=None, until=date(2028, 3, 30)) == [
        date(2028, 1, 31), date(2028, 2, 29),
    ]
    assert _dates(date(2028, 1, 31), frequency="monthly", count=None, until=date(2028, 3, 31)) == [
        date(2028, 1, 31), date(2028, 2, 29), date(2028, 3, 31),
    ]


def test_yearly_leap_day_fallback_respects_inclusive_end():
    assert _dates(date(2028, 2, 29), frequency="yearly", count=None, until=date(2029, 2, 27)) == [
        date(2028, 2, 29),
    ]
    assert _dates(date(2028, 2, 29), frequency="yearly", count=None, until=date(2029, 2, 28)) == [
        date(2028, 2, 29), date(2029, 2, 28),
    ]


@pytest.mark.parametrize("frequency", ["daily", "weekly", "monthly", "yearly"])
def test_recurrence_rejects_unbounded_or_ambiguous_limit(frequency):
    with pytest.raises(ValidationError):
        _dates(date(2028, 1, 1), frequency=frequency, count=None, until=None)
    with pytest.raises(ValidationError):
        _dates(date(2028, 1, 1), frequency=frequency, count=2, until=date(2028, 12, 31))
