"""Collective-order eligibility resolves explicit type and rights-suspension flags.

All membership types are treated equally: a member is eligible exactly when
they are an active, non-archived member today, their rights are not suspended
(B03) and their effective membership type has an approved
``MembershipTypeVersion`` with ``collective_orders_eligible`` explicitly True.
NULL, False and unresolved policies deny. Portal access itself is not removed
by the rights-suspension flag; only collective-order participation rests.
"""
from members.selectors import (
    active_member,
    approved_type_version,
    member_rights_suspended,
    membership_snapshot,
)


def member_orders_eligible(member, day):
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
    return version.collective_orders_eligible is True


def eligibility_reason(member, day):
    if member is None:
        return "Keine aktive Mitgliedschaft vorhanden."
    if not active_member(member, day):
        return "Keine aktive Mitgliedschaft oder kein aktiver Status vorhanden."
    if member_rights_suspended(member):
        return "Mitgliedsrechte ruhen derzeit."
    snapshot = membership_snapshot(member, day)
    if snapshot["membership"] is None:
        return "Keine aktive Mitgliedschaft oder kein aktiver Status vorhanden."
    version = approved_type_version(snapshot["membership"].membership_type, day)
    if version is None or version.collective_orders_eligible is not True:
        return "Dein Mitgliedschaftstyp ist derzeit nicht für Sammelbestellungen freigegeben."
    return ""
