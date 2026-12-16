# Jahresbeiträge und Verbandsabgaben (L-15)
Entwurf, MVP. Keine automatische Aktivierung.

## Beitragskatalog
Berechtigte Benutzer können beliebig viele Beitragsposten anlegen und deaktivieren; Name, Empfänger, Zweck, jährlicher Fixbetrag und/oder Betrag je Bienenvolk, Beitragsgruppe, Pflicht/Option, Gültigkeit, Quelle/Beschluss. Betrag exakt in Cent. Tarifänderungen für ein neues Beitragsjahr als Entwurf aus Vorjahr kopieren. Historische Versionen unveränderlich. Keine Hartcodierung von Beträgen oder Empfängern im Berechnungsalgorithmus.

## Standardtarife
Maschinenlesbarer Entwurf: data/fee-defaults-2027.json. Ortsvereinsbeitrag aktuell **12 EUR/Jahr** laut Projektauftraggeber am 14.12.2026 (5 EUR gemäß historischer Ordnung ab 2020; Erhöhungsdatum unbekannt). 12 EUR als Entwurf für ordentlich/passiv; Ehrenmitglieder sind laut Projektauftraggeber vom Ortsvereinsbeitrag befreit (0 EUR, nicht unbekannt). Aktuelle Beschlussgrundlage und passiven Tarif bestätigen. Keine rückwirkende Fortschreibung. Quelle historische Ordnung: https://drive.google.com/file/d/1II5z9dWY_-blXtvYv1uLO4GZfFaRJMPg/view.

IVR-Tarife aus offizieller 2026-Ordnung, für 2027 laut Eschweiler Bienenfreunde unverändert; aktuelle offizielle 2027-Fassung und Stichtage vor Freigabe verifizieren.
- https://www.bzv-siegburg.de/wp-content/uploads/2025/10/Richtlinien-fuer-Beitraege-und-Beitragsordnung-2026_IVR2304.pdf
- https://eschweiler-bienenfreunde.de/jahresbeitrag-2025-26-27.html

Vollmitglied: IVR 27,50 EUR, DIB 3,58 EUR, Rechtsschutz 2,20 EUR, IGV 1,50 EUR je Volk, DIB-Werbung 0,26 EUR je Volk. Enthaltene Kreisrückvergütung 2,10 EUR nicht nochmals belasten. Separater Kreisbeitrag nur bei tatsächlichem Beschluss, Standard deaktiviert/unbekannt. Optionale IGV-Zusätze und Ergänzungsversicherungen als auswählbare Tarife, keine automatische Buchung. Verbandsgruppen und örtliche Mitgliedschaft unabhängig; Voraussetzungen, Anträge und Nachweise konfigurierbar. Fördermitgliedschaft nicht mit passiver IVR-Mitgliedschaft verwechseln.

## Jahresprozess
1. Beitragsjahr öffnen, Vorjahr kopieren, Tarife und Stichtag/Fälligkeit/Nachmeldefrist prüfen und freigeben. Pflichtbetrag unbekannt blockiert Freigabe. Freigabe mit Beschluss/Quelle/Autor.
2. Mitgliederbestand und Verbandsgruppe am relevanten Stichtag sowie passende Völkerrevision ermitteln. Fehlend != null Völker (explizite 0). Fehlende Pflichtmeldungen blockieren betroffene Abrechnung; Erinnerung und Fehlerliste.
3. Pro Mitglied Vorschau mit Positionen, Empfänger, Fixbetrag + Anzahl Völker * Völkersatz, optionalen Optionen und Summe. Beispiel Vollmitglied 10 Völker: 12 + 33,28 + 10 * 1,76 = 62,88 EUR, ohne zusätzliche Kreisabgabe oder Zusatzversicherung.
4. Berechtigte Person prüft und erzeugt genau eine Basisabrechnung je Mitglied/Jahr; Positionen, Tarifversion, Gruppe und Völkerrevision werden unveränderlich gespeichert. Fälligkeit, Forderung, eindeutige Zahlungsreferenz und Benachrichtigung.
5. Nachmeldungen/Korrekturen, unterjähriger Eintritt/Austritt, Befreiungen oder Sonderfälle nach bestätigter Regel als nachvollziehbare separate Anpassungen. Keine automatischen negativen Beträge oder Erstattungen ohne Prüfung. Kein Überschreiben bereits freigegebener Abrechnungen.
6. Mitglied sieht eigene Jahresabrechnung, Zahlungen und Restbetrag; gemeinsame Zahlungsverwaltung für Überweisung, Bar und nach Freigabe PayPal. Einzug per SEPA später separat.
7. Kassierer sieht offene Forderungen, Zahlungen und Abgaben nach Empfänger und Gruppe, inklusive Kreisrückvergütung, Nachmeldungen und Export. Vereinsinterne Einnahmen vs. Weiterleitung an Verband/Versicherung separat; keine automatische externe Zahlung.

