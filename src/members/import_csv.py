"""Bounded CSV input and shared member CSV column contract."""
import base64
import binascii
import csv
import io
import re
from datetime import date

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.validators import validate_email

MAX_BYTES = 256 * 1024
MAX_PAYLOAD = 4 * ((MAX_BYTES + 2) // 3)
MAX_ROWS = 500
MAX_COLUMNS = 32
MACHINE_MARKER = "imkerverein_csv_v1"
FORMULA_PREFIXES = ("=", "+", "-", "@", "＝", "＋", "－", "＠")

# Stable machine keys, German template labels and accepted legacy headings.
COLUMNS = (
    ("member_number", "Mitgliedsnummer", ("mitgliedsnummer", "member_number")),
    ("legacy_reference", "Nr.", ("nr", "nr.", "legacy_reference")),
    ("salutation", "Anrede", ("anrede", "salutation")),
    ("given_names", "Vorname", ("vorname", "vornamen", "given_names")),
    ("family_name", "Name", ("name", "nachname", "family_name")),
    ("street", "Straße", ("straße", "strasse", "street")),
    ("postal_code", "PLZ", ("plz", "postal_code")),
    ("locality", "Ort", ("ort", "wohnort", "locality")),
    ("phone", "Telefon", ("telefon", "festnetz", "phone")),
    ("mobile", "Handy", ("handy", "mobil", "mobile")),
    ("contact_email", "E-Mail", ("e-mail", "email", "contact_email")),
    ("entry", "Mitglied seit", ("mitglied seit", "eintritt", "entry")),
    ("membership_type", "Mitgliedschaftstyp", ("mitgliedschaftstyp", "mitgliedschaftsart", "membership_type")),
    ("status", "Status", ("status",)),
    ("effective_from", "Gültig ab", ("gültig ab", "effective_from")),
)
MAX_LENGTH = {
    "member_number": 40, "legacy_reference": 100, "salutation": 80,
    "given_names": 150, "family_name": 150, "street": 200, "postal_code": 20,
    "locality": 160, "phone": 80, "mobile": 80, "contact_email": 254,
    "entry": 10, "membership_type": 120, "status": 32, "effective_from": 10,
}
CONTACT_FIELDS = (
    "salutation", "given_names", "family_name", "street", "postal_code",
    "locality", "phone", "mobile", "contact_email",
)
LABELS = {key: label for key, label, _ in COLUMNS}
LABELS.update(first_entry_year="Eintrittsjahr", first_entry_date="Eintrittsdatum")
REQUIRED = {"given_names", "family_name"}


def normalize_header(value):
    return value.strip().casefold()


def preview_payload(upload):
    """Carry the bounded file only in the no-store confirmation page."""
    upload.seek(0)
    raw = upload.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValidationError("Die CSV darf maximal 256 KiB groß sein.")
    upload.seek(0)
    return base64.b64encode(raw).decode("ascii")


def restore_upload(payload):
    if not payload or len(payload) > MAX_PAYLOAD:
        raise ValidationError("Vorschau fehlt oder ist zu groß. Bitte neu prüfen.")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValidationError("Vorschaudaten ungültig. Bitte neu prüfen.") from error
    if not raw or len(raw) > MAX_BYTES:
        raise ValidationError("Vorschaudaten ungültig. Bitte neu prüfen.")
    return SimpleUploadedFile("preview.csv", raw, content_type="text/csv")


def _read_headers(reader):
    headers = [value.strip() for value in next(reader)]
    if (not headers or len(headers) > MAX_COLUMNS or any(not h or len(h) > 120 for h in headers)
            or len({normalize_header(h) for h in headers}) != len(headers)):
        raise ValidationError("CSV-Kopfzeile ungültig oder Spalten mehrfach vorhanden.")
    return headers


def _read_rows(reader, headers):
    rows = []
    for number, row in enumerate(reader, start=2):
        if number > MAX_ROWS + 1:
            raise ValidationError("Maximal 500 Datenzeilen pro Import.")
        if not any(value.strip() for value in row):
            continue
        if len(row) != len(headers):
            raise ValidationError(f"Zeile {number}: Anzahl der Spalten stimmt nicht.")
        rows.append((number, row))
    if not rows:
        raise ValidationError("Die CSV enthält keine Datenzeilen.")
    return rows


def spreadsheet_safe_cell(value):
    """Quote formula prefixes and escape original apostrophes reversibly."""
    if value.startswith(("'", "\t", "\r", "\n")) or value.lstrip().startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def _decode_machine_rows(headers, rows):
    if headers[-1] != MACHINE_MARKER:
        return headers, rows
    decoded = []
    for number, row in rows:
        if row[-1] != "1":
            raise ValidationError(f"Zeile {number}: Ungültige Exportformat-Kennung.")
        values = [
            cell[1:] if cell.startswith("'") and spreadsheet_safe_cell(cell[1:]) == cell else cell
            for cell in row[:-1]
        ]
        decoded.append((number, values))
    return headers[:-1], decoded


def read_csv(upload, delimiter):
    if upload.size > MAX_BYTES:
        raise ValidationError("Die CSV darf maximal 256 KiB groß sein.")
    try:
        raw = upload.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValidationError("Die CSV darf maximal 256 KiB groß sein.")
        text = raw.decode("utf-8-sig")
        if "\x00" in text:
            raise ValidationError("CSV enthält unzulässige Steuerzeichen.")
        if delimiter == "auto":
            first = text.partition("\n")[0]
            delimiter = ";" if first.count(";") >= first.count(",") else ","
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        headers = _read_headers(reader)
        rows = _read_rows(reader, headers)
        headers, rows = _decode_machine_rows(headers, rows)
        return headers, rows, delimiter
    except (UnicodeError, csv.Error, StopIteration) as error:
        raise ValidationError("CSV kann nicht gelesen werden. Bitte UTF-8 und gültiges CSV verwenden.") from error


def resolve_mapping(headers, overrides):
    lookup = {normalize_header(header): i for i, header in enumerate(headers)}
    mapping = {}
    for key, label, aliases in COLUMNS:
        override = overrides.get(key, "").strip()
        if override == "-":
            continue
        if override:
            index = lookup.get(normalize_header(override))
            if index is None:
                raise ValidationError(f"Spalte für {label} nicht gefunden.")
        else:
            matches = [lookup[name] for name in aliases if name in lookup]
            if len(matches) > 1:
                raise ValidationError(f"Mehrere mögliche Spalten für {label}. Bitte zuordnen.")
            index = matches[0] if matches else None
        if index is not None:
            mapping[key] = index
    if not mapping.keys() >= REQUIRED:
        raise ValidationError("Vorname und Name müssen zugeordnet sein.")
    if len(set(mapping.values())) != len(mapping):
        raise ValidationError("Eine CSV-Spalte darf nur einmal zugeordnet sein.")
    return mapping


def parse_date(value):
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value):
        day, month, year = map(int, value.split("."))
        return date(year, month, day)
    raise ValueError


