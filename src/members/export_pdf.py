"""Bounded text-only PDF export; no markup, external assets or member-supplied paths."""
import io
import unicodedata
from pathlib import Path
from threading import Lock

from django.core.exceptions import ValidationError
from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
BODY = "MemberExportSans"
BOLD = "MemberExportSansBold"
GREEN = colors.HexColor("#294638")
INK = colors.HexColor("#21332b")
MUTED = colors.HexColor("#52645a")
LINE = colors.HexColor("#d5ded8")
STRIPE = colors.HexColor("#f3f6f4")
MARGIN = 28
PAD = 5
SIZE = 9
LEADING = 12
MAX_PAGES = 100
MAX_BYTES = 4 * 1024 * 1024
# Readable minimum widths, including cell padding. Widen long text fields first.
WIDTHS = {
    "member_number": 76, "legacy_reference": 46, "salutation": 44,
    "given_names": 62, "family_name": 66, "street": 80, "postal_code": 34,
    "locality": 60, "phone": 70, "mobile": 70, "contact_email": 145,
    "entry": 56, "membership_type": 85, "status": 68, "effective_from": 60,
    "office_name": 115, "member_name": 125, "office_start": 66, "office_end": 78, "office_as_of": 66,
}
SHORT_HEADERS = {
    "member_number": "Mitglieds-Nr.", "membership_type": "Mitgliedschaft",
    "entry": "Eintritt", "effective_from": "Stichtag",
}
PDF_LOCK = Lock()


def _register_fonts():
    if BODY not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(BODY, str(FONT_DIR / "DejaVuSans.ttf")))
    if BOLD not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(BOLD, str(FONT_DIR / "DejaVuSans-Bold.ttf")))


def _literal(value, font):
    value = unicodedata.normalize("NFC", value)
    glyphs = pdfmetrics.getFont(font).face.charWidths
    if any(ord(char) not in glyphs for char in value if not char.isspace()):
        raise ValidationError("Ein PDF-Wert enthält nicht unterstützte Schriftzeichen. Bitte XLSX verwenden.")
    return value


def _wrap(value, width, font=BODY, size=SIZE):
    """Wrap even uninterrupted member IDs or mail addresses without truncation."""
    value = _literal(value, font)
    lines = []
    for paragraph in value.splitlines() or [""]:
        line = ""
        for word in paragraph.split():
            candidate = f"{line} {word}" if line else word
            if pdfmetrics.stringWidth(candidate, font, size) <= width:
                line = candidate
                continue
            if line:
                lines.append(line)
                line = ""
            for char in word:
                if line and pdfmetrics.stringWidth(line + char, font, size) > width:
                    lines.append(line)
                    line = ""
                line += char
        lines.append(line)
    return lines


def _geometry(columns):
    minimum = [WIDTHS[key] for key in columns]
    page_size = next(
        size for size in (A4, landscape(A4), landscape(A3))
        if sum(minimum) <= size[0] - 2 * MARGIN
    )
    available = page_size[0] - 2 * MARGIN
    scale = available / sum(minimum)
    return page_size, [width * scale for width in minimum]


def _cells(values, widths, font):
    return [_wrap(value, width - 2 * PAD, font) for value, width in zip(values, widths, strict=True)]


def _height(cells):
    return max(22, max(map(len, cells)) * LEADING + 2 * PAD)


def _table_row(pdf, cells, widths, top, *, heading=False, stripe=False):
    height = _height(cells)
    pdf.setFillColor(GREEN if heading else STRIPE if stripe else colors.white)
    pdf.rect(MARGIN, top - height, sum(widths), height, fill=1, stroke=0)
    pdf.setFont(BOLD if heading else BODY, SIZE)
    pdf.setFillColor(colors.white if heading else INK)
    x = MARGIN
    for lines, width in zip(cells, widths, strict=True):
        for index, line in enumerate(lines):
            pdf.drawString(x + PAD, top - PAD - SIZE - index * LEADING, line)
        x += width
    if not heading:
        pdf.setStrokeColor(LINE)
        pdf.setLineWidth(0.35)
        pdf.line(MARGIN, top - height, MARGIN + sum(widths), top - height)
    return top - height


