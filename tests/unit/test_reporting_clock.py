from datetime import date

from members import reporting_clock


def test_reporting_clock_defaults_to_real_date(settings, monkeypatch):
    settings.ANNUAL_TEST_DATE = None
    monkeypatch.setattr(reporting_clock.timezone, "localdate", lambda: date(2026, 12, 16))
    assert reporting_clock.simulated_date() is None
    assert reporting_clock.today() == date(2026, 12, 16)


def test_reporting_clock_requires_isolated_local_environment(settings, monkeypatch):
    settings.ANNUAL_TEST_DATE = date(2027, 1, 2)
    monkeypatch.setattr(reporting_clock.timezone, "localdate", lambda: date(2026, 12, 16))
    monkeypatch.setattr(reporting_clock, "isolated_local_development", lambda: False)
    assert reporting_clock.simulated_date() is None
    assert reporting_clock.today() == date(2026, 12, 16)
    monkeypatch.setattr(reporting_clock, "isolated_local_development", lambda: True)
    assert reporting_clock.simulated_date() == date(2027, 1, 2)
    assert reporting_clock.today() == date(2027, 1, 2)
    assert reporting_clock.timezone.localdate() == date(2026, 12, 16)
