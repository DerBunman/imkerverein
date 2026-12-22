"""Bounded, literal PDF statement using the existing embedded-font infrastructure."""

import io
from hashlib import sha256

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from members import export_pdf

from . import presentation, statement_read
from .models import AnnualAssessment, AssessmentDocument, AssessmentNotice


def document(assessment, correction, instructions, *, reconstructed=False):
    current = correction or assessment
    lines = current.lines
    if len(lines) > 1000:
        raise ValidationError("Zu viele Beitragspositionen.")
    rows = [
        ("Dokumentstatus", "Nachträgliche Rekonstruktion – kein archiviertes Original" if reconstructed else "Abrechnungsfassung"),
        ("Fassung", f"Korrektur #{correction.pk}" if correction else "Erstabrechnung"),
        ("Abgerechnet am", timezone.localtime(current.created_at).strftime("%d.%m.%Y %H:%M")),
        ("Mitglied", assessment.member.display_name),
        ("Mitgliedsnummer", assessment.member.member_number),
        ("Tarif", f"{assessment.schedule.year} / Version {assessment.schedule.version}"),
        ("Fälligkeit", assessment.due_on.strftime("%d.%m.%Y")),
        ("Völker", str(current.colony_revision.count) if current.colony_revision_id else "Keine Meldung"),
        ("Ursprünglicher Beitrag", presentation.money(assessment.amount_cents)),
    ]
    if correction:
        rows.append(("Korrigierter Beitrag", presentation.money(correction.amount_cents)))
    for line in lines:
        formatted = presentation.assessment_line(line)
        rows.append((line["label"], f'{line["recipient"]} · {formatted["calculation"]} · {formatted["amount"]}'))
    open_cents = instructions.open_cents
    rows.extend([
        ("Gesamtbetrag", presentation.money(current.amount_cents)),
        ("Offener Betrag beim Abruf" if reconstructed else "Offener Betrag bei Erstellung",
         presentation.money(open_cents)),
        ("Verwendungszweck", instructions.reference or "Keine Forderung"),
        ("Hinweis", "Keine automatische Abbuchung."),
    ])
    if open_cents > 0:
        config = instructions.bank
        if config and config.iban:
            rows.extend([("Empfänger", config.recipient), ("IBAN", config.iban),
                         ("Bankverbindung gültig seit", config.valid_from.strftime("%d.%m.%Y"))])
        else:
            rows.append(("Bankverbindung", "Beim Kassenwart erfragen."))
    if reconstructed:
        rows.append(("Rekonstruiert am", timezone.localtime().strftime("%d.%m.%Y %H:%M")))
        rows.append(("Hinweis zum Altbestand", "Stammdaten und Saldo entsprechen dem heutigen Stand."))
    with export_pdf.PDF_LOCK:
        export_pdf._register_fonts()
        widths = [180, A4[0] - 2 * export_pdf.MARGIN - 180]
        cells = [export_pdf._cells(row, widths, export_pdf.BODY) for row in rows]
        pages = export_pdf._paginate(cells, A4[1] - 155)
        buffer = io.BytesIO()
        pdf = Canvas(buffer, pagesize=A4, pageCompression=1)
        pdf.setTitle(f"Jahresabrechnung {assessment.campaign_id}")
        for number, page in enumerate(pages, 1):
            top = A4[1] - 40
            pdf.setFillColor(export_pdf.GREEN)
            pdf.setFont(export_pdf.BOLD, 18)
            pdf.drawString(export_pdf.MARGIN, top, f"Jahresabrechnung {assessment.campaign_id}")
            pdf.setFont(export_pdf.BODY, 10)
            pdf.drawString(export_pdf.MARGIN, top - 20, settings.CLUB_NAME)
            top -= 42
            for index, row in enumerate(page):
                top = export_pdf._table_row(pdf, row, widths, top, stripe=index % 2 == 0)
            export_pdf._page_footer(pdf, A4, number, len(pages))
            pdf.showPage()
        pdf.save()
        content = buffer.getvalue()
    if len(content) > export_pdf.MAX_BYTES:
        raise ValidationError("PDF zu groß.")
    return content


def archive(assessment, correction=None):
    """Caller holds the issue transaction; a rendering failure rolls back the booking."""
    notice = AssessmentNotice.objects.create(
        assessment=assessment, revision=correction.pk if correction else 0, document_required=True,
    )
    snapshot = statement_read.statements(
        AnnualAssessment.objects.filter(pk=assessment.pk), revision=notice.revision,
    ).get()
    content = document(assessment, correction, statement_read.payment_instructions(snapshot))
    AssessmentDocument.objects.create(notice=notice, content=content, sha256=sha256(content).hexdigest())
    from notifications import inbox

    inbox.notify_member(
        assessment.member,
        "fee_correction_billed" if correction is not None else "fee_assessment_issued",
        target_id=str(assessment.campaign_id),
        event_key=f"fee-notice:{notice.pk}:{notice.revision}",
    )
    return notice


def archived_content(assessment, correction):
    revision = correction.pk if correction else 0
    stored = AssessmentDocument.objects.filter(
        notice__assessment=assessment, notice__revision=revision,
    ).only("content", "sha256").first()
    if stored is None:
        if AssessmentNotice.objects.filter(assessment=assessment, revision=revision, document_required=True).exists():
            raise ValidationError("Erforderliche Archivdatei fehlt. Bitte die Verwaltung informieren.")
        return None
    content = bytes(stored.content)
    if (not content.startswith(b"%PDF-") or len(content) > export_pdf.MAX_BYTES
            or sha256(content).hexdigest() != stored.sha256):
        raise ValidationError("Archivdatei beschädigt. Bitte die Verwaltung informieren.")
    return content


def archived_revisions(assessment, revisions):
    """Return only metadata; never load PDF blobs into ordinary page projections."""
    return set(AssessmentDocument.objects.filter(
        notice__assessment=assessment, notice__revision__in=revisions,
    ).values_list("notice__revision", flat=True))
