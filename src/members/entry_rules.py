"""Shared B04 deadline rules: late entry, re-entry and colony deadline hints."""
from datetime import date

from django.core.exceptions import ValidationError

CUTOFF_MONTH = 9
CUTOFF_DAY = 30
MAX_LATE_ENTRY_REASON = 300

LATE_ENTRY_LABEL = "Eintritt nach dem 30.09. als Ausnahme bestätigen"
LATE_ENTRY_HELP = (
    "Spätester unterjähriger Eintritt ist der 30.09. Bei einem Eintrittsdatum ab dem 01.10. "
    "sind diese ausdrückliche Ausnahmebestätigung und eine Begründung (maximal 300 Zeichen) "
    "erforderlich; der Nachweis wird im Änderungsprotokoll dokumentiert. Die Hauptmeldung zum "
    "01.01. und die Zahlungsfrist zum 31.03. bleiben unberührt."
)
LATE_ENTRY_ERROR = (
    "Eintritt oder Wiedereintritt nach dem 30.09.: Bitte die Ausnahme ausdrücklich bestätigen "
    "oder ein Datum bis zum 30.09. wählen."
)
LATE_ENTRY_REASON_LABEL = "Begründung der Ausnahme"
LATE_ENTRY_REASON_HELP = (
    "Pflicht bei Eintritt oder Wiedereintritt ab dem 01.10.; maximal 300 Zeichen. "
    "Der Nachweis wird im Änderungsprotokoll dokumentiert."
)
LATE_ENTRY_REASON_ERROR = (
    "Eintritt oder Wiedereintritt nach dem 30.09.: Bitte die Begründung der Ausnahme "
    "(maximal 300 Zeichen) angeben."
)
REJOIN_LATE_ENTRY_LABEL = "Wiedereintritt nach dem 30.09. als Ausnahme bestätigen"
REJOIN_LATE_ENTRY_HELP = (
    "Spätester unterjähriger Eintritt ist der 30.09. Bei einem Wiedereintrittsdatum ab dem 01.10. "
    "sind eine ausdrückliche Ausnahmebestätigung und eine Begründung (maximal 300 Zeichen) "
    "erforderlich; der Nachweis wird im Änderungsprotokoll dokumentiert. Keine harte Sperre; "
    "die Hauptmeldung zum 01.01. und die Zahlungsfrist zum 31.03. bleiben unberührt."
)
REJOIN_LATE_ENTRY_ERROR = (
    "Wiedereintritt nach dem 30.09.: Bitte die Ausnahme ausdrücklich bestätigen oder ein "
    "Wiedereintrittsdatum bis zum 30.09. wählen."
)
REJOIN_LATE_ENTRY_WARNING = (
    "Wiedereintritt nach dem 30.09.: Spätester unterjähriger Eintritt ist der 30.09. "
    "Ein Wiedereintritt ab dem 01.10. ist nur mit ausdrücklicher Ausnahmebestätigung und "
    "Begründung möglich; der Nachweis wird im Änderungsprotokoll dokumentiert."
)
COLONY_DEADLINE_HELP = (
    "Empfohlener spätester Melldetermin für Neuaufnahme/Erhöhung: 30.09. (interne Warnregel). "
    "Externe Verbands-/Abrechnungsvorgaben wie Hauptmeldung 01.01. und Zahlungsfrist 31.03. "
    "bleiben getrennt und unberührt. Eine spätere konfigurierte Meldefrist ist zulässig und "
    "wird nur als Hinweis angezeigt."
)
COLONY_DEADLINE_NOTE = (
    "Empfohlener spätester Melldetermin für Neuaufnahme/Erhöhung: 30.09. (interne Warnregel); "
    "externe Hauptmeldung (01.01.) und Zahlungsfrist (31.03.) bleiben getrennt."
)
COLONY_DEADLINE_WARNING = (
    "Die konfigurierte Meldefrist liegt nach dem 30.09. Empfohlener spätester Melldetermin "
    "für Neuaufnahme/Erhöhung ist der 30.09. (interne Warnregel); externe Hauptmeldung 01.01. "
    "und Zahlungsfrist 31.03. bleiben unberührt. Keine Sperre: Meldung und Nachmeldung bleiben möglich."
)
COLONY_DEADLINE_SCOPE = (
    "Hinweis gilt nur für Neuaufnahme/Erhöhung (interne Warnregel 30.09.); Hauptmeldung 01.01., "
    "Zahlungsfrist 31.03. und konfigurierte Meldefrist bleiben getrennte externe bzw. abrechnungsbezogene Vorgaben."
)
COLONY_LATE_REPORT_WARNING = (
    "Fallwarnung: Die Meldung oder Änderung erfolgt nach dem 30.09. bzw. nach der konfigurierten "
    "Meldefrist. Die interne Warnregel (30.09. für Neuaufnahme/Erhöhung) ist von externen "
    "Verbands-/Abrechnungsschranken (Hauptmeldung 01.01., Zahlungsfrist 31.03.) zu trennen. "
    "Die Ausnahme für Neuaufnahme/Erhöhung (erste positive Meldung oder höhere Völkerzahl als "
    "bisher) entscheidet die Mitgliederverwaltung; Mitglieder können nach dem 30.09. keine "
    "Erhöhung per Selbstbestätigung wirksam machen, sondern nutzen im Abrechnungsfall einen "
    "Änderungsantrag. Vor dem 30.09. bleibt die eigene Erhöhung möglich; Senkungen und reine "
    "Versicherungs-/Tarifänderungen bleiben im bestehenden erlaubten Rahmen ohne diese Ausnahme "
    "möglich. Nach Ablauf der konfigurierten Meldefrist ist die eigene Bearbeitung nur noch als "
    "Änderungsantrag bzw. über die Mitgliederverwaltung möglich; Verwaltungsnachmeldungen "
    "bleiben mit Begründung und gegebenenfalls Ausnahme möglich. Bestehende Frist- und "
    "Berechtigungsgrenzen bleiben unverändert."
)
COLONY_LATE_INCREASE_ADMIN_REQUIRED = (
    "Neuaufnahme oder Erhöhung nach dem 30.09.: Diese Ausnahme entscheidet die Mitgliederverwaltung. "
    "Bitte stelle im Abrechnungsfall einen Änderungsantrag oder wende dich an die "
    "Mitgliederverwaltung; eine eigene Selbstbestätigung ist nicht zulässig."
)
COLONY_LATE_REPORT_LABEL = "Späte Neuaufnahme/Erhöhung nach dem 30.09. als Ausnahme bestätigen"
COLONY_LATE_REPORT_HELP = (
    "Erforderlich nur bei Neuaufnahme/Erhöhung (erste Meldung mit positiver Völkerzahl oder neue "
    "Völkerzahl größer als bisher) nach dem 30.09. (interne Warnregel) bzw. nach der konfigurierten "
    "Meldefrist. Die Begründung ist Pflicht; der Nachweis wird im Änderungsprotokoll dokumentiert. "
    "Keine Freigabe externer Verbands-/Abrechnungsfristen; Senkungen und reine Auswahländerungen "
    "benötigen diese Ausnahme nicht."
)
COLONY_LATE_REPORT_ERROR = (
    "Späte Neuaufnahme/Erhöhung: Bitte die Ausnahme ausdrücklich bestätigen und eine "
    "Begründung angeben."
)


