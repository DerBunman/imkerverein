"""Fixed server-owned catalog; new codes require reviewed code and schema changes."""
from dataclasses import dataclass
from types import MappingProxyType

from django.db import models


class PermissionCode(models.TextChoices):
    PROFILE_READ_OWN = "profile.read_own", "Eigenes Profil lesen"
    PROFILE_EDIT_OWN = "profile.edit_own", "Eigenes Profil bearbeiten"
    MEMBERS_READ = "members.read", "Mitglieder lesen"
    MEMBERS_MANAGE = "members.manage", "Mitglieder verwalten"
    MEMBER_ACCOUNTS_READ = "members.accounts.read", "Mitgliederkontostatus lesen"
    MEMBER_ACCOUNTS_MANAGE = "members.accounts.manage", "Mitgliederkonten sperren und entsperren"
    MEMBER_INVITATIONS_SEND = "members.invitations.send", "Mitglieder einladen und erinnern"
    MEMBER_LIFECYCLE_MANAGE = "members.lifecycle.manage", "Mitgliedschaftslebenszyklus verwalten"
    MEMBERS_CIRCULARS_SEND = "members.circulars.send", "Rundschreiben versenden"
    MEMBERS_EXPORT = "members.export", "Mitglieder exportieren"
    MEMBERS_APPLICATIONS = "members.applications", "Mitgliedsanträge einsehen"
    MEMBERS_IMPORT = "members.import", "Mitglieder importieren"
    MEMBERSHIP_TYPES_MANAGE = "membership_types.manage", "Mitgliedschaftstypen pflegen"
    MEMBERSHIP_TYPES_APPROVE = "membership_types.approve", "Mitgliedschaftstypen freigeben"
    ROLES_MANAGE = "roles.manage", "Rollen pflegen"
    ROLES_ASSIGN = "roles.assign", "Rollen und Einzelrechte zuweisen"
    WEBSITE_MANAGE_CONTACT = "website.manage_contact", "Kontakteinstellungen verwalten"
    WEBSITE_MANAGE_THEME = "website.manage_theme", "Design bearbeiten"
    WEBSITE_PUBLISH_THEME = "website.publish_theme", "Design veröffentlichen"
    CONTENT_READ_INTERNAL = "content.read_internal", "Interne Nachrichten lesen"
    CONTENT_READ_BOARD = "content.read_board", "Vorstandsnachrichten lesen"
    CONTENT_EDIT = "content.edit", "Inhalte bearbeiten"
    CONTENT_PUBLISH = "content.publish", "Inhalte veröffentlichen"
    DOCUMENTS_READ_OWN = "documents.read_own", "Eigene geschützte Dokumente lesen"
    DOCUMENTS_READ_SHARED = "documents.read_shared", "Gemeinschaftliche geschützte Dokumente lesen"
    DOCUMENTS_MANAGE = "documents.manage", "Geschützte Dokumente verwalten"
    DOCUMENTS_APPROVE = "documents.approve", "Geschützte Dokumente freigeben"
    EVENTS_MANAGE = "events.manage", "Termine verwalten"
    EVENTS_READ_MEMBER = "events.read_member", "Mitgliedertermine lesen"
    EVENTS_READ_BOARD = "events.read_board", "Vorstandstermine lesen"
    ORDERS_MANAGE = "orders.manage", "Sammelbestellungen verwalten"
    PAYMENTS_READ = "payments.read", "Zahlungen lesen"
    PAYMENTS_MANAGE = "payments.manage", "Zahlungen verwalten"
    PAYMENTS_EXPORT = "payments.export", "Finanzen exportieren"
    FEES_MANAGE = "fees.catalog.manage", "Beitragskatalog und Tarife pflegen"
    FEES_APPROVE = "fees.schedule.approve", "Jahrestarife freigeben"
    FEES_ASSESSMENTS_GENERATE = "fees.assessments.generate", "Jahresabrechnungen erzeugen"
    FEES_ASSESSMENTS_ADJUST = "fees.assessments.adjust", "Jahresabrechnungen korrigieren"
    EQUIPMENT_INVENTORY_MANAGE = "equipment.inventory.manage", "Gerätebestand pflegen"
    EQUIPMENT_RESERVATION_MANAGE = "equipment.reservation.manage", "Reservierungen verwalten"
    EQUIPMENT_LOAN_ISSUE = "equipment.loan.issue", "Geräte ausgeben"
    EQUIPMENT_LOAN_RETURN = "equipment.loan.return", "Geräte zurücknehmen"