## Rechte
fees.catalog.manage, fees.schedule.approve, fees.assessments.generate, fees.assessments.adjust, fees.read_all, fees.export, fees.remittances.manage; bestehende payments.* für Zahlungen. Eigene Abrechnung für Mitglied. Rechte einzeln oder über frei pflegbare Rollen; Vorstandstitel allein verleiht keine Rechte. Protokollierung sämtlicher Freigaben und Korrekturen. Kritische Änderungen optional Vier-Augen-Freigabe nach Vereinsentscheidung.

## Offene Fachfragen
Datum/Beschluss der 12-EUR-Erhöhung, weitere Regeln für Ehrenmitglieder und ggf. Sondertarife, exakte Verbandsgruppen und 2027-Ordnung, separate Kreisabgabe, unterjähriger Eintritt, Nachmelde- und Fälligkeitsfristen, Zahlungs-/Buchführungsprozess. Historische 2020-Ordnung nennt vollen Jahresbeitrag bei unterjährigem Ein-/Austritt und 30 Tage nach Aufnahme für Neumitglieder; Aktualität prüfen.

## Typbasierte Beitragsregeln
Mitgliedschaftstypen sind administrierbar und versioniert; local_fee_exempt für Ehrenmitglieder initial true, für ordentlich/passiv false. Die Befreiung gilt ausschließlich für LOCAL_CLUB; IVR, DIB, Versicherungen und andere Abgaben werden unabhängig nach bestätigter Verbandsgruppe und Tarif berechnet. Bei Befreiung explizite 0-Cent-Position mit Grund und Typversion ausweisen. Typregeln und Jahrestarife müssen konsistent sein; widersprüchliche Konfiguration blockiert Freigabe. Neue Typen können mit eigenen Tarifen und Flags konfiguriert werden. Unbekannte Pflichtregeln blockieren betroffene Abrechnung. Historie bleibt unverändert; keine pauschale DIB-/IVR-Befreiung aus Ortsvereins-Ehrenstatus.

## Abhängigkeit und offene Fälle
#94 setzt #61 voraus (gemeinsame Forderungs-/Zahlungsbasis v0.3). Sondertarife, Erlass, unterjähriger Eintritt, Überzahlungen und fehlende Meldungen nach BUSINESS_RULES.md B02–B04/B09; ohne bestätigte Pflichtregel keine verbindliche Abrechnung. Kein zweites Ledger; Korrekturen, Guthaben und Abgaben getrennt.

Nur die verbleibenden Fragen B01–B04/B09 werden anhand des Demo-Stands mit dem zuständigen Organ geklärt. Entwurfstarife und synthetische Abrechnungen beider Ehrenstatus-Varianten sind vorher ausdrücklich zulässig; keine verbindliche Forderung, keine automatische doppelte Befreiung und kein Produktivtarif ohne beschlossene Policy und Freigabe.

