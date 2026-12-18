from datetime import UTC, datetime
from unittest import TestCase

from events.local_time import InvalidLocalTime, resolve_berlin_time


class BerlinLocalTimeTests(TestCase):
    def test_normal_winter_and_summer_times(self):
        self.assertEqual(
            resolve_berlin_time(datetime(2026, 1, 15, 12)),
            datetime(2026, 1, 15, 11, tzinfo=UTC),
        )
        self.assertEqual(
            resolve_berlin_time(datetime(2026, 7, 15, 12)),
            datetime(2026, 7, 15, 10, tzinfo=UTC),
        )

    def test_spring_gap_is_invalid(self):
        with self.assertRaises(InvalidLocalTime):
            resolve_berlin_time(datetime(2026, 3, 29, 2, 30))

    def test_spring_transition_2026_valid_times(self):
        # 29.03.2026 01:59 ist gültig (vor dem Sprung)
        self.assertEqual(
            resolve_berlin_time(datetime(2026, 3, 29, 1, 59)),
            datetime(2026, 3, 29, 0, 59, tzinfo=UTC),
        )
        # 29.03.2026 03:00 ist gültig (nach dem Sprung)
        self.assertEqual(
            resolve_berlin_time(datetime(2026, 3, 29, 3, 0)),
            datetime(2026, 3, 29, 1, 0, tzinfo=UTC),
        )

    def test_spring_transition_2026_invalid_times(self):
        # 29.03.2026 02:00 ist ungültig (im Sprungbereich)
        with self.assertRaises(InvalidLocalTime):
            resolve_berlin_time(datetime(2026, 3, 29, 2, 0))
        # 29.03.2026 02:59 ist ungültig (im Sprungbereich)
        with self.assertRaises(InvalidLocalTime):
            resolve_berlin_time(datetime(2026, 3, 29, 2, 59))

    def test_autumn_fold_requires_explicit_occurrence(self):
        wall_time = datetime(2026, 10, 25, 2, 30)
        with self.assertRaises(InvalidLocalTime):
            resolve_berlin_time(wall_time)
        self.assertEqual(
            resolve_berlin_time(wall_time, occurrence="earlier"),
            datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
        )
        self.assertEqual(
            resolve_berlin_time(wall_time, occurrence="later"),
            datetime(2026, 10, 25, 1, 30, tzinfo=UTC),
        )

    def test_rejects_aware_input_and_invalid_or_inapplicable_choice(self):
        with self.assertRaises(InvalidLocalTime):
            resolve_berlin_time(datetime(2026, 1, 15, 12, tzinfo=UTC))
        with self.assertRaises(InvalidLocalTime):
            resolve_berlin_time(datetime(2026, 1, 15, 12), occurrence="earlier")
        with self.assertRaises(InvalidLocalTime):
            resolve_berlin_time(datetime(2026, 10, 25, 2, 30), occurrence="unknown")
