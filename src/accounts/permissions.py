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
    description: str = ""


RESOURCE_LABELS = MappingProxyType({
    "profile": "Eigenes Konto und Profil",
    "members": "Mitglieder und Mitgliedschaften",
    "membership_types": "Mitgliedschaftstypen und Vereinsregeln",
    "roles": "Rollenverwaltung",
    "website": "Website und Auftritt",
    "content": "Nachrichten und Inhalte",
    "documents": "Geschützte Dokumente",
    "events": "Termine",
    "orders": "Sammelbestellungen",
    "fees": "Beiträge und Jahresabrechnung",
    "payments": "Kasse und Zahlungen",
    "equipment": "Geräte und Ausleihe",
})
RESOURCE_ORDER = tuple(RESOURCE_LABELS)

CATALOG = MappingProxyType({
    PermissionCode.PROFILE_READ_OWN: PermissionRule(
        "profile", False, True, True,
        "Das eigene Profil und die eigenen Kontaktdaten anzeigen.",
    ),
    PermissionCode.PROFILE_EDIT_OWN: PermissionRule(
        "profile", False, True, True,
        "Das eigene Profil und die eigenen Kontaktdaten bearbeiten.",
    ),
    PermissionCode.MEMBERS_READ: PermissionRule(
        "members", False, True,
        description="Mitgliederliste und Mitgliedsstammdaten im erlaubten Bereich lesen.",
    ),
    PermissionCode.MEMBERS_MANAGE: PermissionRule(
        "members", True, True,
        description="Mitglieder anlegen und Stammdaten sowie Mitgliedschaften bearbeiten.",
    ),
    PermissionCode.MEMBER_ACCOUNTS_READ: PermissionRule(
        "members", True, True,
        description="Kontostatus, Einladungen und letzte Anmeldung von Mitgliedern einsehen.",
    ),
    PermissionCode.MEMBER_ACCOUNTS_MANAGE: PermissionRule(
        "members", True, True,
        description="Mitgliedskonten sperren und entsperren.",
    ),
    PermissionCode.MEMBER_INVITATIONS_SEND: PermissionRule(
        "members", True, True,
        description="Mitglieder einladen und Erinnerungen versenden.",
    ),
    PermissionCode.MEMBER_LIFECYCLE_MANAGE: PermissionRule(
        "members", True, True,
        description="Statuswechsel und Beendigung von Mitgliedschaften verwalten.",
    ),
    PermissionCode.MEMBERS_CIRCULARS_SEND: PermissionRule(
        "members", True, False,
        description="Rundschreiben bestätigen und an Mitglieder versenden.",
    ),
    PermissionCode.MEMBERS_EXPORT: PermissionRule(
        "members", True, False,
        description="Mitgliederliste als CSV-, XLSX- oder PDF-Datei exportieren.",
    ),
    PermissionCode.MEMBERS_APPLICATIONS: PermissionRule(
        "members", True, False,
        description="Mitgliedsanträge und bestätigte Antragsdaten einsehen.",
    ),
    PermissionCode.MEMBERS_IMPORT: PermissionRule(
        "members", True, False,
        description="Mitglieder per CSV-Import übernehmen.",
    ),
    PermissionCode.MEMBERSHIP_TYPES_MANAGE: PermissionRule(
        "membership_types", True, True,
        description="Mitgliedschaftstypen und zeitlich gültige Vereinsregeln pflegen.",
    ),
    PermissionCode.ROLES_MANAGE: PermissionRule(
        "roles", True, True,
        description="Portalrollen anlegen, bearbeiten und archivieren.",
    ),
    PermissionCode.ROLES_ASSIGN: PermissionRule(
        "roles", True, True,
        description="Rollen und Einzelrechte an Konten zuweisen oder entziehen.",
    ),
    PermissionCode.WEBSITE_MANAGE_CONTACT: PermissionRule(
        "website", True, False,
        description="Kontaktformular-Empfänger und Bestätigungstexte verwalten.",
    ),
    PermissionCode.WEBSITE_MANAGE_THEME: PermissionRule(
        "website", True, True,
        description="Design- und Menüentwürfe der Website bearbeiten.",
    ),
    PermissionCode.WEBSITE_PUBLISH_THEME: PermissionRule(
        "website", True, True,
        description="Design- und Menüentwürfe der Website veröffentlichen.",
    ),
    PermissionCode.CONTENT_READ_INTERNAL: PermissionRule(
        "content", False, True,
        description="Interne Nachrichten für Mitglieder lesen.",
    ),
    PermissionCode.CONTENT_READ_BOARD: PermissionRule(
        "content", True, True,
        description="Vorstandsnachrichten lesen.",
    ),
    PermissionCode.CONTENT_EDIT: PermissionRule(
        "content", True, True,
        description="Nachrichten und Seiteninhalte bearbeiten.",
    ),
    PermissionCode.CONTENT_PUBLISH: PermissionRule(
        "content", True, True,
        description="Inhalte und Nachrichten veröffentlichen.",
    ),
    PermissionCode.DOCUMENTS_READ_OWN: PermissionRule(
        "documents", False, True,
        description="Eigene persönliche geschützte Dokumente lesen.",
    ),
    PermissionCode.DOCUMENTS_READ_SHARED: PermissionRule(
        "documents", False, True,
        description="Gemeinschaftliche geschützte Dokumente lesen.",
    ),
    PermissionCode.DOCUMENTS_MANAGE: PermissionRule(
        "documents", True, True,
        description="Geschützte Dokumente und ihre Versionen verwalten.",
    ),
    PermissionCode.DOCUMENTS_APPROVE: PermissionRule(
        "documents", True, True,
        description="Geschützte Dokumente freigeben oder zurückziehen.",
    ),
    PermissionCode.EVENTS_MANAGE: PermissionRule(
        "events", True, True,
        description="Termine anlegen, bearbeiten und verwalten.",
    ),
    PermissionCode.EVENTS_READ_MEMBER: PermissionRule(
        "events", False, True,
        description="Mitgliedertermine lesen.",
    ),
    PermissionCode.EVENTS_READ_BOARD: PermissionRule(
        "events", True, True,
        description="Vorstandstermine lesen.",
    ),
    PermissionCode.ORDERS_MANAGE: PermissionRule(
        "orders", True, True,
        description="Sammelbestellungen und Bestellvorgänge verwalten.",
    ),
    PermissionCode.PAYMENTS_READ: PermissionRule(
        "payments", True, True,
        description="Kassenbuch, Zahlungen und Finanzübersichten lesen.",
    ),
    PermissionCode.PAYMENTS_MANAGE: PermissionRule(
        "payments", True, True,
        description="Zahlungen, Kassenbuch und Konten verwalten.",
    ),
    PermissionCode.PAYMENTS_EXPORT: PermissionRule(
        "payments", True, False,
        description="Finanzdaten als Datei exportieren.",
    ),
    PermissionCode.FEES_MANAGE: PermissionRule(
        "fees", True, True,
        description="Beitragskatalog, Empfänger und Tarifgrundlagen pflegen.",
    ),
    PermissionCode.FEES_APPROVE: PermissionRule(
        "fees", True, True,
        description="Jahrestarife freigeben.",
    ),
    PermissionCode.FEES_ASSESSMENTS_GENERATE: PermissionRule(
        "fees", True, True,
        description="Jahresabrechnungen erzeugen.",
    ),
    PermissionCode.FEES_ASSESSMENTS_ADJUST: PermissionRule(
        "fees", True, True,
        description="Jahresabrechnungen korrigieren.",
    ),
    PermissionCode.EQUIPMENT_INVENTORY_MANAGE: PermissionRule(
        "equipment", True, True,
        description="Gerätebestand, Gerätetypen und Inventardaten pflegen.",
    ),
    PermissionCode.EQUIPMENT_RESERVATION_MANAGE: PermissionRule(
        "equipment", True, True,
        description="Geräte reservieren und Reservierungen verwalten.",
    ),
    PermissionCode.EQUIPMENT_LOAN_ISSUE: PermissionRule(
        "equipment", True, True,
        description="Geräte ausgeben und Leihverlängerungen bearbeiten.",
    ),
    PermissionCode.EQUIPMENT_LOAN_RETURN: PermissionRule(
        "equipment", True, True,
        description="Rückgaben von ausgeliehenen Geräten erfassen.",
    ),
})
