"""Bounded, literal PDF statement using the existing embedded-font infrastructure."""

import io

from django.core.exceptions import ValidationError
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from members import export_pdf
from payments import balances

from . import presentation


def document(assessment, correction):
    current = correction or assessment
    lines = current.lines
    if len(lines) > 1000:
        raise ValidationError("Zu viele Beitragspositionen.")
    receipt = current.receivable
    rows = [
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
    rows.extend([
        ("Gesamtbetrag", presentation.money(current.amount_cents)),
        ("Offener Betrag zum Abruf", presentation.money(balances.outstanding(receipt) if receipt else 0)),
        ("Verwendungszweck", receipt.reference if receipt else "Keine Forderung"),
        ("Hinweis", "Bankverbindung beim Kassenwart erfragen. Keine automatische Abbuchung."),
    ])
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
            pdf.drawString(export_pdf.MARGIN, top - 20, "Imkerverein Brohltal")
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
