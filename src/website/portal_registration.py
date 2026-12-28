"""Built-in navigation, task and dashboard adapter registrations for the portal."""
from annualcycle import projections as annualcycle_projections
from circulars import access as circulars_access
from events import access as event_access
from events import manual_delivery as event_delivery
from fees import access as fee_access
from fees import account_views as fee_account
from members import (
    applications,
    colonies,
    import_service,
    member_admin,
    member_directory,
    protected_documents,
    type_admin,
)
from notifications import contact_settings
from orders import access as order_access
from payments import access as payment_access

from . import cms, news
from .portal_dashboard import (
    board_equipment_section,
    board_event_section,
    board_fee_section,
    board_finance_section,
    board_order_section,
    colony_information_section,
    news_section,
)
from .portal_navigation import (
    authenticated,
    can_manage_equipment,
    can_manage_news,
    can_manage_pages,
    can_manage_roles,
    can_manage_theme,
    can_view_equipment,
    content_route,
)
from .portal_registry import (
    NavigationAdapter,
    TaskSource,
    register_dashboard,
    register_navigation,
    register_task,
    route_matches,
)
from .portal_tasks import (
    pending_annual_change_count,
    pending_annual_count,
    pending_annual_delivery_count,
    pending_application_count,
    pending_colony_admin_count,
    pending_equipment_extension_count,
    pending_equipment_loan_extension_count,
    pending_equipment_loan_notice_count,
    pending_equipment_loan_overdue_count,
    pending_equipment_loan_transfer_count,
    pending_equipment_member_transfer_count,
    pending_equipment_notice_count,
    pending_equipment_request_count,
    pending_event_delivery_count,
    pending_fee_reminder_count,
    pending_fulfillment_notice_count,
    pending_inventory_count,
    pending_order_admin_count,
    pending_order_member_count,
    pending_profile_count,
    task_section,
)


