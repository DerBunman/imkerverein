from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError

from fees.report_baseline import compare_snapshot, effective_snapshot


def report(pk, kind, predecessor=None, *, recipient="IVR", campaign=2027, occurred_on=None):
    return SimpleNamespace(
        pk=pk, kind=kind, predecessor_id=predecessor, recipient=recipient, campaign_id=campaign,
        occurred_on=occurred_on or date(2027, 1, 1) + timedelta(days=predecessor is not None),
    )


def row(member, value):
    return SimpleNamespace(member_id=member, snapshot={"id": str(member), "value": value})


def resolve(reports, rows):
    return effective_snapshot(reports, rows, campaign_id=2027, recipient="IVR")


def test_partial_only_changes_included_members_and_comparison_never_removes_absent():
    full = report(30, "full")
    partial = report(2, "partial", 30)
    snapshot = resolve([partial, full], {30: [row(1, "a"), row(2, "b")], 2: [row(1, "c")]})
    assert snapshot == {1: {"id": "1", "value": "c"}, 2: {"id": "2", "value": "b"}}
    comparison = compare_snapshot(snapshot, [{"id": "1", "value": "new"}, {"id": "3", "value": "x"}])
    assert comparison == {
        "added": [{"id": "3", "value": "x"}],
        "changed": [{"id": "1", "value": "new"}],
        "changed_before": [{"id": "1", "value": "c"}],
        "unchanged": [],
        "not_in_projection": [{"id": "2", "value": "b"}],
    }


def test_full_replaces_earlier_effective_snapshot():
    assert resolve(
        [report(1, "full"), report(2, "full", 1)],
        {1: [row(1, "a")], 2: [row(2, "b")]},
    ) == {2: {"id": "2", "value": "b"}}


@pytest.mark.parametrize("reports,rows", [
    ([report(1, "unknown")], {1: []}),
    ([report(1, "partial")], {1: []}),
    ([report(1, "full"), report(2, "partial", 99)], {1: [], 2: []}),
    ([report(1, "full"), report(2, "partial", 1), report(3, "partial", 1)], {1: [], 2: [], 3: []}),
    ([report(1, "full"), report(2, "partial", 1, recipient="Andere")], {1: [], 2: []}),
    ([report(1, "full")], {}),
    ([report(1, "full")], {1: [row(1, "a"), row(1, "b")]}),
    ([report(1, "full")], {1: [SimpleNamespace(member_id=1, snapshot={"id": "2"})]}),
])
def test_ambiguous_or_corrupt_chain_stays_open(reports, rows):
    with pytest.raises(ValidationError):
        resolve(reports, rows)


def test_same_day_chain_is_not_inferred():
    with pytest.raises(ValidationError, match="Reihenfolge"):
        resolve([report(1, "full"), report(2, "partial", 1, occurred_on=date(2027, 1, 1))], {1: [], 2: []})