Satzung 17.03.2019 (§1, §3, §6, §7): Geschäftsjahr Kalenderjahr, Ortsbeitrag durch Mitgliederversammlung, Ehrenbefreiung nur Ortsverein, regulärer Austritt zum Jahresende bei drei Monaten Frist; keine anteilige Rückerstattung bei unterjährigem Erlöschen, fälliger Beitrag und offene Verpflichtungen bleiben. Beitragsrückstand lässt Mitgliedsrechte ruhen, nicht Mitgliedschaft automatisch erlöschen; genaue operative Folgen siehe B03. Historische Beitragsordnung zum unterjährigen Eintritt bleibt hinsichtlich aktueller Gültigkeit ungeklärt.

#92 Implementierung: Migrationen fees.0001/0002 legen Katalog, Gruppen, Jahresversionen, Tarifpositionen, historisierbare Gruppenzuordnung und Audit an. 2027 Version 1 bleibt Entwurf mit unbekannten Fristen, unbekanntem Fördergruppentarif und dokumentierten Quellen. Die 5 EUR sind ausschließlich historischer Hinweis; die Kreisrückvergütung wird nicht als eigene Forderungsposition erzeugt. Zusatzversicherungen sind als deaktivierte, noch keiner Gruppe zugewiesene Tarifvorlagen erfasst. Eine spätere Auswahl darf nur je bestätigter Gruppe und höchstens eine Variante je Optionsgruppe enthalten. Für ausdrücklich mit 0 Cent je Volk bestätigte Tarife ist keine Völkerzahl erforderlich; ein positiver Völkersatz braucht eine tatsächliche Meldung. Keine Freigabe oder Forderung aus der Vorschau. Die historische Ehrenauszeichnungsvariante B01 bleibt separat zu bestätigen; die Typbefreiung wird nicht auf externe Abgaben übertragen.

#93 erster Implementierungsschritt: atomare lokale Jahresfreigabe (fees.approval), erneute Validierung unter Schreibsperre, getrennte Berechtigungen, unveränderliche freigegebene Versionen, Audit mit Autor, Beschluss, Quelle, Daten und Grund. Keine Forderungserzeugung. Lokale Tests und Portalabnahme ausstehend.

#93 Portal: Vereinsverwaltung / Beitragsverwaltung; Jahresversionen (anlegen, kopieren, Rahmendaten, Tarifpositionen, Vorschau, Freigabe), Katalog (Empfänger, Gruppen, Arten), Euro-Eingabe mit exakten Cent und expliziter Unterscheidung leer/0. Gemeinsame Tabellen, Status, Pagination und Audit; freigegebene Versionen nur lesbar. Dropdowns der Katalogpflege zeigen maximal 1000 aktive Einträge je Kategorie plus den bestehenden ausgewählten Eintrag; bei größerem Katalog ist eine Suchauswahl nachzurüsten. Keine Echtbetriebsfreigabe. Lokale Abnahme ausstehend.

## Auftraggeberentscheidung 16.12.2026 – Beitragsmatrix statt Verbandsgruppenverwaltung
Für neue und noch nicht freigegebene Jahrestarife sind ausschließlich die vorhandenen konfigurierbaren Mitgliedschaftstypen die operative Beitragsdimension. Beitragsarten als Zeilen, Typen als Spalten, Jahres-/Völkerbetrag direkt editierbar, optionale Beiträge je Typ aktivierbar; keine zweite Stammdatenverwaltung. Bestehende Verbandsgruppen und zugehörige Positionen bleiben als historische Referenz erhalten, werden nicht in neue Berechnungen einbezogen und sind nicht mehr administrierbar im Portal. Bereits freigegebene Versionen behalten ihre bisherige Semantik. Die bisherige FULL-Vorlage wird ausschließlich für den unveränderten 2027-Seed als ausdrücklich vorläufiger Vorschlag für ordentlich übernommen; passive und Ehren-Verbandsbeträge bleiben offen. Bestehende Typwerte und individuell gepflegte Quellen bleiben erhalten. Abweichende externe Sondertarife sind mit dem Vorstand zu klären, nicht automatisch aus dem Ortsvereinstyp ableiten. #94 muss die neue Typmatrix verwenden, keine implizite Verbandsgruppenzuordnung. Migration 0003 ist wegen Bestandserhalt vorwärtsgerichtet; kein destruktiver Downgrade.
