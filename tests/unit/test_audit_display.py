"""Audit projections retain per-event data and field-level privacy."""
from types import SimpleNamespace

from accounts.audit_display import role_entries
from members.audit_history import member_entries


def test_role_entries_keep_notes_and_changes_on_their_own_event():
    actor = SimpleNamespace(pk=1, email="actor@example.invalid")
    target = SimpleNamespace(pk=2, email="target@example.invalid")
    common = dict(actor=actor, target_user=target, target_user_id=target.pk,
                  role=None, role_id=None, created_at=None)
    events = [
        SimpleNamespace(**common, action="role.assign", details={"role_name": "Gerätewart", "valid_until": None}),
        SimpleNamespace(**common, action="permission.revoke", details={"permission": "example", "reason": "Korrektur"}),
    ]
    first, second = role_entries(events, {})
    assert first["changes"] == [{"label": "Rolle", "before": "Nicht zugewiesen", "after": "Gerätewart"}]
    assert first["notes"] == [{"label": "Gültig bis", "value": "Unbefristet"}]
    assert second["changes"] == [{"label": "Einzelrecht", "before": "example", "after": "Entzogen"}]
    assert second["notes"] == [{"label": "Grund", "value": "Korrektur"}]
    assert first["actor"] == second["actor"] == actor.email
    assert first["target"] == second["target"] == target.email


def test_member_entries_keep_deltas_private_and_event_specific():
    member = SimpleNamespace(display_name="Demo Biene", member_number="DEMO")
    actor = 1
    common = dict(actor_id=actor, created_at=None)
    events = [
        SimpleNamespace(**common, action="contact", details={
            "fields": ["birth_date", "not_allowlisted"],
            "changes": {"birth_date": {"before": None, "after": "2000-01-01"},
                        "not_allowlisted": {"before": "secret", "after": "secret2"}},
        }),
        SimpleNamespace(**common, action="lifecycle", details={
            "kind": "resign_correct", "account_reactivated": True,
        }),
        SimpleNamespace(**common, action="invitation", details={"revoked_count": 0}),
    ]
    first, second, third = member_entries(
        member, events, {actor: "Verwaltung"}, editable=True, account_read=True, lifecycle_by_id={},
    )
    assert first["changes"] == [
        {"label": "Geburtsdatum", "before": "Nicht angegeben", "after": "2000-01-01"},
    ]
    assert not first["notes"]
    assert not second["changes"]
    assert {"label": "Onlinekonto", "value": "Entsperrt"} in second["notes"]
    assert third["notes"] == [
        {"label": "Vorherige Einladungen widerrufen", "value": "0"},
        {"label": "Versand", "value": "Beauftragt; keine Zustellbestätigung"},
    ]
    restricted = member_entries(
        member, events, {actor: "Verwaltung"}, editable=False, account_read=False, lifecycle_by_id={},
    )
    assert not restricted[0]["changes"]
    assert restricted[0]["notes"][0] == {"label": "Geändertes Feld", "value": "Geburtsdatum"}
    assert all(note["label"] != "Onlinekonto" for note in restricted[1]["notes"])
    assert "secret" not in repr(restricted)
    assert "2000-01-01" not in repr(restricted)