def _register_navigation_adapters():
    register_navigation(NavigationAdapter(
        "internal", "member", "website:news_internal", "Nachrichten",
        news.has_reader_access, route_matches("website", prefix="news_internal"),
        icon="news",
    ))
    register_navigation(NavigationAdapter(
        "protected-docs", "member", "protected_docs:own", "Meine Dokumente",
        protected_documents.can_read_own, route_matches("protected_docs", "own"), icon="lock",
    ))
    register_navigation(NavigationAdapter(
        "protected-docs-shared", "member", "protected_docs:shared", "Vereinsdokumente",
        protected_documents.can_read_shared, route_matches("protected_docs", "shared"), icon="file",
    ))
    register_navigation(NavigationAdapter(
        "protected-docs-admin", "club", "protected_docs:admin_index", "Dokumente verwalten",
        protected_documents.can_admin, route_matches("protected_docs", "admin_index", "create", "create_personal", "detail", "preview"),
        icon="file",
    ))
    register_navigation(NavigationAdapter(
        "fees-own", "member", "accounts:fees_own", "Meine Beiträge",
        colonies.can_read_own, route_matches("accounts", "fees_own", "fees_own_detail", "fees_own_pdf"), icon="tag",
    ))
    register_navigation(NavigationAdapter(
        "colony-own", "member", "accounts:colonies", "Meine Jahresmeldungen",
        colonies.can_read_own, route_matches("accounts", "colonies"), icon="calendar",
    ))
    register_navigation(NavigationAdapter(
        "member-directory", "member", "accounts:member_directory", "Mitgliederübersicht",
        member_directory.can_view, route_matches("accounts", "member_directory"), icon="member",
    ))
    register_navigation(NavigationAdapter(
        "events-calendar", "member", "events:calendar", "Termine",
        event_access.can_calendar, route_matches("events", "calendar", "create", "create_series", "detail",
                                                "series_detail", "feed_settings"), icon="calendar",
    ))
    register_navigation(NavigationAdapter(
        "pages", "website", "website:cms", "Seiteninhalte",
        can_manage_pages, lambda match: content_route(match, "pages"),
        icon="pages",
    ))
    register_navigation(NavigationAdapter(
        "news", "website", "website:news_admin", "Nachrichten verwalten",
        can_manage_news, lambda match: content_route(match, "news"),
        icon="news",
    ))
    register_navigation(NavigationAdapter(
        "contact-settings", "website", "website:contact_settings", "Kontakteinstellungen",
        contact_settings.can_manage, route_matches("website", "contact_settings"), icon="website",
    ))
    register_navigation(NavigationAdapter(
        "member-admin", "club", "member_admin:index", "Mitglieder",
        member_admin.can_list, route_matches("member_admin", "index", "detail", "invite", "invite_selected", "lifecycle", "rights", "account_access", "export", "profile_requests", "profile_request_decide", "first_entry", "person_classification"), icon="member",
    ))
    register_navigation(NavigationAdapter(
        "colony-admin", "club", "member_admin:colony_index", "Jahresmeldungen",
        member_admin.can_list, route_matches("member_admin", "colony_index", "colony_member", "colony_year_edit", "colony_batch", "colony_batch_year"), icon="calendar",
    ))
    register_navigation(NavigationAdapter(
        "member-applications", "club", "member_application_admin:index", "Mitgliedsanträge",
        applications.can_review, route_matches("member_application_admin", "index", "decide", "resend"), icon="member",
    ))
    register_navigation(NavigationAdapter(
        "member-import", "club", "member_import:index", "Mitglieder importieren",
        import_service.can_import, route_matches("member_import", "index", "template"), icon="file",
    ))
    register_navigation(NavigationAdapter(
        "fees", "club", "fees:index", "Beitragsverwaltung",
        fee_access.can_list, route_matches("fees", prefix=""), icon="tag",
    ))
    register_navigation(NavigationAdapter(
        "finances", "club", "payments:index", "Finanzen",
        payment_access.can_list,
        lambda match: (route_matches("payments", prefix="")(match)
                       or route_matches("cashbook", prefix="")(match)),
        icon="tag",
    ))
    register_navigation(NavigationAdapter(
        "annual-cycle", "club", "annualcycle:index", "Jahresablauf",
        annualcycle_projections.navigation_allowed,
        route_matches("annualcycle", prefix=""),
        icon="calendar",
    ))
    register_navigation(NavigationAdapter(
        "event-delivery", "club", "events:manual_notices", "Terminbenachrichtigungen",
        event_delivery.can_list, route_matches("events", "manual_notices"), icon="calendar",
    ))
    register_navigation(NavigationAdapter(
        "circulars", "club", "circulars_admin:index", "Rundschreiben",
        circulars_access.can_read, route_matches("circulars_admin", prefix=""), icon="mail",
    ))
    register_navigation(NavigationAdapter(
        "membership-types", "club", "members:types", "Mitgliedschaftstypen",
        type_admin.can_list, route_matches("members", prefix="type"), icon="member",
    ))
    register_navigation(NavigationAdapter(
        "identity", "administration", "website:identity", "Vereinsidentität",
        cms.can_manage_identity, route_matches("website", "identity"),
        icon="website",
    ))
    register_navigation(NavigationAdapter(
        "theme", "administration", "website:cms_edit", "Erscheinungsbild",
        can_manage_theme, lambda match: content_route(match, "theme"), (("key", "theme"),),
        icon="palette",
    ))
    register_navigation(NavigationAdapter(
        "roles", "administration", "accounts:role_admin", "Rollen und Rechte",
        can_manage_roles, route_matches("accounts", prefix="role_"),
        icon="shield",
    ))
    register_navigation(NavigationAdapter(
        "profile", "account", "accounts:profile", "Persönliche Daten",
        authenticated, route_matches("accounts", "profile", "profile_contact", "profile_change_request", "profile_request_withdraw", "public_profile", "public_profile_withdraw", "public_profile_image"),
        icon="user",
    ))
    register_navigation(NavigationAdapter(
        "security", "account", "accounts:security", "Passwort und Sicherheit",
        authenticated, route_matches("accounts", "security", prefix="mfa_"),
        icon="lock",
    ))
    register_navigation(NavigationAdapter(
        "notifications", "account", "accounts:notifications", "Benachrichtigungen",
        authenticated, route_matches("accounts", "notifications", "notification_center"),
        icon="mail",
    ))
    register_navigation(NavigationAdapter(
        "equipment", "member", "equipment:catalog", "Geräte",
        can_view_equipment, route_matches("equipment", prefix=""),
        icon="wrench",
    ))
    register_navigation(NavigationAdapter(
        "equipment-admin", "club", "equipment_admin:index", "Geräteverwaltung",
        can_manage_equipment, route_matches("equipment_admin", prefix=""),
        icon="wrench",
    ))
    register_navigation(NavigationAdapter(
        "orders", "member", "orders:index", "Sammelbestellungen",
        order_access.can_view_member_area, route_matches("orders", prefix=""),
        icon="tag",
    ))
    register_navigation(NavigationAdapter(
        "orders-admin", "club", "orders_admin:index", "Bestellverwaltung",
        order_access.can_manage_any, route_matches("orders_admin", prefix=""),
        icon="tag",
    ))
    register_navigation(NavigationAdapter(
        "fulfillment-admin", "club", "fulfillment_admin:index", "Bestellabwicklung",
        order_access.can_manage_any, route_matches("fulfillment_admin", prefix=""),
        icon="tag",
    ))


