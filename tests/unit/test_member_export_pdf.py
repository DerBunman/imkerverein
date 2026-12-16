import re
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from reportlab.lib.pagesizes import A3, A4, landscape

from members import export_pdf, import_csv
from website.pdf_validation import validate_pdf


def test_pdf_geometry_uses_readable_page_size():
    assert export_pdf._geometry(["given_names", "family_name"])[0] == A4
    assert export_pdf._geometry(list(import_csv.CONTACT_FIELDS))[0] == landscape(A4)
    default = ["member_number", *import_csv.CONTACT_FIELDS, "entry"]
    assert export_pdf._geometry(default)[0] == landscape(A4)
    assert export_pdf._geometry([key for key, _, _ in import_csv.COLUMNS])[0] == landscape(A3)


def test_pdf_literal_wrap():
    export_pdf._register_fonts()
    value = "Änne & <Biene> " + "x" * 150
    lines = export_pdf._wrap(value, 65)
    assert "".join(lines).replace(" ", "") == value.replace(" ", "")
    assert all(export_pdf.pdfmetrics.stringWidth(line, export_pdf.BODY, export_pdf.SIZE) <= 65 for line in lines)
    with pytest.raises(ValidationError, match="Schriftzeichen"):
        export_pdf._wrap("中文", 65)


def test_pdf_export_is_static_and_multipage():
    columns = ["member_number", "given_names", "family_name", "contact_email"]
    headers = [import_csv.LABELS[key] for key in columns]
    rows = [[f"IV-{i:04}", "Änne & <Biene>", "Muster", f"demo-{i}@example.invalid"] for i in range(75)]
    content = export_pdf.document(
        columns, headers, rows, "Imkerverein Brohltal", date(2026, 12, 16), "Alle berechtigten Mitglieder",
    )
    assert len(re.findall(rb"/Type\s*/Page\b", content)) > 1
    upload = SimpleUploadedFile("mitglieder.pdf", content, content_type="application/pdf")
    assert validate_pdf(upload) == content
