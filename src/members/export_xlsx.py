"""Minimal write-only OOXML workbook: fixed package, inline text cells, no formulas."""
import io
import re
from html import escape
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from django.core.exceptions import ValidationError

SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
EXCEL_ESCAPE = re.compile(r"_(?=x[0-9a-fA-F]{4}_)")


def _text(value):
    if INVALID_XML.search(value):
        raise ValidationError("Ein Exportwert enthält unzulässige Steuerzeichen.")
    # Literal Excel escape sequences must not be interpreted when opening the file.
    return escape(EXCEL_ESCAPE.sub("_x005F_", value), quote=False).replace("\r", "&#13;")


def _column_name(index):
    name = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _row_xml(number, values):
    cells = "".join(
        f'<c r="{_column_name(index)}{number}" t="inlineStr"><is>'
        f'<t xml:space="preserve">{_text(value)}</t></is></c>'
        for index, value in enumerate(values, 1)
    )
    return f'<row r="{number}">{cells}</row>'


def workbook(headers, rows, sheet_name="Mitglieder"):
    """Produce a bounded workbook from the already authorized export projection."""
    safe_sheet = re.sub(r"[\[\]:*?/\\]", "_", (sheet_name or "Export").strip())[:31] or "Export"
    end = _column_name(len(headers))
    columns = "".join(
        f'<col min="{i}" max="{i}" width="{min(40, max(14, len(label) + 4))}" customWidth="1"/>'
        for i, label in enumerate(headers, 1)
    )
    sheet = (
        f'<worksheet xmlns="{SHEET_NS}"><sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        f'</sheetView></sheetViews><cols>{columns}</cols><sheetData>'
        + _row_xml(1, headers)
        + "".join(_row_xml(i, row) for i, row in enumerate(rows, 2))
        + f'</sheetData><autoFilter ref="A1:{end}{len(rows) + 1}"/></worksheet>'
    )
    parts = {
        "[Content_Types].xml": (
            f'<Types xmlns="{CONTENT_NS}"><Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": (
            f'<Relationships xmlns="{PACKAGE_NS}"><Relationship Id="rId1" '
            f'Type="{REL_NS}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            f'<workbook xmlns="{SHEET_NS}" xmlns:r="{REL_NS}"><bookViews><workbookView/></bookViews><sheets>'
            f'<sheet name="{escape(safe_sheet, quote=True)}" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{PACKAGE_NS}"><Relationship Id="rId1" '
            f'Type="{REL_NS}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
        ),
        "xl/worksheets/sheet1.xml": sheet,
    }
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for path, xml in parts.items():
            info = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + xml)
    return buffer.getvalue()