@dataclass(frozen=True)
class PermissionRule:
    resource: str
    privileged: bool
    object_required: bool
    owner_only: bool = False


CATALOG = MappingProxyType({
    PermissionCode.PROFILE_READ_OWN: PermissionRule("profile", False, True, True),
    PermissionCode.PROFILE_EDIT_OWN: PermissionRule("profile", False, True, True),
    PermissionCode.MEMBERS_READ: PermissionRule("members", True, True),
    PermissionCode.MEMBERS_MANAGE: PermissionRule("members", True, True),
    PermissionCode.MEMBER_ACCOUNTS_READ: PermissionRule("members", True, True),
    PermissionCode.MEMBER_ACCOUNTS_MANAGE: PermissionRule("members", True, True),
    PermissionCode.MEMBER_INVITATIONS_SEND: PermissionRule("members", True, True),
    PermissionCode.MEMBER_LIFECYCLE_MANAGE: PermissionRule("members", True, True),
    PermissionCode.MEMBERS_CIRCULARS_SEND: PermissionRule("members", True, False),
    PermissionCode.MEMBERS_EXPORT: PermissionRule("members", True, False),
    PermissionCode.MEMBERS_APPLICATIONS: PermissionRule("members", True, False),
    PermissionCode.MEMBERS_IMPORT: PermissionRule("members", True, False),
    PermissionCode.MEMBERSHIP_TYPES_MANAGE: PermissionRule("membership_types", True, True),
    PermissionCode.MEMBERSHIP_TYPES_APPROVE: PermissionRule("membership_types", True, True),
    PermissionCode.ROLES_MANAGE: PermissionRule("roles", True, True),
    PermissionCode.ROLES_ASSIGN: PermissionRule("roles", True, True),
    PermissionCode.WEBSITE_MANAGE_CONTACT: PermissionRule("website", True, False),
    PermissionCode.WEBSITE_MANAGE_THEME: PermissionRule("website", True, True),
    PermissionCode.WEBSITE_PUBLISH_THEME: PermissionRule("website", True, True),
    PermissionCode.CONTENT_READ_INTERNAL: PermissionRule("content", False, True),
    PermissionCode.CONTENT_READ_BOARD: PermissionRule("content", True, True),
    PermissionCode.CONTENT_EDIT: PermissionRule("content", True, True),
    PermissionCode.CONTENT_PUBLISH: PermissionRule("content", True, True),
    PermissionCode.DOCUMENTS_READ_OWN: PermissionRule("documents", True, True),
    PermissionCode.DOCUMENTS_READ_SHARED: PermissionRule("documents", True, True),
    PermissionCode.DOCUMENTS_MANAGE: PermissionRule("documents", True, True),
    PermissionCode.DOCUMENTS_APPROVE: PermissionRule("documents", True, True),
    PermissionCode.EVENTS_MANAGE: PermissionRule("events", True, True),
    PermissionCode.EVENTS_READ_MEMBER: PermissionRule("events", False, True),
    PermissionCode.EVENTS_READ_BOARD: PermissionRule("events", True, True),
    PermissionCode.ORDERS_MANAGE: PermissionRule("orders", True, True),
    PermissionCode.PAYMENTS_READ: PermissionRule("payments", True, True),
    PermissionCode.PAYMENTS_MANAGE: PermissionRule("payments", True, True),
    PermissionCode.PAYMENTS_EXPORT: PermissionRule("payments", True, False),
    PermissionCode.FEES_MANAGE: PermissionRule("fees", True, True),
    PermissionCode.FEES_APPROVE: PermissionRule("fees", True, True),
    PermissionCode.FEES_ASSESSMENTS_GENERATE: PermissionRule("fees", True, True),
    PermissionCode.FEES_ASSESSMENTS_ADJUST: PermissionRule("fees", True, True),
    PermissionCode.EQUIPMENT_INVENTORY_MANAGE: PermissionRule("equipment", True, True),
    PermissionCode.EQUIPMENT_RESERVATION_MANAGE: PermissionRule("equipment", True, True),
    PermissionCode.EQUIPMENT_LOAN_ISSUE: PermissionRule("equipment", True, True),
    PermissionCode.EQUIPMENT_LOAN_RETURN: PermissionRule("equipment", True, True),
})
