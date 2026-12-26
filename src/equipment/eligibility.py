"""Loan eligibility resolves only the explicit approved membership-type flag.

No seeds, automatic grants or changes to existing type flags: a member is
eligible exactly when they are an active member today whose effective
membership type has an approved ``MembershipTypeVersion`` with
``equipment_loans_eligible`` explicitly True, and whose member rights are not
suspended (B03). False, NULL, unresolved policies and suspended rights all
mean "not eligible".
"""
from members.selectors import (
    active_member,
    approved_type_version,
    member_rights_suspended,
    membership_snapshot,
)


def member_loans_eligible(member, day):
    if member is None or not active_member(member, day):
        return False
    if member_rights_suspended(member):
        return False
    membership = membership_snapshot(member, day)["membership"]
    if membership is None:
        return False
    version = approved_type_version(membership.membership_type, day)
    if version is None:
        return False
    return version.equipment_loans_eligible is True


def eligibility_reason(member, day):
    """German, user-facing explanation for the catalog/request form."""
    if member is None:
        return "Keine aktive Mitgliedschaft vorhanden."
    if not active_member(member, day):
        return "Keine aktive Mitgliedschaft oder kein aktiver Status vorhanden."
    if member_rights_suspended(member):
        return "Deine Rechte für die Geräteausleihe ruhen derzeit; eine Ausleihe ist nicht freigegeben."
    snapshot = membership_snapshot(member, day)
    if snapshot["membership"] is None:
        return "Keine aktive Mitgliedschaft oder kein aktiver Status vorhanden."
    version = approved_type_version(snapshot["membership"].membership_type, day)
    if version is None or version.equipment_loans_eligible is not True:
        return "Dein Mitgliedschaftstyp ist derzeit für die Geräteausleihe nicht freigegeben."
    return ""