def _page_header(pdf, page_size, club, meta, filters, title):
    width, height = page_size
    top = height - MARGIN
    pdf.setFillColor(GREEN)
    pdf.rect(MARGIN, top - 4, width - 2 * MARGIN, 4, fill=1, stroke=0)
    top -= 22
    pdf.setFont(BOLD, 11)
    for line in club:
        pdf.drawString(MARGIN, top, line)
        top -= 14
    pdf.setFont(BOLD, 22)
    pdf.drawString(MARGIN, top - 9, title)
    top -= 29
    pdf.setFont(BODY, SIZE)
    pdf.setFillColor(MUTED)
    for line in [*meta, *filters]:
        pdf.drawString(MARGIN, top, line)
        top -= LEADING
    return top - 8


def _page_footer(pdf, page_size, number, total):
    pdf.setStrokeColor(LINE)
    pdf.line(MARGIN, MARGIN + 15, page_size[0] - MARGIN, MARGIN + 15)
    pdf.setFont(BODY, 8)
    pdf.setFillColor(MUTED)
    pdf.drawString(MARGIN, MARGIN, "Vertraulich – nur für den berechtigten Vereinsgebrauch")
    pdf.drawRightString(page_size[0] - MARGIN, MARGIN, f"Seite {number} / {total}")


def _paginate(rows, available):
    pages = [[]]
    remaining = available
    for row in rows:
        height = _height(row)
        if height > available:
            raise ValidationError("Eine Tabellenzeile ist für das PDF zu groß. Bitte weniger Spalten wählen.")
        if height > remaining:
            pages.append([])
            remaining = available
        pages[-1].append(row)
        remaining -= height
    if len(pages) > MAX_PAGES:
        raise ValidationError("Der PDF-Export überschreitet 100 Seiten. Bitte die Auswahl eingrenzen.")
    return pages


def _document(columns, headers, rows, club_name, day, filter_label, *, title, count_label):
    _register_fonts()
    page_size, widths = _geometry(columns)
    available = page_size[0] - 2 * MARGIN
    club = _wrap(club_name, available, BOLD, 11)
    meta = _wrap(
        f"Stichtag: {day:%d.%m.%Y}   |   {len(rows)} {count_label}   |   Stammdaten aktuell",
        available,
    )
    filters = _wrap(filter_label, available)
    headings = _cells(
        [SHORT_HEADERS.get(key, label) for key, label in zip(columns, headers, strict=True)],
        widths, BOLD,
    )
    body = [_cells(row, widths, BODY) for row in rows]
    top = page_size[1] - MARGIN - 22 - 14 * len(club) - 29 - LEADING * (len(meta) + len(filters)) - 8
    pages = _paginate(body, top - _height(headings) - MARGIN - 24)
    buffer = io.BytesIO()
    pdf = Canvas(buffer, pagesize=page_size, pageCompression=1)
    pdf.setTitle(title)
    pdf.setAuthor(club_name)
    for number, page in enumerate(pages, 1):
        top = _page_header(pdf, page_size, club, meta, filters, title)
        top = _table_row(pdf, headings, widths, top, heading=True)
        for index, row in enumerate(page):
            top = _table_row(pdf, row, widths, top, stripe=index % 2 == 0)
        if not page:
            pdf.setFont(BODY, SIZE)
            pdf.setFillColor(MUTED)
            pdf.drawString(MARGIN + PAD, top - 18, "Keine Einträge gefunden.")
        _page_footer(pdf, page_size, number, len(pages))
        pdf.showPage()
    pdf.save()
    content = buffer.getvalue()
    if len(content) > MAX_BYTES:
        raise ValidationError("Der PDF-Export überschreitet 4 MiB. Bitte die Auswahl eingrenzen.")
    return content


def document(columns, headers, rows, club_name, day, filter_label, *,
             title="Mitgliederliste", count_label="Mitglieder"):
    # ReportLab's embedded TTFont state must not be shared by concurrent documents.
    with PDF_LOCK:
        return _document(
            columns, headers, rows, club_name, day, filter_label, title=title, count_label=count_label,
        )
