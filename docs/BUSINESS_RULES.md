# Fachregeln und offene Vereinsentscheidungen

**Gültigkeit und Pflege:** Verbindliche Referenz für fachliche Regeln und offene Vereinsentscheidungen; technische Invarianten stehen in
[`DATA_MODEL.md`](DATA_MODEL.md), die Umsetzung in [`MODULE_CONTRACTS.md`](MODULE_CONTRACTS.md). Datierte Abschnitte (Satzung, Auftraggeberfestlegungen,
Owner-Präzisierungen) gelten in der angegebenen Reihenfolge; historische Umsetzungsannahmen sind in den [Historienanhang](../CHANGELOG.md#historische-nachweise)
verlagert. Pflege: fachliche Leitung/Owner; Änderungen nur mit dokumentierter Quelle, Datum und Zuständigkeit.

Verbindlicher Ablageort für fachliche Regeln; technische Invarianten in DATA_MODEL.md. Quellenstand: Satzung des Imkervereins Brohltal, beschlossen am
17.03.2019 in Niederzissen (§17), vom Auftraggeber am 15.12.2026 bereitgestellt; fortgeltende Fassung vor Produktivfreigabe verifizieren. Satzungsvorgaben sind
keine neu zu beschließenden Optionen. Auftraggeberfestlegungen sind als solche gekennzeichnet, keine behaupteten Vorstandsbeschlüsse. Unbekannte Pflichtwerte
blockieren betroffene fachliche Freigaben, nicht synthetische Entwicklung. Beschlüsse mit Datum, Gültigkeit, Quelle und zuständigem Organ dokumentieren. Nur
Restfragen B01–B09 gehen in die Vorstandsdemo v0.9; G1–G5 bleiben verbindlich.

| ID | Bereits belegt / festgelegt | Verbleibende Fragen | Zuständigkeit / Meilenstein |
|---|---|---|---|
| B01 | §3: ordentlich (Völker halten oder beabsichtigen), fördernd/passiv (ohne eigene Völker), natürliche und juristische Personen; Ehrenmitglied auf Vorstandsvorschlag durch Hauptversammlung (§10), vom Ortsvereinsbeitrag befreit. Owner-Präzisierung 26.12.2026: rein lokale Vereins-Ehrenmitgliedschaft, kein IVR-/DIB-Ehrenstatus; aktiv mit Bienen (`HONORARY`) oder passiv ohne Bienen (`HONORARY_NO_BEES`). Auftraggeberfestlegung 26.12.2026: bleibt eigener Typ wie umgesetzt; der bisher gesperrte Portal-Verleih-/Wechselvorgang bleibt weiter gesperrt | Freigabe des Portal-Verleih-/Wechselvorgangs (weiterhin gesperrt); formale Beschlussfassung nach Satzung | #36/#89 |
| B02 | §3/§6: Ortsbeitrag ordentlich/fördernd nach Beitragsordnung der Mitgliederversammlung; Ehrenmitglieder ausdrücklich nur vom Ortsbeitrag befreit; Verbandsbeiträge gemeinsam zu zahlen; 12 EUR/Jahr laut Auftraggeber 14.12.2026. Auftraggeberfestlegung 26.12.2026: bleibt wie definiert (12 EUR Ortsbeitrag, sechs Beitragsarten gemäß MEMBERSHIP_FEES.md und bisherige Auslegung); keine Änderung | Formale Beschlussgrundlage/Wirksamkeit; konkrete externe Verbandstarife für die rein lokale Ehrenmitgliedschaft bleiben gesondert zu klären | #92/#94, G2/G3; Mitgliederversammlung für Ortsbeitrag |
| B03 | §5: alle Mitgliedschaftstypen Antrags-, Wahl- und Stimmrecht, ordnungsgemäße Inventarnutzung und Veranstaltungsteilnahme; §6: Rechte ruhen bei Beitragsrückstand bis Zahlung. Auftraggeber 15.12.2026: alle Mitgliedschaftstypen dürfen Sammelbestellungen nutzen, auch offline durch Berechtigte. Auftraggeberfestlegung 26.12.2026: Völkermeldepflicht ordentlich ja, passiv nein, Ehrenmitglied mit Bienen vorläufig ja, Ehrenmitglied ohne Bienen nein. Ruhende Rechte über eigenes Ruhen-Flag unabhängig vom Mitgliedschaftsstatus (nicht `suspended`/Kontosperre), manuell durch berechtigte Verwaltung mit Grund/Audit, keine automatische Aktivierung/Deaktivierung bei Zahlungseingang. Bei gesetztem Flag bleiben Portalzugang/eigene Daten und Völkermeldung möglich; Sammelbestellungen, Geräteausleihe, Veranstaltungsanmeldungen und Wahlen ruhen | Vorläufige Meldepflicht Ehrenmitglied mit Bienen abschließend bestätigen; belegte Völkerfreiheit passiver Mitglieder klären. Umsetzung 26.12.2026: manuelles Ruhen-Flag mit Grund/Audit umgesetzt; Sperre von Sammelbestellungen, Geräteausleihe und Veranstaltungsanmeldungen; bei gesetztem Flag sind Änderung/Storno eigener Bestellungen gesperrt (Verwaltung bleibt möglich); Rückmigration `members.0036` sperrt bei gesetztem Flag; Wahlen sind derzeit kein umgesetztes Modul | #89/#39/#43/#53/#78/#94, v0.9 nur Restfragen. Umsetzung 26.12.2026: manuelles Ruhen-Flag mit Grund/Audit und Sperre von Sammelbestellungen, Geräteausleihe und Veranstaltungsanmeldungen; Wahlen sind derzeit kein umgesetztes Modul |
| B04 | §1/§6/§7: Kalenderjahr; regulärer Austritt zum Jahresende mit drei Monaten Frist (30.09. abgeleiteter regulärer Stichtag); keine anteilige Rückerstattung bei unterjährigem Erlöschen, fälliger laufender Jahresbeitrag und offene Verpflichtungen bleiben. Auftraggeberfestlegung 26.12.2026: spätester unterjähriger Eintritt 30.09.; spätester Völkermelldetermin 30.09., nur für Neuaufnahme/Erhöhung; Hauptmeldung 01.01. und Zahlungsfrist 31.03. bleiben unberührt. Software warnt bei Eintritt/Meldung nach dem 30.09.; Ausnahmen mit Begründung entscheidet die Verwaltung, die 30.09.-Ausnahme bei Völkermeldungen nicht durch Mitglieder. Neumitglieder werden in der Regel erst im Folgejahr aufgenommen; diese Aufnahmeregelung muss die Software nicht abbilden | Fälligkeit, Sondertarife, Tarife/Abgaben 2027 u. a. bleiben offen; Warn-/Ausnahmeverhalten am 26.12.2026 umgesetzt | #39/#92–96, G3. Umsetzung 26.12.2026 (inkl. vierter Review-Runde): 30.09.-Warnung und ausdrückliche Ausnahmebestätigung mit Pflicht-Begründung (`late_entry_reason`) bei Aufnahme/Antragsentscheidung/Wiedereintritt (auditiert), unverbindlicher Hinweis bei später Meldefrist, fallbezogene Warnung; 30.09.-Ausnahme für Neuaufnahme/Erhöhung nur bei später Neuaufnahme/Erhöhung und ausschließlich durch Verwaltung (Mitglieder ohne Ausnahme-Häkchen; eigene Neuaufnahme/Erhöhung nach dem 30.09. auch innerhalb späterer konfigurierter Frist fail-closed, Änderungsantrag/Verwaltung; Senkung/unveränderte Zahl/reine Auswahl-/Tarifänderung ohne Ausnahme; vor dem 30.09. eigene Erhöhung möglich); nach Ablauf der konfigurierten Meldefrist keine eigene wirksame Melderevision mehr (integrierter Änderungsantrag bzw. Verweis auf Verwaltung); interne 30.09.-Warnregel getrennt von externen Fristen |
| B05 | Teilnahme für alle Typen nach B03; §2: Mittel nur satzungsgemäß, selbstlos, laut Satzung kein wirtschaftlicher Geschäftsbetrieb. Auftraggeberfestlegung 26.12.2026: Bestellung auch bei variablem Preis bereits beim Bestellen verbindlich (keine unverbindliche Reservierung); Preis erst nach Bestellschluss; Staffeln je Produkt über Gesamtmenge aller verbindlichen Bestellungen; beim Bestellen voraussichtlicher Rechnungsbetrag als Spanne „von–bis“ (günstigste bis teuerste mögliche Staffelstufe), nach Bestellschluss exakter Endpreis und Rechnung; Forderung erst nach Preisfeststellung; Zahlungsfrist je Kampagne konfigurierbar; frühere Zahlungen als Guthaben; Mitglieder ändern/stornieren bis Bestellschluss, danach nur berechtigte Verwaltung mit Grund/Audit; Fehlmengen anteilig zum Endpreis gutschreiben, Staffel bleibt auf Bestellmenge; Guthaben im Mitgliedskonto bzw. manuelle Rückbuchung; Nichtabholung: Forderung bleibt, keine Erstattung/Gebühr, Ware bleibt zur späteren Abholung; keine automatischen Storno-/Nichtabholungsgebühren, Erstattungen nur per Gutschrift/manueller Rückbuchung; steuerliche Einordnung vom Auftraggeber als „mitentschieden“ bezeichnet (keine weitergehende steuerliche Sonderregel behauptet) | formale G3-/Produktivfreigabe unberührt. Umsetzung 26.12.2026 (inkl. vierter Review-Runde): verbindliche variable Bestellung mit Preisspanne und serverseitigem Vorschau-Token (auch bei Mengenänderungen), Preisfeststellung mit Vorschau/Bindung an Revision/Tagesdatum und Blockade gemischter Alt-/Neu-Kampagnen, automatische Bestätigung/Forderung nur für neue verbindliche Bestellungen, Altreservierungen (`binding=False`) klar getrennt und mit ausdrücklicher Altbestätigung, Storno/Änderung bis Bestellschluss, danach Verwaltung (inkl. Korrektur bestätigter Fixpreis-Bestellungen mit Positionsdeltas und bestätigter variabler Bestellungen nach Preisfeststellung mit Grund/Ledger), gescopte druckbare Rechnung nach Preisfeststellung mit getrenntem Ursprungsbeleg/Korrekturen/Gutschriften/Ledger, Status- und Dokumentlabels, keiner fälschlichen Fälligkeit nach Storno/Gutschrift, „Geschützter Kampagne“ und „Bestand ohne historischen Nachweis“ für Altgutschriften, Fehlmengen-Gutschrift nur in der Abwicklung bei endgültig bestätigter/nachgewiesener Minderlieferung mit zusätzlichem globalem `payments.manage` und frischer MFA, Vorschau-/Freigabeplan-Token für Zuordnungsrücknahmen (nur manuelle Zahlungen ohne Spende, keine Provider-Captures; Forderungsminderung, ggf. Guthaben, keine Auszahlung, danach Storno/Änderung gesperrt) und Abschluss „Fehlmenge ausgeglichen“ ohne fiktiven Abholbeleg; Nichtabholung ohne Automatik/Gebühren/Erstattungen | #53–65, G3 |
| B06 | §5: Inventarnutzung für alle Mitglieder; §12: Inventarverzeichnis durch Vorstand, Bestandsänderungen den Mitgliedern mitteilen; Helfer/Beisitzer möglich (beratend, kein Vorstands-Stimmrecht). Auftraggeberfestlegung 26.12.2026: Geräte gehen grundsätzlich an den Gerätewart zurück; Weiterverleihung von Mitglied zu Mitglied (z. B. Schleuder in der Erntezeit) ohne Weg über den Gerätewart jederzeit mit Meldepflicht zulässig; Meldung immer an Gerätewart per Webseite oder fernmündlich, Webseite muss Weiterverleihung und Meldung abbilden. Mitglieder reservieren freie Zeitslots; eingeloggte aktive Mitglieder sehen bei Geräten, wer wann wo reserviert hat bzw. wo das Gerät ist, einschließlich Anschrift/Wohnort/Kontaktdaten des letzten bzw. aktuellen Ausleihers (löst die frühere Anonymitätsregel ab). Verantwortung bleibt beim Ausleiher bis zur Gerätewart-Entlastung (Rückgabe oder Meldung + Bestätigung); Ablauf: bisheriger Ausleiher meldet → neuer Ausleiher (aktives Mitglied) bestätigt Übernahme → Gerätewart bestätigt Entlastung; bis dahin haftet der bisherige, danach der neue. Rückgabefrist unverändert; Erinnerungen nach Bestätigung an neuen Ausleiher; telefonische Meldung dokumentiert der Gerätewart | Weitere Leihfrist-/Verlängerungs-, Defekt-/Verlust-/Entschädigungsfragen im bisherigen Rahmen klären. Umsetzung 26.12.2026 (inkl. vierter Review-Runde): Ausleih-Transparenz mit Kontaktgrenzen (abgelaufene Reservierungen/ausgeschiedene Mitglieder ohne volle Kontaktdaten), nur ausdrücklich freigegebenem öffentlichem Gerätestandort (`public_location`, nie private Standort-/Verbleibsfreitexte), Ausgabefreitexten nur für damaligen Ausleiher bzw. Mitglieds-Scope und verknüpfter Reservierung nur mit Scope des Reservierungsmitglieds; Weiterverleihung (Web/Telefon, Bestätigung Zielmitglied oder Offline-Dokumentation mit Pflicht-Nachweis, separate Gerätewart-Entlastung, Bindung an Leih-ID/Frist/Revision mit Rücksetzung bei Friständerung, Frist unverändert, mitgliedsgebundene Erinnerungen an aktuellen Ausleiher, A→B→A-Verantwortungsintervalle, redigierte Historien/Scopes, Portal-Aufgaben für Übernahme/Entlastung; Filter „Nur entscheidbare Weiterverleihungen“ mit derselben Bedingung wie die Zählung, wartende Übernahmen beim Zielmitglied/Detail/Telefonerfassung; Migration `0006` setzt Bestätigungen als Automatik mit Migrationsherkunft statt früherem Meldekonto zurück) umgesetzt | #78/#87, v0.9 |
| B07 | §3/§4: natürliche/juristische Personen, schriftlicher Antrag auf ordentlich/fördernd, Zustimmung gesetzlicher Vertreter bei Minderjährigen, endgültige Aufnahmeentscheidung Vorstand; §7: Austritt, Tod/Auflösung juristischer Person, Ausschluss durch Vorstand mit Berufung zur nächsten Mitgliederversammlung (endgültig; §10 Hauptversammlung), Vereinsauflösung; §11: Vorstandsamt endet mit Mitgliedschaft. Auftraggeberfestlegung 26.12.2026: Bei Wiedereintritt bleibt die Mitgliedschaftshistorie dauerhaft gespeichert, die frühere Mitgliedschaftszeit („Mitglied von … bis …“) wird beim Wiedereintritt zehn Jahre lang angezeigt (Option „Dauerhaft, 10 Jahre anzeigen“) | Formwirksamkeit rein digitaler Antragstellung, Nachweis Minderjährigenzustimmung, Vertretung/Vertretungswechsel, Berufungswirkung und Verhältnis §7/§10, Aufbewahrung/Zugriff Login-Metadaten bleiben offen. Umsetzung 26.12.2026 (inkl. dritter Review-Runde): frühere Mitgliedschaftszeiträume werden nach Wiedereintritt jeweils bis zehn Jahre nach dem unmittelbar folgenden Wiedereintritt in Profil und Mitgliedsdetail angezeigt (spätere Wiedereintritte reaktivieren ältere abgelaufene Zeiträume nicht); nach Ablauf werden betroffene Zeiträume und ggf. „Mitglied seit“/Ersteintritt ausgeblendet (Historie/Audit erhalten), regelmäßige Detailseite nur mit Link auf geschützte Archivroute (`members.manage`); Typwechsel zu einem Zeitraum zusammengefasst, echte Austritte/Wiedereintritte getrennt | #36–40, G2 |
| B08 | §15 Datenschutz: EDV-Mitgliederdaten für erforderliche Vereins-/Verbandsverwaltung, Schutz durch TOM; Nichtmitgliederdaten grundsätzlich intern unter genannten Voraussetzungen; Art. 13/14-Hinweise auf Homepage. Auftraggeberfestlegung 26.12.2026 (fachlich abschließend): Grundlage „Informationspflichten nach Artikel 13 und 14 DSGVO“ (Stand Januar 2019; echte Personendaten nicht im Repo). Zwecke: Mitgliedschaftsverwaltung, Versammlungen, Veranstaltungen, Protokolle, Informationen, Beiträge, Ehrungen. Daten: Kontakt, Geburtsjahr/Alter, Völkerzahl, Fotos, ggf. Bankdaten. Rechtsgrundlagen: Art. 6 Abs. 1 lit. b DSGVO (Mitgliedschaftsverhältnis), lit. a für nicht erforderliche Daten, lit. f für Veröffentlichungen/Vereinschronik. Empfänger: IVR Rheinland, Kreisimkerverband Ahrweiler, DIB (Gewährverschlüsse), einziehende Bank; Kontaktdaten als Gesamtmitgliederübersicht an alle Mitglieder, seit 26.12.2026 im Portal für eingeloggte aktive gebundene Mitglieder mit den festgelegten Feldern Name/Organisation, Anschrift, Telefon/Mobil und E-Mail aller aktiven, nicht archivierten Mitglieder; externe Kontaktaufnahme nur mit Einwilligung. Aufbewahrung: alle Mitgliedsdaten 10 Jahre nach Ende der Mitgliedschaft (eingeschränkte Verarbeitung), dann Löschung; Chronikdaten (Vorname, Nachname, Wohnort, Ehrungen, ggf. Vorstandstätigkeit) unbefristet aus berechtigtem Interesse – Widerspruch im alten Dokument aufgelöst. Fotos/Veranstaltungsberichte auf Basis berechtigten Interesses (Art. 6 Abs. 1 lit. f DSGVO); öffentliche Profile bleiben freiwilliges Opt-in | Formale Rechtsprüfung der Entwürfe, G1/G2 und reale Verantwortlichen-/Anbieterdaten in der Instanz (im Repo Platzhalter; AVV/Hosting nicht erfinden); technische 10-Jahres-Löschung erst in Paket #71 (R6). Umsetzung 26.12.2026: Portal-Mitgliederübersicht für eingeloggte aktive gebundene Mitglieder mit festgelegten Kontaktfeldern aktiver, nicht archivierter Mitglieder | #71/#74, G1/G2 |
| B09 | §1/§2/§10/§12–14: Kalenderjahr, zweckgebundene Mittel, jährlicher Kassen-/Jahresbericht, Bücher abschließen, Kassierer erstellt Bericht, zwei Rechnungsprüfer kontrollieren Richtigkeit/Vollständigkeit (Wahl vier Jahre), Hauptversammlung nimmt Jahresrechnung entgegen und entlastet Vorstand. Auftraggeberfestlegung 26.12.2026: Geschäftskonto derzeit nicht softwarerelevantes Thema; restliche Fragen in Verantwortung von Kassenwart und Kassenprüfern; bestehende manuelle Kassen-/Bankfunktionen bleiben unverändert; keine neuen Softwareanforderungen | Keine neuen Softwareanforderungen; außerhalb der Software verbleibende Kassenführungsfragen bei Kassenwart/Kassenprüfern; SEPA separat | #61/#62/#95, G3 |

## Auftraggeberfestlegungen 2026-12-26 zu B01–B09 (Grill)

Quelle: Owner-Angabe vom 26.12.2026 (Grill). Es handelt sich um **Auftraggeberfestlegungen**, nicht um behauptete formale Vorstandsbeschlüsse. Die formalen
Release-Gates G1–G5a/G5b bleiben unberührt; der Umsetzungsstand wird ausdrücklich gekennzeichnet (Stand 26.12.2026: B03/B04/B05/B06/B07 sowie
B08-Portal-Mitgliederübersicht umgesetzt; B08-Löschung #71, formale Prüfungen und Restfragen offen).

- **B01 – Ehrenmitgliedschaft:** Bleibt eigener Typ wie umgesetzt: `HONORARY` (Ehrenmitglied mit Bienen) und `HONORARY_NO_BEES` (Ehrenmitglied ohne Bienen). Der
  bisher gesperrte Portal-Verleih-/Wechselvorgang bleibt weiter gesperrt.
- **B02 – Ortsbeitrag und Tarife:** Bleibt wie definiert (Ortsbeitrag 12 EUR, sechs Beitragsarten gemäß [`MEMBERSHIP_FEES.md`](MEMBERSHIP_FEES.md) und bisherige Auslegung). Keine Änderung.
- **B03 – Völkermeldepflicht und ruhende Rechte:** Völkermeldepflicht ordentlich ja, passiv nein, Ehrenmitglied mit Bienen vorläufig ja, Ehrenmitglied ohne Bienen nein.
  - Ruhende Rechte werden über ein **eigenes Ruhen-Flag** unabhängig vom Mitgliedschaftsstatus abgebildet (nicht `suspended` und nicht Kontosperre).
  - Setzen und Aufheben erfolgen manuell durch berechtigte Verwaltung mit Grund/Audit; keine automatische Aktivierung/Deaktivierung bei Zahlungseingang (manuelle Reaktivierung).
  - Bei gesetztem Ruhen-Flag bleiben Portalzugang, eigene Daten und die **Völkermeldung** möglich; Fachfunktionen wie Sammelbestellungen, Geräteausleihe, Veranstaltungsanmeldungen und Wahlen ruhen.
  - **Umsetzungsstand 26.12.2026:** Das Ruhen-Flag ist als eigenes manuelles Feld in der Mitgliederverwaltung umgesetzt (Grund, Bestätigung, Audit);
    Sammelbestellungen, Geräteausleihe und Veranstaltungsanmeldungen prüfen es, Portalzugang/eigene Daten/Völkermeldung bleiben möglich; eigene
    Bestelländerungen/-stornos sind bei gesetztem Flag gesperrt (Verwaltung bleibt möglich).
  - Wahlen sind derzeit kein umgesetztes Modul.
  - Die Rückmigration von `members.0036` ist bei gesetztem Flag gesperrt.
- **B04 – Eintritt und Meldefristen:** Spätester unterjähriger Eintritt in den Verein: 30.09. Spätester Völkermelldetermin: 30.09., gilt nur für
  Neuaufnahme/Erhöhung; Hauptmeldung 01.01. und Zahlungsfrist 31.03. bleiben unberührt.
  - Software warnt bei Eintritt/Meldung nach dem 30.09.; Ausnahmen mit Begründung entscheidet die Verwaltung, die 30.09.-Ausnahme bei Völkermeldungen nicht durch Mitglieder.
  - Neumitglieder werden in der Regel erst im Folgejahr aufgenommen; diese Aufnahmeregelung muss die Software nicht abbilden.
  - Übrige B04-Fragen (u. a. Fälligkeit, Sondertarife/Tarife 2027) bleiben offen.
  - **Umsetzungsstand 26.12.2026 (inkl. vierter Review-Runde):** Manuelle Aufnahme, Online-Antragsentscheidung und Lebenszyklus-Wiedereintritt warnen ab dem
    01.10. und verlangen die ausdrückliche Ausnahmebestätigung und eine Pflicht-Begründung (`late_entry_reason`, max. 300 Zeichen; mit Begründung auditiert);
    Meldejahr-Ansichten zeigen den 30.09.-Hinweis und bei später konfigurierter Frist einen unverbindlichen Warnhinweis.
  - Eine tatsächliche Meldung/Änderung nach dem 30.09. bzw. nach der konfigurierten Meldefrist zeigt eine fallbezogene Warnung.
  - Die 30.09.-Ausnahme (`late_report_exception`) mit Begründung gilt nur bei Neuaufnahme/Erhöhung (erste positive Meldung oder höhere Völkerzahl), nicht bei
    Senkungen/unveränderten Zahlen/reinen Versicherungs-/Tarifänderungen, und ist ausschließlich Verwaltungsentscheidung: Mitglieder sehen kein
    Ausnahme-Häkchen; eigene Neuaufnahme/Erhöhung nach dem 30.09. wird auch innerhalb einer späteren konfigurierten Frist fail-closed abgelehnt (Verweis auf
    Mitgliederverwaltung bzw. im integrierten Abrechnungsflow auf den Änderungsantrag, den die Verwaltung mit Begründung entscheidet).
  - Vor dem 30.09. bleibt die normale eigene Erhöhung möglich; die Verwaltung erfasst späte Meldungen mit Grund und Ausnahme.
  - Nach Ablauf der konfigurierten Meldefrist kann ein Mitglied keine wirksame Melderevision mehr selbst freigeben; im integrierten Abrechnungsflow steht der
    Änderungsantrag zur Verfügung (Verwaltung entscheidet mit Grund), sonst verweist die Oberfläche auf eine begründete Verwaltungsnachmeldung.
  - Die interne 30.09.-Warnregel bleibt von externen Verbands-/Abrechnungsfristen (Hauptmeldung 01.01., Zahlungsfrist 31.03.) und der konfigurierten Meldefrist
    getrennt, bestehende Mitgliedsgrenzen bleiben erhalten.
- **B05 – Sammelbestellungen:** Bestellung ist auch bei variablem Preis bereits beim Bestellen verbindlich (nicht mehr unverbindliche Reservierung).
  - Preis wird erst nach Bestellschluss festgestellt.
  - Staffeln je Produkt über die Gesamtmenge aller verbindlichen Bestellungen; beim Bestellen wird der voraussichtliche Rechnungsbetrag als Spanne „von–bis“
    (günstigste bis teuerste mögliche Staffelstufe für die bestellte Menge) angezeigt; nach Bestellschluss exakter Endpreis und Rechnung.
  - Forderung entsteht erst nach Preisfeststellung (exakter Betrag); Zahlungsfrist je Kampagne konfigurierbar; frühere Zahlungen werden als Guthaben geführt.
  - Mitglieder dürfen verbindliche Bestellungen bis Bestellschluss ändern/stornieren; danach nur berechtigte Verwaltung mit Grund/Audit.
  - Fehlmengen werden anteilig zum festgestellten Endpreis gutgeschrieben; die Staffel bleibt auf der Bestellmenge (nicht Liefermenge); bei bereits bezahlter
    Bestellung Guthaben im Mitgliedskonto bzw. manuelle Rückbuchung.
  - Nichtabholung: Forderung bleibt bestehen, keine Erstattung, keine Gebühr, Ware bleibt zur späteren Abholung (ggf. mit Erinnerung).
  - Keine automatischen Storno-/Nichtabholungsgebühren; Erstattungen nur per Gutschrift/manueller Rückbuchung.
  - Steuerliche Einordnung: vom Auftraggeber als „mitentschieden“ bezeichnet; keine weitergehende steuerliche Sonderregel behaupten.
  - **Umsetzungsstand 26.12.2026 (inkl. vierter Review-Runde):** Variable Bestellungen sind ab Absenden verbindlich (`reserved` = „Verbindlich bestellt (Preis
    ausstehend)“, `Order.binding=True`), Vorschau/Detail zeigen die Spanne „von–bis“ und verlangen vor Abschluss einen serverseitigen, kurzlebigen
    Vorschau-Token (Zweischritt „Vorschau berechnen“ → „Bestellung verbindlich abschließen“ auch ohne JavaScript; ebenso bei Mengenänderungen an bestehenden
    Bestellungen).
  - Nach Bestellschluss zeigt die Kampagnendetailseite vor der Bestätigung eine Vorschau der Endpreise, Forderungen/Fälligkeiten und Summe; die Bestätigung bindet an Vorschau, Revision und Tagesdatum.
  - Gemischte Kampagnen mit neuen verbindlichen Bestellungen und Altreservierungen werden blockiert.
  - Danach werden nur neue verbindliche Bestellungen automatisch mit exaktem Endpreis bestätigt und als Forderung gebucht (keine nachträgliche Mitgliederbestätigung).
  - Altreservierungen (`binding=False`) bleiben unverbindlicher Altbestand („Unverbindlicher Altbestand (Preis ausstehend)“), werden nicht automatisch bestätigt
    und können ausdrücklich alt-bestätigt werden; Kampagnenstorno blockiert bei neuen verbindlichen Bestellungen, prüft bei Altreservierungen den
    Mitglieds-Scope jedes Altmitglieds und storniert sie old-style.
  - Mitglieder ändern/stornieren bis Bestellschluss (bei ruhenden Rechten gesperrt); danach korrigiert die Verwaltung offene Bestellungen vor Preisfeststellung,
    bestätigte Fixpreis-Bestellungen (Positionen hinzufügen/entfernen/mengenändern über auditierte Deltas, Original-Snapshots unverändert) und bestätigte
    variable Bestellungen nach Preisfeststellung mit Grund/Mengenkorrektur und Ledger-Anpassung zu festgestellten Endpreisen (gesperrt nach Abholbeginn,
    zugeordneter Forderung oder Fehlmengen-Gutschrift) und storniert mit Grund/Audit.
  - Nach Preisfeststellung ist für eigenes Mitglied bzw. Verwaltung mit `orders.manage`+Mitglieds-Scope eine druckbare Rechnung (HTML-Druckansicht) abrufbar; Altreservierungen ohne Festpreis nicht.
  - Die Rechnung weist den unveränderlichen Ursprungsbeleg und getrennt Korrekturen/Nachtrag, Gutschriften/Fehlmengen, weitere Forderungsanpassungen (z. B.
    Storno) sowie den aktuellen Ledger-/Zahlungsstand aus; Statuslabels „Offen / unbezahlt“, „Teilweise gutgeschrieben · …“, „Durch Gutschrift ausgeglichen“
    oder „Storniert“, nach Storno/Gutschrift ohne fälschliche Zahlungsfälligkeit.
  - Nicht sichtbare Kampagnentitel erscheinen als „Geschützte Kampagne“; Altgutschriften ohne historischen Nachweis als „Bestand ohne historischen Nachweis“
    (`orders.0007` backfillt Altgutschriften ohne erfundene Belege als `legacy_without_evidence=True`; `orders.0008` prüft die Amendment-/Forderungskonsistenz
    per deferred DB-Trigger).
  - Fehlmengen-Gutschriften sind nur in der Abwicklung (`fulfilling`) bei ausdrücklich bestätigter, endgültig nachgewiesener Minderlieferung mit
    Pflicht-Nachweisreferenz zulässig, verlangen zusätzlich globales `payments.manage` und frische MFA und binden Zuordnungsrücknahmen an einen
    Vorschau-/Freigabeplan-Token (nur manuelle Zahlungen ohne Spende, keine Provider-Captures); sie sind unveränderlich/idempotent, mindern die Forderung, geben
    ggf. Zuordnungen von neuesten beginnend als Guthaben frei (keine automatische Auszahlung), lassen Originalbestand/Staffel unverändert und sperren danach
    Storno/Änderung; bei vollständig abgeholten Positionen sind sie unzulässig.
  - Sind alle offenen Mengen gutgeschrieben, wird die Bestellung über „Fehlmenge ausgleichen“ als `pickup_status="shortfall"`/„Fehlmenge ausgeglichen“ mit
    eigenem Audit ohne fiktiven Abholbeleg abgeschlossen.
  - Nichtabholung bleibt ohne Automatik/Gebühren/Erstattungen.
  - Preisfeststellung prüft den Mitglieds-Scope aller betroffenen Bestellungen.
- **B06 – Geräteausleihe und Weiterverleihung:** Geräte gehen grundsätzlich an den Gerätewart zurück.
  - Ausnahme: Weiterverleihung von Mitglied zu Mitglied (z. B. Schleuder in der Erntezeit) ohne Weg über den Gerätewart ist jederzeit mit Meldepflicht zulässig;
    Meldung immer an den Gerätewart per Webseite oder fernmündlich, Webseite muss Weiterverleihung und Meldung abbilden.
  - Mitglieder können freie Zeitslots reservieren; eingeloggte aktive Mitglieder sehen bei Geräten, wer wann wo reserviert hat bzw. wo das Gerät ist,
    einschließlich Anschrift/Wohnort/Kontaktdaten des letzten bzw. aktuellen Ausleihers (löst die frühere Anonymitätsregel „keine Identitäten fremder
    Ausleihender“ ab).
  - Verantwortung bleibt beim Ausleiher bis zur Entlastung durch den Gerätewart (Rückgabe oder Meldung + Bestätigung der Weiterverleihung).
  - Reihenfolge: bisheriger Ausleiher meldet → neuer Ausleiher (aktives Mitglied) bestätigt Übernahme → Gerätewart bestätigt Entlastung; bis zur
    Gerätewart-Bestätigung haftet der bisherige Ausleiher, danach der neue.
  - Rückgabefrist bleibt unverändert; Erinnerungen gehen nach Bestätigung an den neuen Ausleiher.
  - Telefonische Meldung wird durch den Gerätewart dokumentiert.
  - **Umsetzungsstand 26.12.2026 (inkl. vierter Review-Runde):** Gerätekatalog und -detail zeigen eingeloggten aktiven gebundenen Mitgliedern bestätigte
    aktuelle/zukünftige Reservierungen sowie aktuellen/letzten Ausleiher mit Name, Anschrift, Wohnort und Kontaktdaten im freigegebenen Rahmen; abgelaufene
    Reservierungen und ausgeschiedene/archivierte Mitglieder erscheinen ohne volle Kontaktdaten.
  - Mitgliedern wird ausschließlich der vom Gerätewart ausdrücklich freigegebene öffentliche Gerätestandort (`public_location`) gezeigt, niemals private
    Standort-/Verbleibsfreitexte; Ausgabefreitexte (`issue_condition`, `issue_accessories`, `issue_note`) sind nur für den damaligen Ausleiher bzw. die
    Verwaltung mit Mitglieds-Scope des damaligen Ausleihers sichtbar (sonst Hinweis, keine Vorbelegung des Rückgabeformulars mit Fremdtexten); die verknüpfte
    Originalreservierung ist nur mit Reservierungs-Scope und Mitglieds-Scope des Reservierungsmitglieds sichtbar.
  - Die Weiterverleihung per Web oder telefonischer Erfassung mit Bestätigung durch Zielmitglied (oder Offline-Dokumentation der tatsächlich erklärten Übernahme
    mit Pflicht-Nachweis durch Gerätewart) und separater Gerätewart-Entlastung ist umgesetzt; Bestätigung/Entscheidung binden Leih-ID, aktuelle Rückgabefrist
    und Revision, eine Friständerung setzt offene Bestätigungen zurück und verlangt erneute Bestätigung; A→B→A-Verantwortungsintervalle sind getrennt.
  - Erinnerungen sind an den aktuellen Ausleiher gebunden, Altausleiher behalten ihre Entlastungsansicht, neue Ausleiher sehen keine fremden früheren
    Transferversuche/Notizen, Verwaltungshistorien sind nach Mitglieds-Scope redigiert; Portal-Aufgaben „Offene Geräteübernahmen“ (Zielmitglied) und „Offene
    Weiterverleihungs-Entlastungen“ (Gerätewart, nur mit vollständigen Mitglieds-Scopes beider Beteiligter) sind umgesetzt; der Filter „Nur entscheidbare
    Weiterverleihungen“ zeigt dieselbe Menge aktiver Ausleihen mit `accepted`-Übernahme und beiden Mitglieds-Scopes wie der Zähler, wartende Übernahmen
    erscheinen beim Zielmitglied, im Ausleihdetail und in der Telefonerfassung, und die Migration `0006` setzt offene Bestätigungen als Automatik mit
    Migrationsherkunft (`actor=None`, `automatic_migration=True`) statt mit dem früheren Meldekonto als Akteur zurück.
- **B07 – Antragstellung, Wiedereintritt und Offenes:** Formwirksamkeit rein digitaler Antragstellung und Nachweis der Zustimmung Minderjähriger bleiben offen;
  aktueller Softwareweg bleibt unverändert.
  - Bei Wiedereintritt bleibt die Mitgliedschaftshistorie dauerhaft gespeichert, aber die frühere Mitgliedschaftszeit („Mitglied von … bis …“) wird beim
    Wiedereintritt zehn Jahre lang angezeigt (Option „Dauerhaft, 10 Jahre anzeigen“).
  - Rest von B07 (u. a. Vertretung/Vertretungswechsel, Berufungswirkung, Aufbewahrung/Zugriff Login-Metadaten) bleibt offen.
  - **Umsetzungsstand 26.12.2026 (inkl. dritter Review-Runde):** Frühere Mitgliedschaftszeiträume („Mitglied von … bis …“) werden nach Wiedereintritt jeweils
    zehn Jahre nach dem unmittelbar folgenden Wiedereintritt in Mitgliederverwaltung und persönlichem Profil angezeigt; spätere Wiedereintritte reaktivieren
    ältere abgelaufene Zeiträume nicht.
  - Nach Ablauf werden nur die betroffenen früheren Zeiträume und ggf. „Mitglied seit“/Ersteintritt in den regelmäßigen Sichten ausgeblendet (Historie/Audit
    bleiben dauerhaft gespeichert); die reguläre Detailseite enthält kein eingebettetes Archiv mehr, sondern nur den Link auf die geschützte Archivroute
    (`members.manage`), die ausschließlich zugelassener Verwaltung die vollständige Historie zeigt.
  - Zusammenhängende Typwechsel werden zu einem Zeitraum zusammengefasst, echte Austritte/Wiedereintritte getrennt.
- **B08 – Datenschutz:** Grundlage ist das von der Auftraggeberin verlinkte Dokument „Informationspflichten nach Artikel 13 und 14 DSGVO“ (Stand Januar 2019;
  echte Kontaktdaten/Personennamen daraus werden nicht ins Repository übernommen, R10).
  - Inhaltliche Grundlage: Zwecke Mitgliedschaftsverwaltung, Versammlungen, Veranstaltungen, Protokolle, Informationen, Beiträge, Ehrungen; Datenkategorien
    Kontakt, Geburtsjahr/Alter, Völkerzahl, Fotos, ggf. Bankdaten; Rechtsgrundlagen Art. 6 Abs. 1 lit. b DSGVO (Mitgliedschaftsverhältnis), lit. a für nicht
    erforderliche Daten, lit. f für Veröffentlichungen/Vereinschronik; Empfänger IVR Rheinland, Kreisimkerverband Ahrweiler, DIB (Gewährverschlüsse),
    einziehende Bank; Kontaktdaten als Gesamtmitgliederübersicht an alle Mitglieder; externe Kontaktaufnahme nur mit Einwilligung.
  - **Aufbewahrung:** alle Mitgliedsdaten 10 Jahre nach Ende der Mitgliedschaft (eingeschränkte Verarbeitung), dann Löschung; Chronikdaten (Vorname, Nachname,
    Wohnort, Ehrungen, ggf. Vorstandstätigkeit) unbefristet aus berechtigtem Interesse (löst den Widerspruch im alten Dokument auf; so bestätigt).
  - Die Gesamtmitgliederübersicht bleibt erhalten und ist seit 26.12.2026 im Portal für eingeloggte aktive gebundene Mitglieder mit den festgelegten
    Kontaktfeldern aller aktiven, nicht archivierten Mitglieder umgesetzt.
  - Fotos/Veranstaltungsberichte künftig auf Basis berechtigten Interesses (Art. 6 Abs. 1 lit. f DSGVO); öffentliche Profile bleiben freiwilliges Opt-in.
  - Echte Verantwortlichen-Daten (Anschrift/Vertretung/E-Mail) nur in der Instanz konfigurieren, im öffentlichen Repo Platzhalter.
  - Technische 10-Jahres-Löschung erst in späterem Paket #71 (R6: keine destruktive Löschung ohne Freigabe).
  - B08 ist damit fachlich abschließend erledigt; formale Release-Gates G1/G2, Kennzeichnung als noch nicht rechtsgeprüfte Entwürfe sowie
    anbieter-/instanzbezogene Platzhalter (z. B. AVV/Hosting) bleiben unberührt und werden nicht erfunden.
  - **Umsetzungsstand 26.12.2026:** Die Portal-Mitgliederübersicht ist für eingeloggte aktive gebundene Mitglieder umgesetzt und zeigt Name/Organisation,
    Anschrift, Telefon/Mobil und E-Mail aller aktiven, nicht archivierten Mitglieder; Geburtsdaten, Bankdaten, Mitgliedsnummer und Loginmetadaten sind
    ausgeschlossen.
  - Die technische 10-Jahres-Löschung bleibt #71 offen.
- **B09 – Kassenführung:** Geschäftskonto ist derzeit nicht softwarerelevant; restliche Fragen liegen in Verantwortung von Kassenwart und Kassenprüfern.
  Bestehende manuelle Kassen-/Bankfunktionen bleiben unverändert; keine neuen Softwareanforderungen daraus ableiten.

## Satzungsbedingte Modell- und Prozessanforderungen
- Mitgliedsrechte nach §5 gelten typübergreifend, nicht automatisch als technische Permissions. Rechte-Ruhen nach §6 separat von Mitgliedschaftsstatus, Konto,
  Amt und technischen Sperren modellieren. Kein pauschales Sperren von Anmeldung/Zahlungszugriff aus dem Satzungstext ableiten; genaue operative Folgen
  autorisiert festlegen. Bekannte Typflags als belegte Konfigurationsentwürfe hinterlegen; keine unautorisierte Aktivierung, Überschreibung vorhandener
  Einstellungen oder Freigabe durch Seeds.
- #39: Aufnahme-/Ausschlussentscheidung als Entscheidung des zuständigen Organs mit Nachweis/Datum/Akteur dokumentieren; privilegierter Bediener erfasst den
  Beschluss, ersetzt ihn nicht. Mitgliedschaftsende mit Grund und Wirksamkeitsdatum (Austritt, Ausschluss, Tod, Auflösung juristischer Person/Verein),
  vorgemerkte Kündigung und Berufung nachvollziehbar getrennt; Jahresendfrist nicht auf Tod/Ausschluss anwenden. Offene Forderungen und Historie erhalten;
  Kontozugriff/Grundrolle getrennt entziehen. Kein automatischer Ausschluss wegen Beitragsrückstand.
- §11/§12: vier satzungsmäßige Vorstandsämter (1./2. Vorsitz, Kassierer, Schriftführer); vierjährige Amtszeit, versetzte Wahlpaare alle zwei Jahre, Wiederwahl
  zulässig; bis Neuwahl im Amt, Ende mit Mitgliedschaft; Nachwahl für Restlaufzeit, kommissarischer 2. Vorsitz bei Ausscheiden des 1., bei mindestens zwei
  ausgeschiedenen Vorstandsmitgliedern Neuwahl des gesamten Vorstands. Vorstand beschlussfähig ab Hälfte, einfache Mehrheit, Stichentscheid 1. Vorsitz.
  Satzungsmäßige Ämter und technische Berechtigungen bleiben fachlich getrennt; operative Portalrollen zentral über die Rollenverwaltung. Gerätewart/Helfer sind
  keine zusätzlichen Vorstandsämter.
- §9/§10: mindestens zwei Mitgliederversammlungen jährlich, schriftliche Einladung mit Tagesordnung vier Wochen vorher; Kreisverband informieren, bei Bedarf
  einladen; außerordentliche Versammlung auf Verlangen eines Drittels der Mitglieder oder der Hälfte des Vorstands; Protokoll allen Mitgliedern zur Kenntnis
  geben (auch offline). Einfache Mehrheit/Stichentscheid 1. Vorsitz; Satzungsänderung, Auflösung, Zusammenschluss benötigen Dreiviertelmehrheit der anwesenden
  Mitglieder. Keine automatische digitale Abstimmungsfunktion daraus ableiten.
- §10/§14: zwei Rechnungsprüfer für vier Jahre; nachvollziehbarer kontrollierter Lesezugriff/Export für Prüfung als technische Lösung (kein implizites Recht aus
  Amt, keine Buchungsänderung). §12: Inventaränderungen nachvollziehbar mitteilen. Bestehende Module nutzen, kein neues Epic oder zusätzliche Automatisierung
  ohne Scope-Entscheidung.

## Bestätigte Invarianten
Mitgliedschaft, Status, Amt, Konto, öffentliche Einwilligung und Rechte unabhängig. Offline-Mitglieder sind bei Aufnahme, Beiträgen, Völkermeldung, Bestellung,
Abholung, Zahlungen, Ausleihe und Veranstaltungsanmeldung durch ausdrücklich Berechtigte gleichwertig bearbeitbar; keine fiktiven Konten. Historien und IDs
bleiben erhalten; Wiederaufnahme verknüpft bestehendes Mitglied nach geprüfter Identität. Keine automatische Löschung offener Forderungen beim Austritt.

Typen, Tarife, Fristen, fachliche Flags und Vereinsämter administrierbar, versioniert und auditierbar. Der feste technische Permission-Katalog und
Sicherheitsinvarianten bleiben im Code. Details zu Beiträgen in MEMBERSHIP_FEES.md, zu Bestellungen in PAYMENT_FLOW.md. Unbestätigte Sonderfälle nur als
Entwurf, keine produktiven automatischen Entscheidungen.

## Vorstandsvorführung und Entscheidungsrunde (v0.9)
- #16/#18 erfassen offene Fragen und Optionen früh, ohne fachliche Entscheidung als Voraussetzung der Implementierung. #36/#89 unterstützen B01 in einem
  reversiblen, versionierten Modell: Mitgliedschaftstyp und separate effektive Auszeichnung sind technisch unterscheidbar. Die Owner-Präzisierung 2026-12-26
  bestätigt die rein lokale Ehrenmitgliedschaft mit `HONORARY` (aktiv, mit Bienen) und `HONORARY_NO_BEES` (passiv, ohne Bienen); keine automatische
  Verleihung/Umstellung und kein automatischer externer Erlass. Die Verleihung im Portal bleibt bis zu ihrer eigenen Freigabe gesperrt.
- Module verwenden lokal ausdrücklich markierte Demo-Tarife, Demo-Flags, Testfristen und simulierte Zahlungen; keine Fake-Beschlüsse, keine echte
  Beitragserhebung, Veröffentlichungsfreigabe, Mitgliederdaten oder Zahlungen. Offene Werte als UNCONFIRMED/Draft anzeigen; reale Policy deny-by-default.
  Demo-Overrides strikt auf isolierte lokale synthetische Umgebung beschränken, niemals produktive Defaults oder Sicherheitsbypass.
- Vorführung nach wesentlicher Integration v0.6/v0.9: öffentliche Website, Mitgliederportal, Verwaltung, Beiträge, Geräte, Bestellungen, Zahlungs-/Kassenablauf.
  Für jede noch offene Teilfrage einer B-ID: konkrete UI/Prozessdemo, Optionen, Auswirkungen auf Mitglieder/Finanzen/Rechte, Empfehlung ausdrücklich
  unverbindlich, Rückfrage, zuständige Entscheider und Nachweis. Liste und Entscheidungsstand in #16/#18 bzw. Master #1 pflegen; keine separate neue Epic.
- Nach Entscheidung des jeweils zuständigen Organs genehmigte Konfiguration/Policy-Version, erforderliche kompatible Migrationen und fachliche Regressionstests
  umsetzen. Änderungen, die nicht mit Konfiguration darstellbar sind, explizit dokumentieren und separat reviewen; G1/G2/G3/G4 und G5a bleiben verbindlich.
  Keine produktive Freigabe durch Demo oder geschlossene Entwicklungsissues.

## Präzisierungen aus der Bestandsliste (Vorstandsdemo, keine neuen Gates)
- B01/B03: Die Altliste liefert keine Mitgliedschaftsarten, Ehrenauszeichnungen, fachlichen Flags oder Verbandsgruppen. Nicht aus Farbe, Eintrittsjahr, Name
  oder Listenreihenfolge ableiten. Vor produktiver Aktivierung nachtragen/bestätigen.
- B04: Eintritt teilweise nur jahresgenau; fehlende Völkerzahlen, Beiträge, Verbandsdaten und genaue Eintritts-/Austrittsgrenzen bleiben unbekannt. Für
  Stichtage und Gebühren fehlende Pflichtwerte prüfen; keine erfundenen Daten oder automatischen Nullwerte.
- B07: Alt-Listen-Nr. auf dauerhafte Mitgliedsnummer prüfen; aktuelle Bestandsliste und Status/Eintritts-/Wiedereintrittshistorie bestätigen. Aufnahme ohne
  Konto bleibt möglich. Auftraggeberentscheidung: jedes Onlinekonto hat eigene eindeutige verifizierte E-Mail; bei gemeinsamer Adresse höchstens ein Konto,
  übrige offline oder eigene Adresse. Keine automatische Kontobindung, keine gemeinsame persönliche Sicht. Geteilte Altadresse nur als nicht authentifizierender
  Kontakt ggf. erhalten und bei persönlichen Zustellungen zur Prüfung vorlegen; keine implizite Vertretung.
- B08: Kontaktadresse ist weder Einwilligung in öffentliche Anzeige noch Newsletter/individuelle Zustellung an gemeinsam genutzte Adressen. Fehlende
  Einwilligungen bleiben aus; Aufbewahrung/Verwendung von Altquellen und Kontaktpräferenzen bestätigen. **Hinweis 26.12.2026:** Die Aufbewahrung ist durch die
  Auftraggeberfestlegung zu B08 fachlich geklärt (alle Mitgliedsdaten 10 Jahre nach Ende mit eingeschränkter Verarbeitung, danach Löschung; Chronikdaten
  unbefristet); die technische Umsetzung der Löschung folgt in #71.
- Markierungen in einer Altquelle haben ohne bestätigte Legende keine fachliche Bedeutung. Plausibilitätswarnungen (z. B. Anschrift/PLZ) autorisiert klären,
  niemals automatisch überschreiben. Verbleibende Fragen im bestehenden Vorstandstermin v0.9 und vor betroffenen Freigaben; keine zusätzlichen
  Entwicklungsgates.

## Onlinekonto-Aktivierung (Auftraggeberentscheidung)
Mitgliedschaft und Konto bleiben getrennt. Nur bestehende, berechtigte Mitglieder mit individuell zugeordneter eindeutiger E-Mail erhalten eine Einladung; sie
ist 30 Tage gültig. Erneute Einladung ersetzt den alten Link, ohne bestehende Konten zu ändern. Aktivierung und erfolgreicher Login sind unterschiedliche
Ereignisse; aktivierte Mitglieder ohne Login können eine Anmeldeerinnerung erhalten. Kein stiller Mailversand durch Import oder Registrierungsautomatismus.
Initialer Versand ist ausdrücklich autorisiert und auf geeignete ausgewählte Mitglieder beschränkt. Keine Vertreter-/Familienkonten durch gemeinsam genutzte
Kontakte; B07 zu Vertretung und Zugriff auf Loginmetadaten bleibt offen. **Hinweis 26.12.2026:** Die B08-Aufbewahrung ist fachlich geklärt (10 Jahre
Mitgliedsdaten mit eingeschränkter Verarbeitung, danach Löschung; Chronik unbefristet; technische Löschung #71 ausstehend). Keine produktive Aktivierung vor
bestehenden Freigaben.

Satzungszuordnung der Typen: reguläre Aufnahme (§4) für explizit ordentlich/fördernd klassifizierte aktive Typen; Ehrenstatus separat (§3/§10). Konfigurierbare
Typen bleiben möglich, keine Ableitung aus Bezeichnung oder Rollenname. Die fachliche Satzungszuordnung ist stabile Typidentität, keine rückwirkend änderbare
Tarifregel. Die Ehrenmitgliedschaft ist nach Owner-Präzisierung 2026-12-26 rein lokal und über `HONORARY` (aktiv) bzw. `HONORARY_NO_BEES` (passiv) abgebildet;
konkrete Verbandstarife bleiben offen.

#39 Owner-Präzisierung: Mitgliedschaftsvorgänge dürfen am selben Wirksamkeitstag sowie rückwirkend im änderbaren Zeitraum dokumentiert werden. Kein künstliches
Verschieben des tatsächlichen Datums. Spätere widersprechende Zuordnungen/Statusvorgänge nicht automatisch überschreiben; gesondert klären. Kündigungsfrist
unverändert. Archivierung ist ein technischer Vorgang zum Erfassungszeitpunkt. Die Portal-Verleihung einer Ehrenmitgliedschaft bleibt bis zur eigenen Freigabe
des Verleihvorgangs gesperrt.

#39 Klarstellung zur Satzungszuordnung: Ein bestehender ungeklärter (unclassified) Typ ist kein Ehrenstatus. Ein ausdrücklich dokumentierter Wechsel dieses
einzelnen Mitglieds zu einem aktiven ordentlich/fördernd klassifizierten Typ ist zulässig; die alte Zuordnung und ihre ungeklärte Klasse bleiben historisch
erhalten, keine globale Umklassifizierung, keine Änderung von Ehrenauszeichnungen oder anderen Mitgliedern. Tatsächlicher Ehrenstatus und ungeklärte Zieltypen
bleiben geschützt; die rein lokale Ehrenmitgliedschaft bleibt unverändert.

#39 Owner: Irrtümlich erfasster Todesfall wird auf derselben Todesfallseite korrigiert, nicht als Wiedereintritt. Nur letzter wirksamer Todesfall eines nicht
archivierten Mitglieds mit eindeutigen Vorgängerintervallen; Originalereignis und Korrektur verknüpft, ursprüngliche Intervalle wiederhergestellt, fehlerhaftes
Statusintervall nur Historie. Kein Löschen der Historie. Alte Rollen, Sitzungen und Einladungen bleiben widerrufen; Konto standardmäßig weiter gesperrt.

Auftraggeber 15.12.2026 (#39): öffentliche Onlineanträge benötigen E-Mail-Bestätigung; Papieranträge ohne E-Mail bleiben möglich. Geburtsdatum bei natürlichen
Personen freiwillig. Antragsangaben zu Haltung/Absicht und Anzahl sind Entscheidungsgrundlage nach §3, keine automatische Typzuordnung, Jahresmeldung oder
Forderung. Vollständige Anschrift, optionale Anrede/Festnetz/Mobil/Mitteilung, explizite Satzungsanerkennung und Datenschutzhinweis für neue Onlineanträge;
Formwirksamkeit, verbindliche Satzungsfassung und Datenschutz bleiben G1/G2-Freigabepunkte.

#39 Owner: Separates Sperren und Entsperren eines bestehenden Onlinekontos im Mitgliedsprofil mit Grund und Bestätigung; keine Änderung an Mitgliedschaft oder
Eintritt/Austritt. Normale Sperre ist eine vorübergehende Zugangssperre, bestehende noch gültige Rollen bleiben zugeordnet; widerrufene Rollen werden nicht
zurückgeholt. Todesfall, Auflösung, Archivierung und ungeklärter Status verhindern Entsperrung bis zur Klärung. Technische Recovery-Autorität bleibt getrennt
geschützt. Nach bereits korrigiertem Todesfall separate Entsperrung mit zusätzlicher Recovery-Identitätsprüfung möglich.

#39 Owner-Präzisierung (ersetzt früheren eingeschränkten Login nach Austritt/Ausschluss): wirksamer Austritt, Ausschluss, Tod, Auflösung und Archivierung
deaktivieren gebundene normale Onlinekonten; vorgemerkte Kündigung erst ab Wirksamkeit. Korrektur einer wirksamen Beendigung kann wie Todesfall mit ausdrücklich
bestätigter Recovery-Entsperrung erfolgen, nur bei belegtem vorher aktivem Konto und unveränderter Widerrufsepoch/Bindung. Eigenständige Sperren, entzogene
Grants, alte Sitzungen und Einladungen bleiben geschützt. Bei echter Wiederaufnahme separate verifizierte Entsperrung; Korrektur einer Wiederaufnahme
deaktiviert das Konto erneut. Archivierungskorrektur allein ändert den Endstatus nicht. Keine Freigabe alter Belege, keine Sperre allein wegen Beitragsrückstand
oder Typwechsel. Technische Autorität vor Beendigung separat übertragen; nachträglich entstandener Konflikt bei fälliger Kündigung wird protokolliert,
technische Autorität bleibt erhalten. Alte bereits beendete Konten und fällige noch nicht verarbeitete Kündigungen werden beim Login/Reset/MFA-Kontozugriff
abgewiesen, auch wenn is_active noch true ist; keine unautorisierte Massenänderung bestehender Daten.

Auftraggeberentscheidung 16.12.2026: Die bestehende Rollenverwaltung ist die einzige operative Verwaltung zusätzlicher Portalrollen und Vereinsfunktionen
(Role.office_hint). Mitgliedschaft bleibt auch ohne E-Mail/Onlinekonto vollständig abbildbar; ohne Onlinekonto keine zusätzliche technische Rolle oder
Einzelrechte. Für zusätzliche Portalrollen ist zunächst ein aktiviertes, geeignetes Onlinekonto mit eindeutiger verifizierter E-Mail erforderlich; bestehende
Autorisierungs-, MFA-, Delegations- und Objektprüfungen bleiben maßgeblich. Keine fiktiven Konten. Mitgliedschaftstyp und satzungsmäßige Rechte bleiben davon
unberührt. Rollenname/Funktionshinweis ist weder ein Wahlbeschluss noch eine automatische Rechtevergabe. Keine separate Amtsverwaltung im MVP; tatsächliche
satzungsmäßige Amts-/Wahlhistorie ggf. anhand bestätigter Anforderungen später integrieren, nicht aus technischen Grants rekonstruieren.

#43 Auftraggeberfestlegung 16.12.2026 (B03/B04): Standard-Meldepflicht ordentlich Ja, passiv Nein, Ehrenmitglied mit Bienen vorläufig Ja, Ehrenmitglied ohne
Bienen Nein (Präzisierung und Migration 0031). Konfigurierbare Grundregel je Typ; wirksame freigegebene Regelversion hat Vorrang, keine rückwirkende
Überschreibung freigegebener Versionen. Die rein lokale Ehrenmitgliedschaft ist durch Owner-Präzisierung 2026-12-26 geklärt; die Völkermeldepflicht der
Ehrenmitglieder ist durch Auftraggeberfestlegung 26.12.2026 bestätigt (Ehrenmitglied mit Bienen vorläufig ja, ohne Bienen nein). Meldestichtag und Frist
getrennt; Fristablauf bedeutet überfällig, nicht gesperrt. Mitglied und berechtigte Verwaltung können nachmelden. Erinnerungen bei Anlage und standardmäßig 7
Tage vor Frist, nur für offene Pflichtmeldungen, Versandfreigaben unverändert.

#43 Auftraggeberpräzisierung: sofortige Regeländerungen auch mehrfach am selben Kalendertag zulässig; letzte freigegebene wirksame Version gilt für
tagesbezogene Stichtagsabfragen. Ersetzte und aufgehobene geplante Versionen behalten Flags, Freigabezeitpunkt und Audit, werden aber nicht wirksam. Sofortige
Änderung bei bestehender Zukunftsplanung endet spätestens mit deren Beginn; Planung kann nach Auftraggeberpräzisierung mit Verwaltungsrecht und Grund aufgehoben
werden, angrenzende vorherige Regel übernimmt nur deren Zeitraum. Rückwirkende Typregeln sind für freie historische Zeiträume zulässig; bestehende freigegebene
Regeln dürfen dabei nicht überschnitten werden und gespeicherte Beitrags-Snapshots bleiben unverändert.

#44: Ersteintritt und bestätigte Typ-/Statusintervalle bleiben eigenständige Fakten. Ein reines Eintrittsjahr erzeugt keinen erfundenen Stichtag. Exakte
Beginnkorrektur nur auf ausdrückliche Bestätigung bei genau einem offenen, aktiven, gleich beginnenden Typ-/Statusintervall ohne weitere Lebenszyklus- oder
Ehrenhistorie; keine Entwertung vorhandener Völkermeldungen, keine implizite Konto- oder Rechteänderung. Komplexere Korrekturen bleiben gesondert zu klären.

#44 Korrektur historischer Anfangszuordnungen: Bei späteren Typ-/Statuswechseln oder ersetzten Perioden wird ein bestätigter früherer aktiver Zeitraum vor die
jeweils erste gültige Zuordnung gesetzt, mit explizit ausgewähltem damaligem regulärem Typ. Bereits dokumentierte Zeiträume und Ereignisse bleiben unverändert.
Keine Überlappung mit früheren nichtaktiven Statusperioden, keine Ergänzung vor früher dokumentierten Lebenszyklusereignissen; spätere Beginnkorrektur bei
komplexer Historie bleibt gesperrt.

B02/B03 Auftraggeber 16.12.2026: Jahres- und Völkerbeiträge ausschließlich über die bestehende konfigurierbare Typmatrix pflegen. Nicht pauschal passive oder
Ehren-Tarife aus externen Gruppen ableiten. Falls der Vorstand Sonderregeln bestätigt, diese als gesonderte fachliche Regel prüfen; keine zweite Typverwaltung.

B02/B04: Vorsitzendenmitteilung 16.12.2026 ersetzt bisherige Standardtarifannahmen. Nur sechs Beitragsarten gemäß MEMBERSHIP_FEES.md; keine weiteren
Standardbeiträge. Ehren-IVR-Regelsatz und Völkerabgaben je tatsächlich vorhandenem Volk als Auslegung festgehalten. Kein Ersatz der formalen Freigabe; #94 muss
passive Mitglieder ohne Meldepflicht ohne erfundene Null-Meldung abrechnen können, sobald Völkerfreiheit fachlich belegt ist.

B01/B02/B03/B04 – offizielle IVR-Ordnung 2027: sieben freiwillige Varianten, je Gruppe exklusiv, keine automatische Wahl. Passiv ohne Völker/Versicherung; Ehren
mit Völkern laut IVR 2,20 EUR Rechtsschutz (Abweichung Micha), anerkannt ohne Völker 0 EUR IVR/Rechtsschutz. Die lokale Ehrenmitgliedschaft ist kein
IVR-/DIB-Ehrenstatus und begründet keine automatische Verbandsbefreiung. Jugend-/Förderstatus nur bei tatsächlichem Bedarf. Verbandsfristen
01.01./31.03./30.09.2027; interne Fristen separat. #94 individuelle Wahl mit Nachweis/Status/Audit und #95/#96 Meldung/Abführung.

Auftraggeberpräzisierung 16.12.2026 (ergänzt durch Owner-Präzisierung 26.12.2026): Aktuelle Ehrenmitglieder sind aktive Imker. Vier technisch bereitgestellte
Standardtypen (Migration 0031): ordentlich, passiv, Ehren mit Bienen (HONORARY bleibt stabil), Ehren ohne Bienen (HONORARY_NO_BEES). Erstere Ehrenmitglieder
vorläufig Vollmitgliedstarif ohne Ortsvereinsbeitrag, Zusatzoptionen/Meldepflicht wie ordentlich. Letztere sind passiv mit lokaler Ortsbeitragsbefreiung, ohne
Meldepflicht/Zusatzangebote; ihre externen Verbandstarife sind vor Freigabe gesondert zu klären, die hinterlegten 0-Cent-Ansätze sind Entwurf und keine
bestätigte IVR-Befreiung. Passive ohne Völker/Versicherung. B02-Tarife und DIB-/Rechtsschutztarife vor verbindlicher Freigabe klären; keine automatische
Umstufung aus 0 Völkern. #94 prüft positive Völkerzahl bei nichtimkerndem Typ und vermeidet 0-EUR-Zahlungsforderungen ohne bestätigte Regel. Keine automatische
Änderung von Mitgliedschaften.

Owner-Präzisierung 26.12.2026: Die Ehrenmitgliedschaft ist rein lokal und weder IVR- noch DIB-Ehrenmitgliedschaft. Sie kann aktiv (mit Bienen, `HONORARY`) oder
passiv (ohne Bienen, `HONORARY_NO_BEES`) sein; die bestehende Typzuordnung ist bestätigt. Die lokale Beitragsbefreiung gilt nur für den Ortsverein; externe
Verbandstarife und eine etwaige Verbandsbefreiung sind separat zu klären und nicht zu unterstellen.

Auftraggeberfestlegung 16.12.2026 (#89, ersetzt den separaten Typregel-Freigabeablauf aus #43/#89; Datumswahl durch Owner-Entscheidung 2026-12-22 auch
rückwirkend): Berechtigte Verwaltungsänderungen der Mitgliedschaftstypregeln werden mit einem Speichervorgang ab einem gewählten Gültigkeitsdatum – auch
rückwirkend für einen freien historischen Zeitraum – wirksam. Rückwirkende Zeiträume dürfen bestehende freigegebene Regeln nicht überschneiden. Kein separater
Prüf-, Entwurfs- oder Freigabeschritt. Früher nicht wirksame Entwürfe bleiben unverändert und werden nicht automatisch übernommen. Bestehende geplante Regeln,
Stichtagshistorie, Audit und unveränderliche Abrechnungssnapshots bleiben geschützt. Planung mit Verwaltungsrecht und Grund aufheben. Dies ersetzt keinen
erforderlichen Vereinsbeschluss und ändert weder B01–B09 noch Produktiv-, Finanz- oder Sicherheitsfreigaben.

Auftraggeber 16.12.2026: manuelle Überweisung/Barzahlung als vollständiger MVP-Zahlungsweg; keine Pflicht zu PayPal oder Bankimport. Mitgliedsabrechnung,
Benachrichtigung, Verbandsmeldungen, Abführung, Kassenabgleich und Nachweise unabhängig davon. IVR-Meldung erfolgt grundsätzlich in der
Verbandsmitgliederdatenbank (Ordnung 2027, Abschnitt 7); keine unbestätigte API, keine Gleichsetzung einer lokalen Abrechnung mit einer erfolgten
Verbandsmeldung oder Zahlung. Beitragspositionen und Korrekturen unverändert historisieren; getrennte Nachweise für Meldung und Abführung.

Auftraggeber 16.12.2026 (#94): freies manuelles Mitgliedsguthaben bei neuer Jahresabrechnung/positiver Nachforderung und Zahlung ohne explizite Zuordnung nach
ältester Fälligkeit automatisch verrechnen. Spenden und Provider-Captures ausgeschlossen. Explizite manuelle Erfassung kann Zuordnung überschreiben; spätere
Abrechnungen dürfen verbleibendes Guthaben verwenden. Bestehende Konten nur nach bestätigter Vorschau verrechnen; keine automatische Auszahlung oder neue
Zahlung. Siehe PAYMENT_FLOW.md.

## Finanzhärtung – verbindlicher Entwicklungsumfang (16.12.2026)
- Freies manuelles Guthaben nach PAYMENT_FLOW; Spenden/zweckgebundene Captures ausnehmen, explizite Zuordnung respektieren, Altbestand nur bestätigte Vorschau.
  Korrektur unter bereits zugeordneten Betrag: dokumentierte Freigabe/Rücknahme der überschießenden Zuordnung als Guthaben; keine Auszahlung ohne tatsächlich
  nachgewiesenen Vorgang. B09: Zuständigkeit, Erlass, Vier-Augen-Regeln und Rückzahlung bestätigen. Fachliche Dubletten anhand Beleg/Datum/Betrag/Referenz
  erkennen; legitime gleichartige Zahlungen nicht blind verwerfen.
- B01–B04/B07: Unterjähriger Eintritt, IVR-Jungmitglied (2027: ab Geburtsjahr 2002, ohne eigenes Einkommen, bis 9 Völker; ab 10 Vollmitglied), Ehren mit/ohne
  Völker, passive Aufnahme von Imkerei, Rückkehr und Typ-/Tarif-/Versicherungswechsel mit geprüfter historischer Revision, Nachweis und Differenz. Keine
  automatische Status-/Typänderung ohne bestätigte Regel. Unbekannte Beträge/Meldungen nicht nullsetzen. §6/7: Rückstand lässt Rechte ruhen; keine anteilige
  Erstattung allein wegen Erlöschens, offene Verpflichtungen bleiben. Technischer Zugang zur eigenen Zahlungsinformation und sicherer Offline-Weg getrennt von
  Fachrechten; konkrete Sperren zu B03 sind durch Auftraggeberfestlegung 26.12.2026 als Ruhen-Flag geklärt und am 26.12.2026 umgesetzt; das
  B04-Warn-/Ausnahmeverhalten (30.09.-Ausnahme für Neuaufnahme/Erhöhung ausschließlich Verwaltung; eigene späte Erhöhung fail-closed) ist am 26.12.2026
  umgesetzt; B04-Restfragen und B09 bleiben offen bzw. nicht softwarerelevant.
- Fälligkeit Mitglied versus Verbandszahlung trennen; IVR-Ordnung 2027: Hauptmeldung 01.01., Zahlung bei fristgerechter Meldung bis 31.03.,
  Neuaufnahme/Völkererhöhung bis 30.09.; konfigurieren und Verantwortliche erinnern. Personenbezogene Verbandsmeldung mit Ämtern/Typen/Völkern/Versicherungen,
  Vergleich letztem tatsächlich gemeldeten Stand, separate Abführungsnachweise. Kreisrückvergütung 2,10 EUR in gekennzeichneten IVR-Tarifen enthalten, nicht
  nochmals erheben; Abführungsweg und Rückvergütung mit Verband/Board klären. Keine Deckungszusage oder Übermittlung allein aus lokaler Buchung.
- Bankdatenkonfiguration mit Wirksamkeit, Berechtigung und Audit; kurze stabile Referenz; datensparsame Benachrichtigung, PDF-Versionen und manuelle Zustellung
  ohne Onlinekonto, sichere Wiederholung und nachvollziehbare Status. Erinnerungen konfigurierbar, keine Nachricht bei beglichenen Forderungen. Zustellung keine
  Zahlungsbestätigung. Keine echte SMTP-Aktivierung ohne Gate.
- §14: jährlicher Kassenabschluss, Bericht und Prüfung durch zwei Rechnungsprüfer. Einfache manuelle Bank-/Barkassenbestände, sonstige Einnahmen/Ausgaben,
  belegte Transfers, nachvollziehbare Anfangs-/Endsalden, unveränderliche Bewegungen und Storno, Abschluss/Wiedereröffnung mit Grund, zeitlich begrenzte
  getrennte Lese-/Exportrechte. B09: Konten, Nachweise, Eröffnungsbestand und Verantwortlichkeiten bestätigen. Keine Vollbuchhaltung, keine Bankintegration
  erforderlich.

## Auftraggeberentscheidungen 2026-12-18: Geräte #78/#87

- Mitglieder wählen ein konkretes Einzelgerät und einen Zeitraum und stellen eine Reservierungsanfrage. Der Gerätewart bestätigt oder lehnt ab; eine
  unbestätigte Anfrage blockiert den Zeitraum nicht verbindlich. Bestätigung nur, wenn der Zeitraum dann frei ist. Der Gerätewart kann Anfragen für
  Offline-Mitglieder erfassen.
- Eine Höchstleihdauer ist je Gerät oder Gerätetyp administrierbar; aus einer fehlenden Festlegung wird keine Grenze erfunden. Verlängerungen werden beantragt
  und vom Gerätewart entschieden; bestätigte Reservierungen dürfen sich nicht überschneiden.
- Die Geräteausleihe ist gebührenfrei. Der Gerätewart kann ein beschädigtes Gerät mit Grund und Zustand außer Betrieb setzen; neue Reservierungen sind dann
  gesperrt, bestehende Anfragen und Reservierungen bleiben sichtbar und bearbeitbar.
- Bei Defekt oder Verlust wird kein Schadens-, Entschädigungs- oder Forderungsworkflow im Gerätemodul gebaut. Eine solche Angelegenheit wird außerhalb des
  Systems geklärt und gegebenenfalls später als Freitext in den Finanzen gebucht.
- Mitglieder dürfen ihre eigenen bestätigten Reservierungen vor Beginn stornieren. Die Stornierung wird protokolliert und der Gerätewart benachrichtigt.
  Entscheidungen erscheinen im Portal und werden bei geeignetem Kanal mitgeteilt; für Offline-Mitglieder entsteht eine Aufgabe zur manuellen Mitteilung.
- Normale Mitglieder sehen keine Identitäten fremder Ausleihender. Die tatsächliche Ausgabe und Rückgabe einschließlich Zeitpunkt und Zustand dokumentiert der
  Gerätewart in #87; eine Reservierung allein ist keine Ausleihe. Rechte folgen dem Berechtigungskatalog und Objekt-Scope, nicht automatisch Rollennamen. Diese
  Entscheidungen sind keine Release-Abnahme. **Hinweis 26.12.2026:** Die Auftraggeberfestlegung zu B06 löst die Anonymitätsregel durch die Zielregel ab, dass
  eingeloggte aktive Mitglieder die letzten bzw. aktuellen Ausleiher einschließlich Anschrift/Wohnort/Kontaktdaten sehen; die Zielregel ist am 26.12.2026
  umgesetzt (Ausleih-Transparenz und Weiterverleihung); Restfragen zu Leihfrist/Defekt/Verlust bleiben offen (siehe Abschnitt „Auftraggeberfestlegungen
  2026-12-26 zu B01–B09 (Grill)“).
- Ist ein Gerät überfällig und eine nächste bestätigte Reservierung beginnt, wird die neue Ausgabe gesperrt, bis die vorherige Ausleihe tatsächlich
  zurückgegeben ist; die neue Reservierung bleibt bestehen und der Gerätewart sieht Handlungsbedarf. Wartung oder Reparatur wird als Gerätezustand geführt,
  nicht als separater blockierender Wartungszeitraum.
- Ein Gerät darf beim letzten Ausleiher verbleiben; der Gerätewart vermerkt dann den aktuellen Verbleib beziehungsweise Standort frei als Text. Der Standort ist
  bei weiterem Verbleib nicht zwingend auszufüllen; die Rückgabe bleibt bis zur tatsächlichen Rücknahme offen.

## Auftraggeberentscheidungen 2026-12-19: Benachrichtigungen #46 und Gerätewart-Dashboard #88

- **Pflicht- vs. optionale Mitteilungen (#46):** Pflichtmitteilungen sind nicht abbestellbar und umfassen Konto/Sicherheit, Zahlung/Beiträge,
  Leihpflichten/Gerätevertrag (einschließlich Fälligkeits-/Überfälligkeitserinnerungen) und gesetzliche/Vereinspflichten (z. B. Völkermeldung).
  - Transaktionale Terminbestätigungen, -absagen, -änderungen, -entfernungen und Wartelisten-Nachrückungen sind Pflichtantworten auf die eigene Anmeldung.
  - Optional sind die Kategorien Termine und News; sie sind standardmäßig eingeschaltet (Owner-Entscheidung 2026-12-22; die frühere Opt-in-Default-aus-Regel ist
    insoweit ersetzt), werden nur unter `/konto/benachrichtigungen/` nach Anmeldung verwaltet und können dort abbestellt werden; einen öffentlichen Abmeldelink
    gibt es nicht.
  - Die frühere optionale Kategorie „Rundschreiben“ ist mit der Owner-Entscheidung vom 2026-12-20 entfallen; Rundschreiben sind Pflichtmitteilungen nach dem
    Abschnitt „Rundschreiben (#48)“ und werden nicht über Präferenzen gesteuert.
  - Optionale Mails gehen nie an ungeeignete, geteilte oder unklare Adressen.
  - Termin-Erinnerungen (und künftige Terminankündigungen) nutzen die Kategorie Termine; News-Präferenzen sind für den späteren Nachrichtenversand vorbereitet.
- **Rückgabeerinnerungen (#88):** Standardmäßig einmalig 24 Stunden vor Fälligkeit sowie ab Fälligkeit und danach alle 7 Tage, solange die Ausleihe aktiv ist.
  Berechtigte Verwaltung konfiguriert die globalen Werte (Defaults 24 h / 7 Tage; validierte Grenzen 1–168 Stunden Vorlauf und 1–30 Tage Wiederholung) mit
  Audit. Je Erinnerung entsteht genau eine Outbox-Mail bei freigegebenem sicherem Kanal, sonst genau eine manuelle Gerätewart-Aufgabe – auch wenn der
  Mailtransport nicht freigegeben ist; es gibt keinen automatischen Versand ohne Freigabe und keine doppelten Erinnerungen pro Intervall bei wiederholten oder
  parallelen Worker-Läufen. Verlängerungen mit neuer Fälligkeit überholen offene Erinnerungen und planen den neuen Fälligkeitszyklus neu; Rückgaben überholen
  offene Erinnerungen und beenden sie.
- **Gerätewart-Übersicht, Export, Audit (#88):** Die bestehende Verwaltungsübersicht zeigt im jeweiligen Scope verfügbare, reservierte, verliehene, überfällige,
  in Wartung/defekte und ausgemusterte Geräte; „defekt“ bleibt Status `maintenance` mit Grund/Zustand (kein neuer Gerätestatus). Suche/Filter und bevorstehende
  Rückgaben sind begrenzt/paginiert. Kontaktdaten zum Ausleiher erscheinen nur bei frischem Mitglieds-Scope als `mailto:`/`tel:`-Entwurf, ohne automatischen
  Versand und ohne Fremdnamen ohne Scope. CSV-Exporte für Inventar (nur `equipment.inventory.manage` im Objekt-Scope) und Ausleihen (frischer Leih-Scope plus
  frischer Mitglieds-Scope, sonst fail-closed) sind gescopet, formelgeschützt und begrenzt; Exportformulare nur bei Berechtigung. Bestehende granulare Rechte
  und Audit-Sichten bleiben maßgeblich; keine neuen Permission-Codes und keine Datenlecks zwischen Typ-/Asset-/Reservierungs-/Leih-Scopes.

### Präzisierung 2026-12-19 nach Review (Batch #46/#88)

- **Termin-Erinnerungen:** Eine bestätigte Anmeldung kann eine optionale Erinnerung auslösen, solange die Kategorie „Termine“ nicht abbestellt ist (Standard
  aktiv). Widerruf beendet wartende Aufträge und offene manuelle Erinnerungen endgültig (keine Wiederbelebung, keine manuelle Ersatzaufgabe, Abschlussprüfung
  prüft Präferenz erneut). Bestätigung, Absage, Änderung, Entfernung und Nachrücken bleiben unabhängig davon Pflichtantworten.
- **Geräteübersicht/Export/Audit:** Anonymisierte Belegung wird nicht mit „verfügbar“ verwechselt: Verliehene/reservierte Geräte werden auch ohne
  Mitglieds-Scope nicht als frei gezählt; fehlende Leih-/Reservierungssicht wird als „Belegung nicht sichtbar“ ausgewiesen. Ausleihfälligkeiten des
  tatsächlichen Ausleihers im Reservierungsdetail nur mit frischem Mitglieds-Scope. Suche folgt der Feldfreigabe. Unbekannte Exportstatusfilter werden
  abgelehnt; Exportformulare übertragen die Übersichtsauswahl; Inventar-CSV zeigt die effektive Höchstleihdauer; Exporte werden ohne Suchtext/PII auditiert.
  Vorlauf-Erinnerungen verfallen zur Fälligkeit und werden durch genau einen Überfälligkeits-Handlungsbedarf ersetzt. Das Upgrade ordnet #87-Erinnerungen anhand
  historischer Ereignisse zu und erhält gültige wartende Alt-Aufträge, ohne überholte/abgelaufene/unklare wiederzubeleben.

### Nachreview-Präzisierung 2026-12-19 (#46/#88)

- Widerruf der optionalen Kategorie Termine wirkt dauerhaft auf den konkreten Auftrag: wartende und `dead/connect`-Aufträge werden terminal beendet,
  beanspruchte noch nicht übergebene Aufträge vor jedem SMTP-Aufruf abgebrochen; erneutes Aktivieren belebt sie nicht. Möglicherweise bereits übergebene unklare
  Ausgänge bleiben als unklar markiert. Manuelle Erinnerungsaufgaben verschwinden mit Ende der Mitgliedschaft bzw. Opt-out und sind dann nicht abschließbar.
- Geräteübersicht und CSV bewerten Verfügbarkeit nur, wenn Leih- und Reservierungssicht das jeweilige Gerät abdecken; gekreuzte Scopes führen zu „Belegung nicht
  sichtbar“ statt „verfügbar“. Inventar-CSV trennt Bestandsstatus und Belegungsstatus. Exporte sind CSRF-POST-Aktionen mit Autorisierung vor Filterprüfung und
  minimalem Audit ohne PII/Suchtext; GET bleibt lesend.

### Drittnachreview-Präzisierung 2026-12-20 (#46/#88)

- Ein Verbindungsfehler beim Öffnen des Mailtransports kann einen zwischenzeitlich widerrufenen optionalen Erinnerungsauftrag nicht wieder in `pending` oder
  `dead` überführen oder seine Nutzlast wiederbeleben; der Widerruf wird atomar respektiert und der nachweislich nicht übergebene Auftrag terminal `cancelled`
  beendet (nicht fälschlich `uncertain`). Erneutes Aktivieren und ein weiterer Worker-Lauf versenden ihn nicht.
- Der Rückbau von `equipment.0003` wird auch durch einzelne neue, nicht als Legacy markierte #88-Überfälligkeitserinnerungen und durch #88-Erinnerungshistorie
  (`due_soon_reminder`) verweigert. Echte #87-Altmeldungen bleiben erhalten und werden beim erneuten Upgrade nicht fälschlich als Legacy reklassifiziert.

## Rundschreiben (#48, Owner-Entscheidung 2026-12-20)

- Rundschreiben sind **Pflichtmitteilungen** an alle aktiven, nicht archivierten Mitglieder mit zustellbarer E-Mail-Adresse – unabhängig davon, ob ein
  Onlinekonto besteht – ohne Opt-in und ohne Brief-/Offline-Versand. Die #46-Opt-in-Kategorie „Rundschreiben“ ist gegenstandslos und aus Präferenzmodell,
  Formular, UI und Tests entfernt; bestehende Präferenzzeilen/-ereignisse bleiben erhalten. `Termine` und `News` bleiben optionale Kategorien.
- Empfängerkreise sind „alle aktiven Mitglieder mit E-Mail-Adresse“ oder eine Mehrfachauswahl aktiver, nicht archivierter Rollen als deduplizierte
  ODER-Vereinigung. Rollenempfänger sind ausschließlich aktive, gebundene Mitglieder mit zustellbarer E-Mail-Adresse eines aktiven Rollenkontos und gültiger,
  nicht widerrufener Rollenzuordnung; keine fiktiven Konten. Zugestellt wird immer an die gültige Mitgliedskontaktadresse, nicht an die Login-Adresse des
  Kontos; eine abweichende Kontoadresse wird weder als verifiziert erfunden noch blockiert sie den Versand an die Mitgliedskontaktadresse. Dedupliziert wird
  nach normalisierter E-Mail-Adresse (Groß-/Kleinschreibung, Leerraum); leere/ungültige/nicht zustellbare Adressen sowie nicht aktive, archivierte oder
  ungebundene/­inaktive Rollenkonten werden ausgeschlossen und in der Vorschau nur aggregiert nach Grund und je Rolle/Gesamt ausgewiesen. Keine offenen
  Empfängerlisten, Namen oder Adressen in UI, Historie, Audit oder Logs.
- Ablauf: Entwurf → inhaltliche Vorschau mit Empfängerzahlen/Ausschlussgründen → ausdrückliche Bestätigung → Sofortversand über die bestehende durable Outbox; kein automatischer Zeitversand.
  - Die Vorschau bindet die tatsächlich gerenderte HTML-/Plain-Ausgabe inklusive aufgelöster Links und eine zufällige persistente Restore-Kennung, die bei jedem
    Restore unabhängig vom zurückgespielten Datenstand neu erzeugt wird; Abweichungen (z. B. Linkzieländerung, Restore oder wiederholte Restore-Zyklen) lehnen
    die Bestätigung fail-closed ab und der unveränderliche Snapshot speichert exakt die geprüfte Ausgabe.
  - Nach Bestätigung sind Inhalt, Auswahl und versiegelte Empfängermenge (inklusive Empfängermodus und Rollen-Snapshot) unveränderlich; nachträgliche
    Empfängerzeilen oder manipulierte Modus-/Rollenfelder werden abgewiesen, wiederholte Bestätigungen erzeugen keinen zweiten Versand.
  - Gerenderte HTML-/Textlängen werden vor Vorschau-Token, Anzeige und Snapshot begrenzt; Ausgabeintegrität wird für Detail und Mail geprüft;
    übergroße/beschädigte/manipulierte Snapshots werden fail-closed sichtbar terminal behandelt.
  - Vor Einreihung und vor SMTP-Übergabe werden die aktuelle Mitgliedschaft, Adresse (HMAC-Digest), die versiegelte Empfängermenge und bei Rollenmodus
    mindestens eine aktive ausgewählte Rollenzuordnung im gültigen Intervall fail-closed geprüft; nicht mehr zustellbare, geänderte oder rollenwiderrufene
    Empfänger werden sichtbar übersprungen/abgebrochen, ohne dass die bestätigte Menge wächst.
  - Unklare oder fehlgeschlagene Zustellungen bleiben sichtbar und werden nicht blind wiederholt; SMTP-Annahme ist keine Zustellbestätigung.
  - Queue-Kapazität, Restore-Sperre, Transportgate und Worker-Anbindung (`mail_outbox --scheduled`) entsprechen den bestehenden Outbox-Regeln; bounded
    Materialisierung validiert ausstehende Dispatches fair rotierend in begrenzten Batches auch hinter vollen Fenstern, isoliert Zeilen-/Dispatch-/Planerfehler
    und verhindert Doppelversand und Head-of-Line-Blockaden.
  - Inhalte nutzen den validierten Rich-Text des bestehenden Editors ohne Bilder/Medienpfade, eine E-Mail-sichere HTML- und Plain-Text-Ausgabe (beide in der
    Vorschau sichtbar) und kanonische Links ohne Benutzer-Token.
  - Historische #46-Präferenzereignisse zur entfernten Kategorie „Rundschreiben“ bleiben im Audit erhalten, werden in der aktuellen Änderungshistorie aber ohne leere Einträge ausgeblendet.

## Historische Umsetzungsannahmen (archiviert)

Die früheren synthetischen Umsetzungsannahmen zu EPIC-08 (#53–#57) und Lieferantenbestellung/Wareneingang/Abholung (#64/#65) vom 20.12.2026 sind durch die
Auftraggeberfestlegungen vom 26.12.2026 zu B03/B05 fachlich abgelöst und stehen unverändert im [Historienanhang](../CHANGELOG.md#historische-nachweise). Aktuell
gelten die Tabelle B01–B09, die Auftraggeberfestlegungen 2026-12-26 und die Modulverträge.