def _normalize_email(data):
    if data.get("contact_email"):
        try:
            validate_email(data["contact_email"])
        except ValidationError as error:
            raise ValidationError("E-Mail-Adresse ungültig.") from error
        data["contact_email"] = data["contact_email"].lower()


def _normalize_entry(data):
    if "entry" in data:
        value = data.pop("entry")
        try:
            if not value:
                year, exact = None, None
            elif re.fullmatch(r"\d{4}", value):
                year, exact = int(value), None
                if not 1 <= year <= 9999:
                    raise ValueError
            else:
                exact = parse_date(value)
                year = exact.year
        except ValueError as error:
            raise ValidationError("Eintritt bitte als Jahr, TT.MM.JJJJ oder JJJJ-MM-TT angeben.") from error
        data.update(first_entry_year=year, first_entry_date=exact)


def normalize_row(row, mapping):
    data = {}
    for key, index in mapping.items():
        value = row[index].strip()
        if len(value) > MAX_LENGTH[key] or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValidationError(f"{LABELS[key]}: Wert zu lang oder unzulässige Steuerzeichen.")
        # No formula-like strings. International phone numbers remain valid.
        if value.startswith(FORMULA_PREFIXES) and not (
            key in {"phone", "mobile"} and re.fullmatch(r"\+[\d ()/.-]+", value)
        ):
            raise ValidationError(f"{LABELS[key]}: Formelausdruck nicht zulässig.")
        data[key] = value
    if any(not data.get(key) for key in REQUIRED):
        raise ValidationError("Vorname und Name sind Pflichtfelder.")
    _normalize_email(data)
    _normalize_entry(data)
    if data.get("effective_from"):
        try:
            data["effective_from"] = parse_date(data["effective_from"])
        except ValueError as error:
            raise ValidationError("Gültig ab: vollständiges Datum erforderlich.") from error
    else:
        data["effective_from"] = None
    return data


def template_csv():
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([label for _, label, _ in COLUMNS])
    return "\ufeff" + buffer.getvalue()
