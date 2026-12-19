"""Loan eligibility resolves only the explicit approved membership-type flag.

No seeds, automatic grants or changes to existing type flags: a member is
eligible exactly when they are an active member today whose effective
membership type has an approved ``MembershipTypeVersion`` with
``equipment_loans_eligible`` explicitly True. False, NULL and unresolved
policies all mean "not eligible".
"""
from members.selectors import active_member, approved_type_version, membership_snapshot


def member_loans_eligible(member, day):
    if member is None or not active_member(member, day):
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
    snapshot = membership_snapshot(member, day)
    if snapshot["membership"] is None:
        return "Keine aktive Mitgliedschaft oder kein aktiver Status vorhanden."
    version = approved_type_version(snapshot["membership"].membership_type, day)
    if version is None or version.equipment_loans_eligible is not True:
        return "Dein Mitgliedschaftstyp ist derzeit nicht für die Geräteausleihe freigegeben."
    return ""
