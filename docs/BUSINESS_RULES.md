# Fachregeln und offene Vereinsentscheidungen

Verbindlicher Ablageort für fachliche Regeln; technische Invarianten in DATA_MODEL.md. Keine offene Regel aus Namen, Seeds oder Testdaten ableiten. Beschlüsse mit Datum, Gültigkeit, Quelle und Verantwortlichem dokumentieren; Vorstand/autorisiertes Vereinsorgan entscheidet. Ein unbekannter Pflichtwert blockiert die betroffene verbindliche fachliche Freigabe, nicht die synthetische Implementierung oder Demonstration des Moduls. Auftraggeberentscheidung: B01–B09 gemeinsam mit dem Vorstand erst anhand eines weitgehend implementierten, lokal vorführbaren Standes klären (v0.9, vor Freigaben). Keine vorweggenommenen Beschlüsse.

| ID | Entscheidung / Regel | Status | Spätestens |
|---|---|---|---|
| B01 | Ehrenmitgliedschaft eigenständiger Typ oder zusätzliche Auszeichnung; Verhältnis zu ordentlicher/passiver Mitgliedschaft | offen | Vorstandsrunde v0.9; #36/#89 vorbereiten, endgültige Policy/Produktivmigration erst danach |
| B02 | Ortsvereinsbeitrag aktuell 12 EUR; Ehrenmitglieder davon befreit; externe Abgaben unabhängig | Auftraggeber bestätigt, Beschluss/Wirksamkeit und passiver Tarif offen | #92/#94, G2/G3 |
| B03 | Stimmrecht, Völkermeldung, Bestell-/Ausleihberechtigung, Verbandsgruppe je Typ | offen, nicht automatisch true | #89/#39 vor fachlicher Aktivierung, v0.9 |
| B04 | Stichtage, Tarife 2027, Ein-/Austritt, Sondertarife, Nachmeldungen und Abgaben | offen | #92–96, G3 |
| B05 | Verbindlichkeit, Storno, Staffelpreise, Zahlung, Fehlmengen/Nichtabholung, Erstattung/Gebühren | offen | #53–65 vor verbindlicher Aktivierung, G3 |
| B06 | Leihfristen, Verlängerung, Defekt/Verlust, Folge-Reservierungen, Entschädigung | offen | #78/#87 vor fachlicher Aktivierung, v0.9 |
| B07 | Aufnahme, Minderjährige soweit relevant, Vertreter/Amtswechsel, Wiedereintritt, verstorbene Mitglieder, Altbelegzugriff | offen | #36–40, G2 |
| B08 | Einwilligungen, Aufbewahrung, Veröffentlichung, Auftragsverarbeitung, Rechte an Inhalten | offen | #71/#74, G1/G2 |
| B09 | Geschäftskonto, Kassenführung, Guthaben/Überzahlung, Forderungserlass, Vier-Augen-Regeln, SEPA separat | offen | #61/#62/#95, G3 |

## Bestätigte Invarianten
Mitgliedschaft, Status, Amt, Konto, öffentliche Einwilligung und Rechte unabhängig. Offline-Mitglieder sind bei Aufnahme, Beiträgen, Völkermeldung, Bestellung, Abholung, Zahlungen, Ausleihe und Veranstaltungsanmeldung durch ausdrücklich Berechtigte gleichwertig bearbeitbar; keine fiktiven Konten. Historien und IDs bleiben erhalten; Wiederaufnahme verknüpft bestehendes Mitglied nach geprüfter Identität. Keine automatische Löschung offener Forderungen beim Austritt.

Typen, Tarife, Fristen, fachliche Flags und Vereinsämter administrierbar, versioniert und auditierbar. Der feste technische Permission-Katalog und Sicherheitsinvarianten bleiben im Code. Details zu Beiträgen in MEMBERSHIP_FEES.md, zu Bestellungen in PAYMENT_FLOW.md. Unbestätigte Sonderfälle nur als Entwurf, keine produktiven automatischen Entscheidungen.

## Vorstandsvorführung und Entscheidungsrunde (v0.9)
- #16/#18 erfassen offene Fragen und Optionen früh, ohne fachliche Entscheidung als Voraussetzung der Implementierung. #36/#89 unterstützen B01 in einem reversiblen, versionierten Modell: Mitgliedschaftstyp und separate effektive Auszeichnung sind technisch unterscheidbar; beide zulässigen Varianten mit synthetischen Testfällen demonstrieren, keine produktive Wahl/automatische Umstellung. Bei fehlender eindeutiger Regel bleibt der echte fachliche Vorgang gesperrt.
- Module verwenden lokal ausdrücklich markierte Demo-Tarife, Demo-Flags, Testfristen und simulierte Zahlungen; keine Fake-Beschlüsse, keine echte Beitragserhebung, Veröffentlichungsfreigabe, Mitgliederdaten oder Zahlungen. Offene Werte als UNCONFIRMED/Draft anzeigen; reale Policy deny-by-default. Demo-Overrides strikt auf isolierte lokale synthetische Umgebung beschränken, niemals produktive Defaults oder Sicherheitsbypass.
- Vorführung nach wesentlicher Integration v0.6/v0.9: öffentliche Website, Mitgliederportal, Verwaltung, Beiträge, Geräte, Bestellungen, Zahlungs-/Kassenablauf. Für jede offene B-ID: konkrete UI/Prozessdemo, Optionen, Auswirkungen auf Mitglieder/Finanzen/Rechte, Empfehlung ausdrücklich unverbindlich, Rückfrage, zuständige Entscheider und Nachweis. Liste und Entscheidungsstand in #16/#18 bzw. Master #1 pflegen; keine separate neue Epic.
- Nach Vorstandsbeschluss genehmigte Konfiguration/Policy-Version, erforderliche kompatible Migrationen und fachliche Regressionstests umsetzen. Änderungen, die nicht mit Konfiguration darstellbar sind, explizit dokumentieren und separat reviewen; G1/G2/G3/G4 und G5a bleiben verbindlich. Keine produktive Freigabe durch Demo oder geschlossene Entwicklungsissues.