def _register_task_adapters():
    register_task("equipment-requests", TaskSource(
        "equipment-admin", "Offene Geräteanfragen", "equipment_admin:reservation_list",
        pending_equipment_request_count, "Reservierungsanfragen prüfen und entscheiden.", "?status=requested",
    ))
    register_task("equipment-extensions", TaskSource(
        "equipment-admin", "Offene Verlängerungen", "equipment_admin:reservation_list",
        pending_equipment_extension_count, "Verlängerungsanfragen prüfen und entscheiden.", "?erweiterungen=1",
    ))
    register_task("equipment-notices", TaskSource(
        "equipment-admin", "Offene Gerätemitteilungen", "equipment_admin:notice_list",
        pending_equipment_notice_count, "Manuelle Mitteilungen und Stornierungen dokumentieren.",
    ))
    register_task("equipment-inventory", TaskSource(
        "equipment-admin", "Bestandsänderungen mitteilen", "equipment_admin:inventory_communications",
        pending_inventory_count, "Offline-Mitteilung zum Gerätebestand prüfen und dokumentieren.",
    ))
    register_task("equipment-loan_overdue", TaskSource(
        "equipment-admin", "Überfällige Ausleihen", "equipment_admin:loan_list",
        pending_equipment_loan_overdue_count, "Überfällige Ausleihen zurücknehmen oder Erinnerung dokumentieren.",
        "?status=overdue",
    ))
    register_task("equipment-loan_extensions", TaskSource(
        "equipment-admin", "Offene Leihverlängerungen", "equipment_admin:loan_list",
        pending_equipment_loan_extension_count, "Leihverlängerungen prüfen und entscheiden.",
        "?verlaengerungen=1",
    ))
    register_task("equipment-loan_notices", TaskSource(
        "equipment-admin", "Offene Leihmitteilungen", "equipment_admin:notice_list",
        pending_equipment_loan_notice_count, "Manuelle Mitteilungen zu Ausleihen dokumentieren.",
        "?art=leihe",
    ))
    register_task("equipment-member_transfers", TaskSource(
        "equipment", "Offene Geräteübernahmen", "equipment:my_transfers",
        pending_equipment_member_transfer_count,
        "Übernahme einer Weiterverleihung bestätigen oder ablehnen.",
    ))
    register_task("equipment-loan_transfers", TaskSource(
        "equipment-admin", "Offene Weiterverleihungs-Entlastungen", "equipment_admin:loan_list",
        pending_equipment_loan_transfer_count,
        "Bestätigte Übernahmen prüfen und Entlastung entscheiden.",
        "?weiterverleihungen=1",
    ))
    register_task("orders-member", TaskSource(
        "orders", "Bestellreservierungen bestätigen", "orders:my_orders",
        pending_order_member_count,
        "Endpreise prüfen und Altbestellungen ausdrücklich bestätigen.",
        "?status=reserved",
    ))
    register_task("orders-admin", TaskSource(
        "orders-admin", "Bestellkampagnen mit Handlungsbedarf", "orders_admin:campaign_list",
        pending_order_admin_count,
        "Bestellschluss setzen oder Endpreise feststellen.",
        "?action=1",
    ))
    register_task("fulfillment-notices", TaskSource(
        "fulfillment-admin", "Offene Abholmitteilungen", "fulfillment_admin:notice_list",
        pending_fulfillment_notice_count,
        "Manuelle Abholmitteilungen dokumentieren.",
    ))
    register_task("fees-own", TaskSource(
        "fees-own", "Offene Jahresbeiträge", "accounts:fees_own",
        fee_account.pending_count, "Offene Beiträge und Zahlungsinformationen prüfen.",
    ))
    register_task("colony-own", TaskSource(
        "colony-own", "Völkermeldung", "accounts:colonies",
        colonies.pending_own_count, "Offene Jahresmeldungen abgeben – auch nach Ablauf der Meldefrist.",
    ))
    register_task("colony-admin", TaskSource(
        "colony-admin", "Überfällige Völkermeldungen", "member_admin:colony_index",
        pending_colony_admin_count, "Offene Pflichtmeldungen nachhalten oder nacherfassen.", "?status=ueberfaellig",
    ))
    register_task("annual-assessments", TaskSource(
        "colony-admin", "Jahresabrechnungen und Nachmeldungen", "member_admin:colony_batch",
        pending_annual_count, "Offene abrechnungsbereite Meldungen und Nachmeldungen des jüngsten fälligen Meldejahres prüfen.",
    ))
    register_task("annual-changes", TaskSource(
        "colony-admin", "Änderungsanträge zu Jahresmeldungen", "member_admin:colony_batch",
        pending_annual_change_count, "Nachträgliche Völker- und Versicherungsänderungen prüfen.", "?aenderungsantraege=1",
    ))
    register_task("annual-delivery", TaskSource(
        "colony-admin", "Offene Zustellungen zu Jahresmeldungen", "member_admin:colony_batch",
        pending_annual_delivery_count, "Nicht eingeplante oder fehlgeschlagene Versandvorgänge prüfen.", "?zustellung=1",
    ))
    register_task("fee-reminders", TaskSource(
        "finances", "Offene Zahlungserinnerungen", "payments:fee_reminders",
        pending_fee_reminder_count, "Offene Beitragsforderungen vor oder nach Fälligkeit nachhalten.",
    ))
    register_task("annual-cycle", TaskSource(
        "annual-cycle", "Jahresablauf-Fristen", "annualcycle:index",
        annualcycle_projections.task_count,
        "Fällige Jahresprozesse im verantwortlichen Scope prüfen; bestehende Aufgaben bleiben getrennt.",
        query_for=annualcycle_projections.task_query,
    ))
    register_task("event-delivery", TaskSource(
        "event-delivery", "Offene Terminbenachrichtigungen", "events:manual_notices",
        pending_event_delivery_count, "Persönliche Zustellung oder Brief dokumentieren.",
    ))
    register_task("profile-requests", TaskSource(
        "member-admin", "Änderungswünsche", "member_admin:profile_requests",
        pending_profile_count, "Geschützte Stammdaten prüfen und entscheiden.",
    ))
    register_task("membership-applications", TaskSource(
        "member-applications", "Mitgliedsanträge", "member_application_admin:index",
        pending_application_count, "Bestätigte Mitgliedsanträge entscheiden.", "?status=offen",
    ))


def _register_dashboard_providers():
    register_dashboard("tasks", task_section)
    register_dashboard("colony-information", colony_information_section)
    register_dashboard("internal-news", lambda request: news_section(request, internal=True))
    register_dashboard("public-news", lambda request: news_section(request, internal=False))
    register_dashboard("board-finances", board_finance_section)
    register_dashboard("board-fees", board_fee_section)
    register_dashboard("board-equipment", board_equipment_section)
    register_dashboard("board-orders", board_order_section)
    register_dashboard("board-events", board_event_section)


def register_builtin_adapters():
    """Register code-owned built-in portal adapters once at startup."""
    _register_navigation_adapters()
    _register_task_adapters()
    _register_dashboard_providers()
