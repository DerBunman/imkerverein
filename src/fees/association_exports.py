"""CSV serialization helpers for association summaries and accountability exports."""
import csv
import io

from members import import_csv


def safe_cell(value):
    return import_csv.spreadsheet_safe_cell(str(value))


def _csv_cell(value):
    if isinstance(value, int):
        return str(value)
    return import_csv.spreadsheet_safe_cell("" if value is None else str(value))


def _breakdown_csv(campaign, data):
    header = [
        "Jahr", "Werteebene", "Empfaenger", "Tatsaechliche_Zahlungswege", "Beitragsgruppe",
        "Art", "Position", "Mitgliedspositionen", "Voelker", "Voelker_unbekannt",
        "Brutto_Cent", "Rueckverguetung_Cent", "Rueckverguetung_bekannt", "Abgefuehrt_Cent",
        "Offen_Cent", "Ueberzahlt_Cent", "Zahlungsstatus", "Verbandsrechnung_Cent",
        "Rechnungsabweichung_Cent",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(header)
    for row in data["breakdown"]:
        writer.writerow([_csv_cell(value) for value in [
            campaign.pk, "Position", row["recipient"], "", row["group"], row["required_label"],
            row["item_label"], row["members"], row["colonies"], row["colonies_unknown"],
            row["gross_cents"],
            row["rebate_cents"] if row["rebate_known"] else "unbekannt",
            "ja" if row["rebate_known"] else "nein",
            "", "", "", "", "", "",
        ]])
    for row in data["rows"]:
        writer.writerow([_csv_cell(value) for value in [
            campaign.pk, "Empfaenger", row["recipient"], row["payment_paths_label"], "",
            "Empfaengerabgleich", "Summe Empfaenger", "", "", "", row["billed_cents"],
            row["rebate_cents"] if row["rebate_known"] else "unbekannt",
            "ja" if row["rebate_known"] else "nein",
            row["remitted_cents"], row["open_cents"], row["overpaid_cents"],
            row["status_label"],
            row["invoice_cents"] if row["invoice_documented"] else "nicht dokumentiert",
            row["invoice_difference_cents"] if row["invoice_documented"] else "",
        ]])
    return buffer.getvalue().encode("utf-8-sig")


def _package_csv(campaign, package, since):
    header = [
        "Jahr", "Nachmeldung_seit", "Empfaenger", "Beitragsgruppe", "Art", "Position",
        "Neue_Positionen", "Korrekturpositionen", "Voelker_Delta", "Betrag_Delta_Cent",
        "Rueckverguetung_Cent", "Rueckverguetung_bekannt",
    ]
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(header)
    for row in package["rows"]:
        writer.writerow([_csv_cell(value) for value in [
            campaign.pk, since.isoformat(), row["recipient"], row["group"],
            row["required_label"], row["item_label"], row["new_positions"],
            row["correction_positions"],
            row["colony_delta"] if row["colony_known"] else "unbekannt",
            row["delta_cents"],
            row["rebate_cents"] if row["rebate_known"] else "unbekannt",
            "ja" if row["rebate_known"] else "nein",
        ]])
    return buffer.getvalue().encode("utf-8-sig")
