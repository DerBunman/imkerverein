# Fachregeln und offene Vereinsentscheidungen

Verbindlicher Ablageort für fachliche Regeln; technische Invarianten in DATA_MODEL.md. Keine offene Regel aus Namen, Seeds oder Testdaten ableiten. Beschlüsse mit Datum, Gültigkeit, Quelle und Verantwortlichem dokumentieren; Vorstand/autorisiertes Vereinsorgan entscheidet. Ein unbekannter Pflichtwert blockiert die betroffene Freigabe, nicht unabhängige synthetische Entwicklung.

| ID | Entscheidung / Regel | Status | Spätestens |
|---|---|---|---|
| B01 | Ehrenmitgliedschaft eigenständiger Typ oder zusätzliche Auszeichnung; Verhältnis zu ordentlicher/passiver Mitgliedschaft | offen | vor Schemaentscheidung und Migration #36/#89; Nachweis in #16/#18 |
| B02 | Ortsvereinsbeitrag aktuell 12 EUR; Ehrenmitglieder davon befreit; externe Abgaben unabhängig | Auftraggeber bestätigt, Beschluss/Wirksamkeit und passiver Tarif offen | #92/#94, G2/G3 |
| B03 | Stimmrecht, Völkermeldung, Bestell-/Ausleihberechtigung, Verbandsgruppe je Typ | offen, nicht automatisch true | #89/#39 |
| B04 | Stichtage, Tarife 2027, Ein-/Austritt, Sondertarife, Nachmeldungen und Abgaben | offen | #92–96, G3 |
| B05 | Verbindlichkeit, Storno, Staffelpreise, Zahlung, Fehlmengen/Nichtabholung, Erstattung/Gebühren | offen | #53–65, G3 |
| B06 | Leihfristen, Verlängerung, Defekt/Verlust, Folge-Reservierungen, Entschädigung | offen | #78/#87 |
| B07 | Aufnahme, Minderjährige soweit relevant, Vertreter/Amtswechsel, Wiedereintritt, verstorbene Mitglieder, Altbelegzugriff | offen | #36–40, G2 |
| B08 | Einwilligungen, Aufbewahrung, Veröffentlichung, Auftragsverarbeitung, Rechte an Inhalten | offen | #71/#74, G1/G2 |
| B09 | Geschäftskonto, Kassenführung, Guthaben/Überzahlung, Forderungserlass, Vier-Augen-Regeln, SEPA separat | offen | #61/#62/#95, G3 |

## Bestätigte Invarianten
Mitgliedschaft, Status, Amt, Konto, öffentliche Einwilligung und Rechte unabhängig. Offline-Mitglieder sind bei Aufnahme, Beiträgen, Völkermeldung, Bestellung, Abholung, Zahlungen, Ausleihe und Veranstaltungsanmeldung durch ausdrücklich Berechtigte gleichwertig bearbeitbar; keine fiktiven Konten. Historien und IDs bleiben erhalten; Wiederaufnahme verknüpft bestehendes Mitglied nach geprüfter Identität. Keine automatische Löschung offener Forderungen beim Austritt.

Typen, Tarife, Fristen, fachliche Flags und Vereinsämter administrierbar, versioniert und auditierbar. Der feste technische Permission-Katalog und Sicherheitsinvarianten bleiben im Code. Details zu Beiträgen in MEMBERSHIP_FEES.md, zu Bestellungen in PAYMENT_FLOW.md. Unbestätigte Sonderfälle nur als Entwurf, keine produktiven automatischen Entscheidungen.