def cutoff_for(year):
    """Return 30 September of the given year."""
    return date(year, CUTOFF_MONTH, CUTOFF_DAY)


def is_after_cutoff(day):
    """Whether a date falls after 30 September of its own year (October through December)."""
    if day is None:
        return False
    return day > cutoff_for(day.year)


def late_entry(day):
    """Compatibility alias for an admission date after 30 September."""
    return is_after_cutoff(day)


def colony_deadline_after_cutoff(year, closes_on):
    """Whether a reporting year's configured deadline falls after 30 September of that year."""
    if year is None or closes_on is None:
        return False
    return closes_on > cutoff_for(year)


def validate_late_entry_exception(day, confirmed, reason=None):
    """Fail closed for late admissions/re-entries and return normalized audit details.

    The cutoff is a warning rule, not an automatic hard date lock: a late date is
    accepted only with an explicit confirmation and a non-empty reason.
    """
    if not late_entry(day):
        return {"late_entry_exception": False, "late_entry_reason": ""}
    reason_text = (reason or "").strip()
    if confirmed is not True:
        raise ValidationError(LATE_ENTRY_ERROR)
    if not reason_text or len(reason_text) > MAX_LATE_ENTRY_REASON:
        raise ValidationError(LATE_ENTRY_REASON_ERROR)
    return {"late_entry_exception": True, "late_entry_reason": reason_text}


def require_late_entry_exception(day, confirmed, reason=None):
    """Compatibility helper returning whether a validated late entry exception applies."""
    return validate_late_entry_exception(day, confirmed, reason)["late_entry_exception"]


def report_after_cutoff(year, today):
    """Whether a report/change actually happens after the internal 30 September rule date."""
    if year is None or today is None:
        return False
    return today > cutoff_for(year)


def report_after_deadline(closes_on, today):
    """Whether the configured reporting deadline has already passed."""
    return closes_on is not None and today is not None and today > closes_on


def late_report_state(year, closes_on, today):
    """Separate internal 30.09 warning and configured reporting deadline state."""
    after_cutoff = report_after_cutoff(year, today)
    after_deadline = report_after_deadline(closes_on, today)
    return {
        "after_cutoff": after_cutoff,
        "after_deadline": after_deadline,
        "late": after_cutoff or after_deadline,
    }


def colony_report_increase(previous_count, count):
    """Whether a colony report is a new admission or an increase of the colony count."""
    if count is None:
        return False
    if previous_count is None:
        return count > 0
    return count > previous_count


def validate_late_report_exception(year, closes_on, today, confirmed, reason, *, is_increase=False):
    """Fail closed for a late Neuaufnahme/Erhöhung and return audit details.

    The internal 30.09 warning/exception rule applies only to new positive reports
    and increases. Decreases, unchanged counts and pure selection changes are not
    subject to this exception; existing external deadlines remain enforced elsewhere.
    """
    state = late_report_state(year, closes_on, today)
    result = {
        **state,
        "late_report_increase": bool(is_increase),
        "late_report_exception": False,
        "late_report_reason": "",
    }
    if not state["late"] or not is_increase:
        return result
    reason_text = (reason or "").strip()
    if confirmed is not True or not reason_text or len(reason_text) > MAX_LATE_ENTRY_REASON:
        raise ValidationError(COLONY_LATE_REPORT_ERROR)
    result.update(late_report_exception=True, late_report_reason=reason_text)
    return result
