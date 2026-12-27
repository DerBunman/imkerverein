# Jahresbeiträge und Verbandsabgaben (L-15)
Entwurf, MVP. Keine automatische Aktivierung.

**Statusnotiz 26.12.2026 (Auftraggeberfestlegungen B02/B03/B04):** B02 bleibt wie definiert (Ortsbeitrag 12 EUR, sechs Beitragsarten gemäß diesem Dokument und bisherige Auslegung; keine Änderung). B03: Völkermeldepflicht ordentlich ja, passiv nein, Ehrenmitglied mit Bienen vorläufig ja, ohne Bienen nein; ruhende Rechte über eigenes manuelles Ruhen-Flag (seit 26.12.2026 umgesetzt; sperrt Sammelbestellungen, Geräteausleihe und Veranstaltungsanmeldungen, soweit vorhanden). B04: spätester unterjähriger Eintritt und spätester Völkermelldetermin (nur Neuaufnahme/Erhöhung) 30.09.; Hauptmeldung 01.01. und Zahlungsfrist 31.03. bleiben unberührt; Software warnt nach dem 30.09. Die 30.09.-Ausnahme für Neuaufnahme/Erhöhung entscheidet ausschließlich die Verwaltung: Mitglieder sehen kein Ausnahme-Häkchen, eigene Neuaufnahme/Erhöhung nach dem 30.09. wird auch innerhalb einer späteren konfigurierten Frist fail-closed abgelehnt (Änderungsantrag/Verwaltung); vor dem 30.09. bleibt die normale eigene Erhöhung möglich, Senkungen/unveränderte Zahlen/reine Versicherungs-/Tarifänderungen bleiben im erlaubten Rahmen ohne 30.09.-Ausnahme. Ausdrückliche Ausnahmebestätigung und Pflicht-Begründung bei Eintritt/Wiedereintritt sowie unverbindlicher Hinweis bei später Meldefrist sind umgesetzt. Formale Beschlussfragen und ältere offene Punkte (u. a. Sondertarife/Tarife 2027, externe Verbandstarife) bleiben gesondert zu klären.

## Beitragskatalog
Berechtigte Benutzer können beliebig viele Beitragsposten anlegen und deaktivieren; Name, Empfänger, Zweck, jährlicher Fixbetrag und/oder Betrag je Bienenvolk, Beitragsgruppe, Pflicht/Option, Gültigkeit, Quelle/Beschluss. Betrag exakt in Cent. Tarifänderungen für ein neues Beitragsjahr als Entwurf aus Vorjahr kopieren. Historische Versionen unveränderlich. Keine Hartcodierung von Beträgen oder Empfängern im Berechnungsalgorithmus.

## Standardtarife – Vorschlag nach Auftraggeberpräzisierung 16.12.2026

Vier konfigurierbare Typen, sechs Grundbeiträge; vorhandene Ehrenmitglieder halten laut Auftraggeber alle Bienen. Der bisherige stabile Schlüssel HONORARY bleibt bestehen, neuer Typ HONORARY_NO_BEES. Keine automatische Änderung von Mitgliedschaftsintervallen oder Ehrenauszeichnungen.

| Beitragsart | Basis | Ordentlich | Passiv | Ehren mit Bienen | Ehren ohne Bienen |
|---|---|---:|---:|---:|---:|
| Ortsverein | jährlich | 12,00 | 12,00 | 0,00 | 0,00 |
| IVR | jährlich | 27,50 | 25,50 | 27,50 | 0,00 |
| DIB | jährlich | 3,58 | 0,00 | 3,58 | 0,00 |
| Rechtsschutz | jährlich | 2,20 | 0,00 | 2,20 | 0,00 |
| Globalversicherung | je Volk | 1,50 | 0,00 | 1,50 | 0,00 |
| Werbebeitrag | je Volk | 0,26 | 0,00 | 0,26 | 0,00 |

Alle Werte EUR. Owner-Präzisierung 26.12.2026: Die Ehrenmitgliedschaft ist rein lokal und weder IVR- noch DIB-Ehrenmitgliedschaft. Ehrenmitglieder mit Bienen sind aktiv (Völkermeldepflicht und freiwillige Zusatzangebote wie ordentlich); Ehrenmitglieder ohne Bienen sind passiv (keine Völkermeldepflicht und keine Zusatzangebote). Die lokale Befreiung gilt nur für den Ortsvereinsbeitrag. Für Ehrenmitglieder ohne Bienen sind die externen Verbandspositionen vor Freigabe gesondert zu klären; die im Entwurf hinterlegten 0-Cent-Werte sind vorläufig und begründen keine bestätigte IVR- oder DIB-Befreiung. Ehren mit Bienen vorläufig regulärer Verbandstarif (DIB/Rechtsschutz wie ordentlich), sofern beim Verband keine abweichende Einstufung bestätigt ist; eine solche Einstufung ist gesondert mit dem Verband zu klären. Keine automatische Einstufung allein anhand einer Nullmeldung. #94 muss vor Forderung/Verbandsmeldung tatsächliche Völkerfreiheit und die geltende Verbandseinstufung prüfen; widersprüchliche positive Völkerzahl bei nichtimkerndem Typ ist zu klären. Die persönliche Zuordnung ist kein neuer Verwaltungsbereich. Beispiele: ordentlich mit 10 Völkern 62,88; Ehren mit 10 Völkern 50,88; passiv 37,50; Ehren ohne Bienen 0,00 (Entwurfsstand mit offenen externen Positionen). Maschine: data/fee-defaults-2027.json (Schema 4). Kein Ersatz der Freigabe.

## Jahresprozess
1. Beitragsjahr öffnen, Vorjahr kopieren, Tarife und Stichtag/Fälligkeit/Nachmeldefrist prüfen und freigeben. Pflichtbetrag unbekannt blockiert Freigabe. Freigabe mit Beschluss/Quelle/Autor.
2. Mitgliederbestand und wirksamen Mitgliedschaftstyp am relevanten Stichtag sowie passende Völkerrevision ermitteln. Fehlend != null Völker (explizite 0). Fehlende Pflichtmeldungen blockieren betroffene Abrechnung; Erinnerung und Fehlerliste.
3. Pro Mitglied Vorschau mit Positionen, Empfänger, Fixbetrag + Anzahl Völker * Völkersatz, optionalen Optionen und Summe. Beispiel Vollmitglied 10 Völker: 12 + 33,28 + 10 * 1,76 = 62,88 EUR, ohne zusätzliche Kreisabgabe oder Zusatzversicherung.
4. Berechtigte Person prüft und erzeugt genau eine Basisabrechnung je Mitglied/Jahr; Positionen, Tarifversion, Typversion und Völkerrevision werden unveränderlich gespeichert. Fälligkeit, Forderung, eindeutige Zahlungsreferenz und Benachrichtigung.
5. Nachmeldungen/Korrekturen, unterjähriger Eintritt/Austritt, Befreiungen oder Sonderfälle nach bestätigter Regel als nachvollziehbare separate Anpassungen. Keine automatischen negativen Beträge oder Erstattungen ohne Prüfung. Kein Überschreiben bereits freigegebener Abrechnungen.
6. Mitglied sieht eigene Jahresabrechnung, Zahlungen und Restbetrag; gemeinsame Zahlungsverwaltung für Überweisung, Bar und nach Freigabe PayPal. Einzug per SEPA später separat.
7. Kassierer sieht offene Forderungen, Zahlungen und Abgaben nach Empfänger und Gruppe, inklusive Kreisrückvergütung, Nachmeldungen und Export. Vereinsinterne Einnahmen vs. Weiterleitung an Verband/Versicherung separat; keine automatische externe Zahlung.

## Rechte
fees.catalog.manage, fees.schedule.approve, fees.assessments.generate, fees.assessments.adjust, fees.read_all, fees.export, fees.remittances.manage; bestehende payments.* für Zahlungen. Eigene Abrechnung für Mitglied. Rechte einzeln oder über frei pflegbare Rollen; Vorstandstitel allein verleiht keine Rechte. Protokollierung sämtlicher Freigaben und Korrekturen. Kritische Änderungen optional Vier-Augen-Freigabe nach Vereinsentscheidung.

## Offene Fachfragen
Datum/Beschluss der 12-EUR-Erhöhung, formale Freigabe der mitgeteilten sechs Tarife, externe Verbandstarife für die rein lokale Ehrenmitgliedschaft (insbesondere Ehren ohne Bienen) und Völkerfreiheit passiver Mitglieder, unterjähriger Eintritt, Nachmelde- und Fälligkeitsfristen, Zahlungs-/Buchführungsprozess. Historische 2020-Ordnung nennt vollen Jahresbeitrag bei unterjährigem Ein-/Austritt und 30 Tage nach Aufnahme für Neumitglieder; Aktualität prüfen.

## Typbasierte Beitragsregeln
Mitgliedschaftstypen sind administrierbar und versioniert; local_fee_exempt für Ehrenmitglieder initial true, für ordentlich/passiv false. Die Befreiung gilt ausschließlich für LOCAL_CLUB; IVR, DIB, Versicherungen und andere Abgaben werden unabhängig nach bestätigter Verbandsgruppe und Tarif berechnet. Die rein lokale Ehrenmitgliedschaft ist kein IVR-/DIB-Ehrenstatus; keine pauschale DIB-/IVR-Befreiung aus Ortsvereins-Ehrenstatus. Bei Befreiung explizite 0-Cent-Position mit Grund und Typversion ausweisen. Typregeln und Jahrestarife müssen konsistent sein; widersprüchliche Konfiguration blockiert Freigabe. Neue Typen können mit eigenen Tarifen und Flags konfiguriert werden. Unbekannte Pflichtregeln blockieren betroffene Abrechnung. Historie bleibt unverändert.

## Abhängigkeit und offene Fälle
#94 setzt #61 voraus (gemeinsame Forderungs-/Zahlungsbasis v0.3). Sondertarife, Erlass, unterjähriger Eintritt, Überzahlungen und fehlende Meldungen nach BUSINESS_RULES.md B02–B04/B09; ohne bestätigte Pflichtregel keine verbindliche Abrechnung. Kein zweites Ledger; Korrekturen, Guthaben und Abgaben getrennt.

Die verbleibenden Fragen zu B02–B04/B09 (formale Beschlussgrundlagen, nicht durch die Auftraggeberfestlegung 26.12.2026 geklärte Sondertarife/Verbandstarife und Fälligkeitsfragen) werden anhand des Demo-Stands mit dem zuständigen Organ geklärt; B09 ist derzeit nicht softwarerelevant. Die rein lokale Ehrenmitgliedschaft und die Typzuordnung der beiden Ehrenvarianten sind durch Owner-Präzisierung 26.12.2026 geklärt. Entwurfstarife und synthetische Abrechnungen beider Ehrenstatus-Varianten sind vor der Freigabe zulässig; keine verbindliche Forderung, keine automatische doppelte Befreiung und kein Produktivtarif ohne beschlossene Policy und Freigabe.

Satzung 17.03.2019 (§1, §3, §6, §7): Geschäftsjahr Kalenderjahr, Ortsbeitrag durch Mitgliederversammlung, Ehrenbefreiung nur Ortsverein, regulärer Austritt zum Jahresende bei drei Monaten Frist; keine anteilige Rückerstattung bei unterjährigem Erlöschen, fälliger Beitrag und offene Verpflichtungen bleiben. Beitragsrückstand lässt Mitgliedsrechte ruhen, nicht Mitgliedschaft automatisch erlöschen; genaue operative Folgen siehe B03. Historische Beitragsordnung zum unterjährigen Eintritt bleibt hinsichtlich aktueller Gültigkeit ungeklärt.

#92 Implementierung: Migrationen fees.0001/0002 legen Katalog, Gruppen, Jahresversionen, Tarifpositionen, historisierbare Gruppenzuordnung und Audit an. 2027 Version 1 bleibt Entwurf mit unbekannten Fristen, unbekanntem Fördergruppentarif und dokumentierten Quellen. Die 5 EUR sind ausschließlich historischer Hinweis; die Kreisrückvergütung wird nicht als eigene Forderungsposition erzeugt. Zusatzversicherungen sind als deaktivierte, noch keiner Gruppe zugewiesene Tarifvorlagen erfasst. Eine spätere Auswahl darf nur je bestätigter Gruppe und höchstens eine Variante je Optionsgruppe enthalten. Für ausdrücklich mit 0 Cent je Volk bestätigte Tarife ist keine Völkerzahl erforderlich; ein positiver Völkersatz braucht eine tatsächliche Meldung. Keine Freigabe oder Forderung aus der Vorschau. Die rein lokale Ehrenmitgliedschaft ist durch Owner-Präzisierung 26.12.2026 geklärt; die Typbefreiung wird nicht auf externe Abgaben übertragen.

#93 erster Implementierungsschritt: atomare lokale Jahresfreigabe (fees.approval), erneute Validierung unter Schreibsperre, getrennte Berechtigungen, unveränderliche freigegebene Versionen, Audit mit Autor, Beschluss, Quelle, Daten und Grund. Keine Forderungserzeugung. Lokale Tests und Portalabnahme ausstehend.

#93 Portal: Vereinsverwaltung / Beitragsverwaltung; Jahresversionen (anlegen, kopieren, Rahmendaten, Tarifpositionen, Vorschau, Freigabe), Katalog (Empfänger, Gruppen, Arten), Euro-Eingabe mit exakten Cent und expliziter Unterscheidung leer/0. Gemeinsame Tabellen, Status, Pagination und Audit; freigegebene Versionen nur lesbar. Dropdowns der Katalogpflege zeigen maximal 1000 aktive Einträge je Kategorie plus den bestehenden ausgewählten Eintrag; bei größerem Katalog ist eine Suchauswahl nachzurüsten. Keine Echtbetriebsfreigabe. Lokale Abnahme ausstehend.

## Auftraggeberentscheidung 16.12.2026 – Beitragsmatrix statt Verbandsgruppenverwaltung
Für neue und noch nicht freigegebene Jahrestarife sind ausschließlich die vorhandenen konfigurierbaren Mitgliedschaftstypen die operative Beitragsdimension. Beitragsarten als Zeilen, Typen als Spalten, Jahres-/Völkerbetrag direkt editierbar, optionale Beiträge je Typ aktivierbar; keine zweite Stammdatenverwaltung. Bestehende Verbandsgruppen und zugehörige Positionen bleiben als historische Referenz erhalten, werden nicht in neue Berechnungen einbezogen und sind nicht mehr administrierbar im Portal. Bereits freigegebene Versionen behalten ihre bisherige Semantik. Die bisherige FULL-Vorlage wird ausschließlich für den unveränderten 2027-Seed als ausdrücklich vorläufiger Vorschlag für ordentlich übernommen; passive und Ehren-Verbandsbeträge bleiben offen. Bestehende Typwerte und individuell gepflegte Quellen bleiben erhalten. Abweichende externe Sondertarife sind mit dem Vorstand zu klären, nicht automatisch aus dem Ortsvereinstyp ableiten. #94 muss die neue Typmatrix verwenden, keine implizite Verbandsgruppenzuordnung. Migration 0003 ist wegen Bestandserhalt vorwärtsgerichtet; kein destruktiver Downgrade.

#93 Aktualisierung nach Vorsitzendenmitteilung: fees.0004 ergänzt fehlende Standard-Typbeträge im initialen 2027-Entwurf, erhält bestehende Beträge und genehmigte Versionen. Unveränderte ungenutzte Zusatzbeitragsarten deaktiviert, nicht gelöscht; individuelle Katalogänderungen und aktiv verwendete Positionen bleiben zur Prüfung erhalten. Die Standardmatrix enthält sechs Zeilen. Der Quellenvermerk der unveränderten Vorlage wird ersetzt; eigene Hinweise bleiben bestehen. Historische Implementierungsabschnitte oben sind keine aktuellen Tarifanweisungen.

## Offizielle IVR-Beitragsordnung 2027 (Nachtrag 16.12.2026)
Quelle: Richtlinien-fuer-Beitraege-und-Beitragsordnung-2027_IVR2304.pdf, S. 1–2, vom Vorsitzenden bereitgestellt. Sechs Grundbeiträge unverändert; sieben freiwillige Tarife:

| Option | Jahresbetrag (EUR) | Leistung |
|---|---:|---|
| IGV-Zusatz Option 1 | 2,00 | Je Volk, besetzte Beute und Ernte 150 EUR; je Ableger 50 EUR; Inventar/Vorräte 175 EUR. |
| IGV-Zusatz Option 2 | 4,50 | Je Volk, besetzte Beute und Ernte 200 EUR; je Ableger 50 EUR; Inventar/Vorräte 175 EUR. |
| Ergänzungsversicherung Stufe I | 20,00 | Schadenssumme bis 5.000 EUR. |
| Ergänzungsversicherung Stufe II | 30,00 | Schadenssumme bis 10.000 EUR. |
| Ergänzungsversicherung Stufe III | 40,00 | Schadenssumme bis 20.000 EUR. |
| Ergänzungsversicherung Stufe IV | 60,00 | Schadenssumme bis 30.000 EUR. |
| Ergänzungsversicherung Stufe V | 80,00 | Schadenssumme bis 40.000 EUR. |

IGV-Standard: 120 EUR je Volk, besetzte Beute und Ernte; 50 EUR je Ableger; 175 EUR Inventar/Vorräte. Zusatzbeträge pro Mitglied/Jahr. Je Optionsgruppe höchstens eine Variante, beide Gruppen unabhängig; keine automatische Wahl/Buchung. Entwurf nur ordentlich angeboten. Passiv laut IVR ohne Völker/Versicherungsschutz. Die lokale Ehrenmitgliedschaft ist kein IVR-/DIB-Ehrenstatus: Für Ehrenmitglieder mit Bienen sind die Optionen im Entwurf wie ordentlich vorgesehen, für Ehrenmitglieder ohne Bienen deaktiviert; Beträge sind hinterlegt. Die IVR-Ordnung weist für IVR-/DIB-Ehrenmitglieder mit Völkern 27,50 EUR IVR und 2,20 EUR Rechtsschutz aus, ohne Völker mit anerkanntem Antrag 0 EUR IVR/Rechtsschutz; Jugendtarif 7,80 EUR IVR + 2,20 EUR Rechtsschutz. Solche Verbandsehrenstatus sind von der rein lokalen Ehrenmitgliedschaft getrennt zu behandeln. Keine automatische Änderung der lokalen Typen oder sechs Grundbeträge: B02-Tarife und externe Einstufung klären. Fördermitglieder nicht mit passiven IVR-Mitgliedern gleichsetzen.

Verbandsmeldestichtag 01.01.2027, Verbandszahlung bis 31.03.2027 bei fristgerechter Meldung, Nachmeldung von Neuaufnahme und Völkererhöhung spätestens 30.09.2027. Interne Meldeschluss-/Zahlungsfristen separat. Vorstandsfunktionen im IVR-Meldeexport berücksichtigen. Keine automatische Übermittlung.

#94: Mitglied wählt pro Beitragsjahr Standard/Option 1/Option 2 sowie keine/Stufe I–V, dynamisch aus genehmigten Tarifen, ohne Vorauswahl. Preise/Leistungen, ausdrückliche Bestätigung, Zeitstempel, Typ-/Tarifversion, wirksames Datum, Status (beantragt/geprüft/gemeldet), Audit und Bestätigung. Kassenwart darf auf dokumentierten Wunsch für Offline-Mitglieder erfassen. Nur tatsächlich berechtigte und bestätigte Optionen abrechnen; keine Deckungszusage durch Portalwahl. Nach Freigabe geprüfte Korrekturposten; IVR-Meldung und Abführung (#95/#96). Keine externen Meldungen/Forderungserzeugung in #93.

## Aktualisierung nach Präzisierung der Ehrenmitgliedschaft
Die frühere Annahme 'Zusatzoptionen nur ordentlich' und die bisherigen drei Typ-/Tarifwerte sind durch den obigen Vorschlag überholt. Migration members.0031 benennt nur den unveränderten bisherigen Ehren-Seed um und ergänzt den neuen Typ mit ungeprüfter Befreiungsregel. fees.0006 passt unveränderte Entwurfstarife an, erhält individuell gepflegte Werte und freigegebene Tarifversionen. Owner-Präzisierung 26.12.2026 bestätigt die rein lokale Ehrenmitgliedschaft (kein IVR-/DIB-Ehrenstatus) und die Zuordnung `HONORARY` (aktiv, mit Bienen) / `HONORARY_NO_BEES` (passiv, ohne Bienen); Mitgliedsbeschreibungen und der Quellenvermerk werden entsprechend klargestellt. Kein produktiver Einsatz vor Bestätigung der Verbandseinstufung; #94 muss einen Nullbetrag ohne unnötige Zahlungsforderung abbilden.


#93 Freigabehinweise: Die Ortsvereinsbefreiungsprüfung nennt den betroffenen Mitgliedschaftstyp, den Beitragsstichtag und unterscheidet fehlende wirksame Typregel, nicht gesetzte Befreiung und Tarifwiderspruch. Bei passendem Typrecht führt ein Direktlink zur Typregel; andernfalls bleibt der Grund sichtbar. Keine Änderung der Freigabebedingungen oder Stammdaten. Lokale Prüfung ausstehend.

#89/#93 Integration: Der Direktlink auf Typregeln erfordert ausschließlich membership_types.manage im jeweiligen Scope. Der frühere Altcode membership_types.approve wurde vor Go-live mit accounts.0029 entfernt; synthetische Altzuordnungen wurden bereinigt, RoleAuditEvent-Historie bleibt unverändert. Die separate Jahrestarif-Freigabe und deren Konsistenzprüfung bleiben unverändert. Laufzeitprüfung offen.

## Manuelle Zahlungen und Spenden (Auftraggeber 16.12.2026)
Nur tatsächlich vereinnahmte Beträge buchen; herausgegebenes Wechselgeld ist kein Zahlungseingang. Überzahlungen bleiben standardmäßig unzugeordnetes Mitgliedsguthaben. Ein ausdrücklich als Spende erklärter Teil wird getrennt und unveränderlich am Zahlungseingang dokumentiert, ist nicht auf Forderungen anrechenbar und wird nicht automatisch aus Guthaben umgewidmet. Reine Spenden ohne Mitgliedskonto (auch anonym) sind zulässig; kein künstlicher Mitgliedsdatensatz. Rückbuchungen müssen den Spendenanteil ausdrücklich angeben, ändern den ursprünglichen Beleg nicht und dürfen weder Guthaben noch Spendenanteil überschreiten. Beträge in Cent; bestehende Zahlungen erhalten bei Migration 0 Cent Spendenanteil. Provider-Zahlungen unverändert, keine automatische Auszahlung oder Spendenbescheinigung. Bedienoberfläche, Objektberechtigungen und fachliche Abnahme sind separat nachzuweisen.

## Sammelabrechnung (#94)
Berechtigter Kassenwart (global fees.assessments.generate plus members.read/manage im jeweiligen Objektumfang) prüft in Jahresmeldungen die Erstabrechnung für alle abrechnungsbereiten Mitglieder des Jahres oder eine explizite Teilmenge. Vorschau ohne Schreibzugriff; bestätigte Auswahl an Benutzer, Jahr, Tarif-/Typ-/Meldungs-/Auswahlrevisionen und Beträge gebunden (30 Minuten). Änderungen seit Vorschau werden übersprungen; erneuter Aufruf ist idempotent. Einzigartige Basisabrechnung je Mitglied/Jahr und eindeutige Ledger-Referenz bleiben Datenbanksicherungen; gleiche Sperrreihenfolge und Fachlogik für Einzel- und Sammelerstellung. Begrenzter Umfang von 250 Mitgliedern/10.000 Tarifpositionen je Sammelvorschau, keine stillschweigende Teilabrechnung bei Überschreitung. Kein Echtbetrieb vor Freigabe. Ehren ohne Völker mit vollständiger externer Befreiung bleiben bis zum nachgewiesenen Fachentscheid blockiert. Keine automatische Nachbelastung durch eine bloße Meldung.

## Nachmeldungen und Korrekturen
Vor Basisabrechnung wird die neueste gespeicherte Meldung verwendet. Danach bleibt die Basis unverändert. Neue Völkerrevisionen erzeugen Prüfbedarf, keine automatische Forderung. Globales fees.assessments.adjust plus members.read/manage im jeweiligen Objektumfang erlaubt die dokumentierte Korrektur. Originale Tarifpositionen werden mit der neuen Völkerzahl berechnet, nur die Differenz zum letzten abgerechneten Gesamtbetrag gebucht, einschließlich 0-Cent-Prüfnachweis. Eindeutigkeit (Abrechnung, Völkerrevision), eindeutige Ledger-Referenz und Sperren verhindern doppelte Korrekturen. Vorhandene Forderung wird per separatem Ledger-Korrekturposten ergänzt; bei bislang 0 EUR ist für einen positiven Betrag eine eigene Forderung nötig. Bestehende Fälligkeit bleibt unverändert (keine neue Frist erfunden). Minderbeträge dürfen nicht unter bereits zugeordnete Zahlungen führen; keine automatische Erstattung oder Umbuchung. Geänderte Tarif-/Typ-/Versicherungsgrundlagen, ungeklärte oder überschrittene Verbandsnachmeldefrist sowie Sonderregeln bleiben in fachlicher Prüfung. Das Dashboard zeigt Aufgaben für das jüngste fällige Meldejahr; andere Jahre bleiben über die Jahresauswahl zugänglich. Neue Rechte werden nicht automatisch vergeben.

Die Sammelabrechnung zeigt in der Bestätigung pro Mitglied die vollständigen vorbereiteten Tarifpositionen mit Empfänger, Berechnungsbasis, Einzelbetrag und getrennten Pflicht-/Optionszwischensummen. Gesamtübersicht und Mitgliedssummen stammen ausschließlich aus denselben vorbereiteten Positionen wie die signierte Freigabe; keine neue Tarifabfrage oder Berechnung im Template. Mitgliedschaftstyp, gemeldete Völkerzahl (fehlend bleibt fehlend), Tarifversion, Melderevision, Auswahlbestätigung und Fälligkeit sind sichtbar. Die Liste enthält nur die zu bestätigende Auswahl, nicht erneut alle übrigen Mitglieder. Bestehende Sperren, Rechte, Bestätigung und Idempotenz bleiben unverändert.

Die Einzelabrechnung zeigt die vollständige Aufschlüsselung für die gespeicherte Meldung direkt im Mitgliedsdetail. Die signierte Vorschau gilt 30 Minuten und bindet das Konto, Mitglied, Meldejahr, die geprüften Mitgliedschafts-, Tarif-, Völker- und Versicherungsgrundlagen sowie die Beträge. Dazu zählt auch die angezeigte Satzungszuordnung des Mitgliedschaftstyps. Bei Änderungen wird der aktuelle Stand erneut angezeigt und muss ausdrücklich bestätigt werden, auch wenn die Summe gleich geblieben ist. Bis dahin entstehen weder Forderung, Verrechnung, PDF noch Buchungsnachweis. Der normale Formular-POST mit anschließender Seitenanzeige genügt: Die Vorschau enthält keine interaktiv zu ändernden Eingaben, und die Buchung wird nie automatisch wiederholt. Die bestehende Portalaufgabe für offene Jahresabrechnungen gilt bis zur tatsächlichen Buchung weiter. Keine neue Aufgabe oder Migration.

## Priorisierung 16.12.2026
#95-base (v0.3): eigene aufgeschlüsselte Abrechnung, PDF auch für Offline-Mitglieder, sicherer individueller Mailauftrag für Erst-/Korrekturabrechnung über vorhandene Outbox, Versand-/Fehlerstatus, keine doppelte Nachricht bei Replay, konfigurierbare Vereinsbankverbindung und offene Beiträge. Fehlende Mailadresse/kein Konto als Offline-Fall, keine Deckungszusage. #95 (v0.4): Zahlungserinnerungen und Nachhaltung. #96-base (v0.3): nachvollziehbare Verbandsmeldungen inkl. Vorstandsfunktionen, Nachmeldungen und Empfängersummen aus historisierten Positionen, Abführungen getrennt von Mitgliedszahlungen; Abweichungen und unvollständige Fälle sichtbar. #96 (v0.6): vollständiger Soll/Ist-Abgleich und Finanzexport. Keine Abhängigkeit von PayPal/Bankimport, keine automatische externe Übermittlung oder Zahlung. Format, tatsächliche Abführungswege und Datenschutz vor Echtbetrieb klären.

#95-base/#96-base: Eigenes Beitragskonto und Jahresdetail aus gespeicherten Abrechnungen und Ledger-Salden; Verbandsauswertung über aktuelle abgerechnete Positionssnapshots (letzte Korrektur ersetzt für die Darstellung die Basis, keine Doppelzählung). Vorläufig nur wirtschaftliche Empfänger, keine Übermittlungs-/Zahlungsbestätigung, keine vollständige Verbandsmeldeliste. PDF, Mail, Erinnerungen, Melde-/Abführungsnachweise und Exporte bleiben separat abzunehmen.

Ergänzung: #95-base PDF und eigene Abrechnung, lokale asynchrone Mailereignisse je Basis/Korrektur; keine Wiederholung nach Outbox-Retention, nur verifizierte synthetische Empfänger. #96-base CSV der finanziellen Positionsauswertung und manuelle externe Nachweise mit Belegreferenz, Datum, Empfänger, Betrag (nur Abführung), Akteur und finanzieller Momentaufnahme. Keine tatsächliche Überweisung/Übermittlung. Vollständige personenbezogene Verbandsmeldeliste, Soll/Ist je bestätigtem Abführungsweg, Bankdatenkonfiguration und Erinnerungsregeln bleiben abzunehmen.

Personenbezogener Meldestand: Getrennt vom finanziellen Nachweis wird nach expliziter Prüfung der angezeigte Datenstand mit ausgewähltem Mitgliedschaftsstichtag und tatsächlichem externem Meldedatum unveränderlich dokumentiert. Aktive und ruhende Mitgliedschaften am Stichtag, einschließlich später im Jahr aufgenommener Mitglieder, werden berücksichtigt; fehlende Völker- und Versicherungsangaben bleiben unbekannt. Die Auswahl ist keine Deckungszusage; Funktionen bleiben unbekannt und werden nicht aus Rollen abgeleitet. Die Vorschau ist kein historischer Wiederaufbau eines früheren Datenbankzustands: Nur exakt tatsächlich gemeldete Angaben dürfen bestätigt werden. Änderungen seit der Vorschau verhindern die Speicherung. Es erfolgen weder Versand noch Zahlung. Ein revisionssicherer Korrekturpfad für Erfassungsfehler bzw. tatsächlich extern korrigierte Meldungen fehlt. Migration `fees.0019` ergänzt neue Snapshot-Tabellen; `fees.0020`/`0021` ergänzen ausschließlich die offene Antragsrücknahme und Replay-Schutz.

Auftraggeberentscheidung #96-base: Voll- und Teilmeldungen sind zu unterscheiden; eine Teilmeldung ändert ausschließlich ausdrücklich enthaltene Mitgliedsfälle, Abwesenheit ist keine Abmeldung. Vergleichsbasis ist der letzte belegte Stand je Meldejahr und tatsächlichem Empfänger; bei mehrdeutiger Basis oder Reihenfolge bleibt der Vergleich offen. Für historische Angaben sind gespeicherte Snapshots oder geeignete Originalbelege erforderlich. Lokale Erfassungskorrekturen und tatsächlich extern erfolgte Korrekturen benötigen getrennte, belegte und auditierte Ereignisse mit unverändertem Original; die lokale Korrektur ändert den externen Stand nicht. Amtsfunktionen bleiben unbekannt und ihre fachliche Abnahme offen.

**Umsetzungsstand:** Die Wahlprojektion verwendet die zuletzt lokal gespeicherte Jahreswahl statt deren Erfassungszeit als vermeintliches fachliches Stichtagskriterium. Sie ist weiterhin eine heutige Arbeitsprojektion ohne historische Rekonstruktion oder Versicherungszusage. Migration `fees.0022` ergänzt Meldungsart und expliziten Vorgänger; bestehende Meldungen bleiben unbekannt. `fees.0023` ergänzt die Bestätigung der Originalprüfung und einzelne Abdeckungsbeziehungen; bestehende Meldungen und Snapshot-Zeilen behalten ihre bisherigen Werte. Nach Eingabe von Meldedatum und Belegreferenz folgt eine abschließende Bestätigung. Die Signatur bindet Konto, Jahr, Vorschauangaben, ausgewählte Mitgliedsfälle und die konkret bestätigten Altberichte. Getrennte lokale und externe Korrekturereignisse bleiben offen. Keine fachliche oder produktive Freigabe.

Offene Jahresmeldungsänderungsanträge kann der ursprüngliche Antragsteller vor einer Entscheidung ausdrücklich und auditiert zurücknehmen. Eine bereits entschiedene Meldung wird dadurch nicht geändert. Ein stabiler Formularschlüssel verhindert, dass ein verspäteter Replay des ursprünglichen POSTs den zurückgenommenen Antrag erneut eröffnet; eine neue bewusste Einreichung erhält einen neuen Schlüssel. Ob eine andere berechtigte Verwaltung den Rücknahmewunsch eines Offline-Mitglieds dokumentieren darf, ist noch fachlich zu bestätigen.

Verbandsauswertung: Anzahl der Mitgliedspositionen ist ein Drilldown zur jeweiligen historischen Positionsidentität (Empfänger, Tarifposten-ID, Label). Die globale Finanzleseberechtigung gilt auch für Details. Paginierte Mitgliederliste mit gebuchter Völkerzahl, Rechenbasis, Betrag, letztem Abrechnungsstand und PDF-Beleg; gleiche begrenzte Snapshot-Projektion wie Summen, keine ungeprüften Nachmeldungen oder doppelte Basis-/Korrekturzählung. Keine personenbezogenen Detaildaten in den aggregierten Nachweis-Snapshots.

Der Positionsdrilldown öffnet direkt unter der angeklickten Tabellenzeile (lokales JS, bedarfsweiser GET eines geschützten HTML-Fragments, interne Pagination ohne Seitenwechsel). Beim Zuklappen werden die personenbezogenen Details aus dem DOM entfernt und laufende Anfragen abgebrochen. Jede Öffnung prüft die Berechtigungen erneut; kein clientseitiger Daten-Cache. Der direkte Link dient nur als barrierearmer Fallback ohne JavaScript. Keine Mitgliederdetails in der initialen Summenansicht.

## Tarifaktionen im Portal
Entwürfe können über „Ansehen / Bearbeiten“ in der Detailansicht einschließlich Beitragsmatrix bearbeitet werden; ohne Schreibrecht heißt die Aktion „Ansehen“. Kopieren ist für ein anderes Beitragsjahr; eine neue Version eines freigegebenen Mitgliedschaftstyp-Tarifs erzeugt einen nicht freigegebenen Entwurf für dasselbe Jahr über die bestehende Kopier- und Auditlogik. Stichtage, Fälligkeit und Beschluss sind neu zu prüfen. Freigegebene Stände und vorhandene Abrechnungssnapshots bleiben unverändert.

#95-base/#95: Versionierte Vereinsbankverbindung und Erinnerungsregeln unter Finanzen → Beitragszahlungen; Standard ohne Bankdaten und ohne Erinnerungen. Archivierte PDFs behalten ihre historische Bankangabe, neue Fassungen speichern die beim Ausstellen gültige Zahlungsinformation; aktueller Portalstand bleibt getrennt. Zahlungserinnerungen vor/nach Fälligkeit aus offenen Ledger-Forderungen, manuelle Nachhaltung und Versandverlauf ohne weitere Forderung oder Mahngebühr. Externe Versandnachweise korrigierbar mit unverändertem Original, Neubenachrichtigung nach dokumentierter Klärung getrennt vom sicheren Retry. Siehe PAYMENT_FLOW für Fristfenster, Rechte und offene Abnahmegates.
# Verbandsmeldungen: Vergleichsbasis

Die abschließende Bestätigung zeigt „Vollmeldung“ oder „Teilmeldung“ und die externe Belegreferenz der geprüften Basis-Meldung an. Liegt keine Basis vor, steht dort „Keine“.

Eine ausdrücklich bestätigte Vollmeldung ersetzt den bisherigen Vergleichsstand.
Eine Teilmeldung enthält ausschließlich einzeln ausgewählte, als neu oder geändert ausgewiesene
Personen; nicht enthaltene Personen bleiben im bisherigen Stand erhalten und
werden nicht als Abmeldungen interpretiert. Für bestehende Ketten muss der
aktuelle Kopf für denselben tatsächlichen Empfänger ausgewählt werden. Alte
Meldungen unbekannter Art bleiben lesbar. Ohne bestätigte Abdeckung oder bei
uneindeutiger Kette bleibt der Vergleich offen. Es findet keine externe
Übertragung statt.

Auftraggeberentscheidung 18.12.2026: Eine berechtigte Person darf eine erste
bekannte Vollbasis nach Prüfung des Originals der tatsächlich übermittelten
vollständigen Meldung bestätigen, auch wenn noch keine Altberichte vorliegen.
Die erste Vollvorschau ohne Altberichte zeigt alle enthaltenen Daten und weist
„Keine Vergleichsbasis“ aus, ohne die Fälle als neu zu zählen.
Externe Referenz, Stichtag, tatsächliches Meldedatum, prüfende Person und
Erfassungszeit werden gespeichert. Die Abdeckung jedes offenen Altberichts
muss einzeln bestätigt werden und erscheint im Fachprotokoll. Ein offener
Altbericht desselben Jahres und Empfängers kann nur von einer später
eingereichten Vollmeldung abgedeckt werden; bei gleichem Datum fehlt eine
eindeutige Reihenfolge. Unbekannte Altmeldungen werden nicht umklassifiziert.
Eine neu hinzukommende unberücksichtigte Altmeldung öffnet den Vergleich erneut.
Eine weitere geprüfte Vollmeldung kann den Vergleich wiederherstellen, wenn
sie am aktuellen Kopf ansetzt und alle offenen Altberichte abdeckt.

Referenz und Bestätigung dokumentieren eine Erklärung der prüfenden Person,
keinen unabhängigen kryptografischen Nachweis von Empfang oder Inhalt. Der
Digest erkennt Änderungen an den lokalen Vorschau-Daten. Ein Original wird
derzeit nicht hochgeladen oder gespeichert. Der gespeicherte Status bezeichnet
die Einreichung.
Empfängertexte werden nicht automatisch zusammengeführt. Teilmeldungen betreffen
ausgewählte vollständige Mitgliedsfälle; Feldpatches und Abmeldungen werden
nicht unterstellt. Amtsfunktionen bleiben unbekannt.

Die erfassende Person bestätigt den Abgleich direkt im vorhandenen Formular;
die native Einzelauswahl und der anschließende Serverabgleich brauchen keine
Live-Abfragen. Die begrenzten Vorschau- und Vergleichstabellen stehen gemeinsam
auf einer Seite. Nach korrigierbaren Eingabefehlern bleiben Auswahl und
Eingaben im Formular, solange die geprüfte Vorschau aktuell ist. Weder
Mitgliedsauswahl noch Altberichtabdeckung werden über die URL weitergegeben.
Aus offenen Altberichten allein entsteht keine Portalaufgabe:
Erst eine tatsächlich eingereichte Vollmeldung samt Original ermöglicht die
optionale Dokumentation durch eine berechtigte Person.

## Integrität und Grenzen personenbezogener Verbandsmeldungen (#96)

Bekannte gespeicherte Voll-/Teilmeldungen ohne Snapshot-Nachweis können durch
eine global für `payments.manage` und Mitgliederverwaltung berechtigte Person
einzeln manuell attestiert werden. Die Person muss alle Berichtsmetadaten,
gespeicherten Zeilen/Felder und Abdeckungsbeziehungen gegen das tatsächliche
externe Original prüfen. Alle Zeilen werden gemeinsam und vollständig angezeigt
(maximal 250 Zeilen und 2 MiB Prüfansicht); vor der Anzeige signiert das Portal
den exakten Stand. `prepare` und `save` müssen genau diesen Erst-Stand erneut
bestätigen; Änderungen erfordern einen ausdrücklichen Neustart der vollständigen
Prüfung und werden nicht still neu signiert. Referenz und Originalumfang werden
erfasst; die Zeilenanzahl muss exakt übereinstimmen. Abweichungen,
unvollständige/beschädigte oder fachlich unmögliche Daten, veraltete
Bestätigungen, unbekannte Berichtstypen und bereits attestierte Datensätze
bleiben gesperrt. Die Aktion ändert keine gespeicherten Berichtszeilen oder
sonstigen Meldungen. Sie ist eine menschliche Attestierung, keine unabhängige
Portalverifikation, keine Annahme durch den Verband und kein Beleg dafür, dass
ein fehlendes Original tatsächlich vollständig war. Bei fehlendem Original oder
Zweifel keine Attestierung vornehmen; der Verlauf bleibt blockiert.

Eine gespeicherte bekannte Meldung ist nur vergleichbar, wenn Anzahl, exakter
Payload-Digest, Digestversion, Schlüsselkennung und sämtliche Felder jeder
Snapshotzeile zusammenpassen. Der Digest bindet die nach Mitglied-ID sortierten
gespeicherten Snapshotwerte; er rekonstruiert keine historischen Daten. Aktuell
ist ausschließlich Digestversion 2 zugelassen. Ein beschädigter oder nicht
prüfbarer Bestand sperrt Vorschau, Vergleich und Nachmeldung; die Detailansicht
bleibt lesbar. GET verändert weder Daten noch Nachweise.

Ein neu bestätigter Bericht wird innerhalb einer Datenbanktransaktion zunächst
als unbekannter, nicht attestierter Zwischenstand angelegt. Erst nach dem
Schreiben der begrenzten Snapshotzeilen werden Berichtstyp, Vorgänger und
vollständiger Integritätsnachweis gemeinsam festgeschrieben; Audit und alle
Schreibvorgänge rollen bei Fehlern gemeinsam zurück. Datenbank-Constraints
verhindern unvollständige als „geprüft“ markierte Nachweise sowie einzelne
NULL-/Nicht-NULL-Felder. Die Kampagnensperre serialisiert Schreibvorgänge.
Ein Bericht darf höchstens 250 Fälle enthalten, eine Empfänger-/Jahreshistorie
höchstens 250 Berichte und 5.000 Snapshotzeilen. Geprüft wird der resultierende
Gesamtumfang; es gibt keine stille Abschneidung. Bei ausgeschöpfter oder bereits
überschrittener Grenze bleibt die Erfassung gesperrt und muss fachlich
dokumentiert geklärt werden.

Migration `fees.0024` ergänzt nullable Integritätsfelder, ohne alte Zeilen zu
verändern oder Nachweise nachzustempeln. `fees.0025` kennzeichnet alle bereits
vorhandenen Berichte als ungeprüften Altbestand; `unknown`, bekannte Berichte
und deren Snapshotzeilen bleiben unverändert erhalten. Bekannte Altberichte
ohne Integritätsnachweis sind absichtlich nicht vergleichbar. Ein passender
heutiger Datenbankstand beweist nicht, welche Daten historisch tatsächlich
gemeldet wurden. Bekannte Altberichte ohne Integritätsnachweis bleiben bis zum
expliziten vollständigen externen Originalabgleich nicht vergleichbar. Die
manuelle Attestierung dokumentiert ausschließlich diesen Abgleich durch die
berechtigte Person; unbekannte oder unklare Berichte bleiben gesperrt.

### Schlüsselrotation, Backup und Restore

Digest v2 verwendet HMAC-SHA256 über die sortierte vollständige Zeilenmenge
und den unveränderlichen Berichtskontext: Bericht-ID und Kampagnen-ID
(die ID ist zugleich das Berichtsjahr),
Empfänger, Typ, Vorgänger, Stichtag, tatsächliches Meldedatum, Referenz, Akteur,
Erstellzeit, Originalprüfung, Anzahl, Schlüssel-ID sowie sortierte
Altberichts-Abdeckungslinks. Ein leeres Snapshotset wird ebenso gebunden.
Abgedeckte Altberichte werden dabei mit ihrer eigenen unveränderlichen
Identität und Belegmetadaten gebunden.
Ein Vertauschen von Zeilen/Nachweis zwischen Berichten, Empfängern, Jahren oder
Ketten sowie Kontext-/Abdeckungsänderungen macht die Prüfung ungültig.
Der Digest verwendet einen eigenständigen
Mitgliedermeldungs-Integritätsschlüssel, nicht Django `SECRET_KEY` oder dessen
Fallbacks. Der Bericht enthält Digestversion und nicht geheime Schlüssel-ID;
kein Schlüsselmaterial wird in Datenbank, Audit oder Logs abgelegt. Die
Laufzeitkonfiguration `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS` ist eine geordnete,
kommagetrennte Liste `id:64-stellige-kleinschreibung-Hexbytes`; der erste
Eintrag signiert neue Nachweise, alle Einträge prüfen vorhandene Nachweise.
IDs sind kanonische Kleinbuchstaben-ASCII-IDs der Form
`[a-z0-9][a-z0-9_-]{0,15}` und müssen eindeutig sein. Es findet kein Trimmen,
Unicode-Normalisieren oder stilles Umwandeln statt. Ein fehlender/leer
konfigurierter Schlüsselring lässt den Produktionsstart scheitern; Tests
verwenden einen isolierten synthetischen Schlüssel, lokale Installationen
erzeugen einen eigenen zufälligen Schlüssel mit `make init`. Das Setzen eines
neuen ersten Eintrags bei Beibehaltung der alten IDs ermöglicht die Rotation
ohne Änderung von Django-Session-, MFA- oder Mail-Schlüsseln.

Der Schlüsselring muss außerhalb der Datenbank und des Codes in einer
genehmigten, zugriffsbeschränkten Laufzeitkonfiguration gesichert werden.
Backups der Konfiguration/Schlüssel gehören verschlüsselt und getrennt von
Datenbank- und Medienbackups zur Recovery-Kopie. Das Produktions-Compose
verlangt `DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS`; tatsächliche Provisionierung,
Custody, Verschlüsselungsverfahren und Wiederherstellung sind noch nicht
qualifiziert. Produktion/Restore bleiben hierfür gesperrt, bis der Owner den
externen Secretstore-/Recovery-Prozess freigibt und eine Wiederherstellung
erfolgreich geprüft wurde. Bei fehlender Schlüssel-ID wird fail-closed
abgebrochen; kein Ersatzdigest und kein Neuberechnen.

Für Rotation den neuen Schlüssel als ersten Eintrag ergänzen und alte Schlüssel
bis zum Ablauf aller abhängigen Berichtsnachweise behalten. Für das Entfernen
eines Schlüssels muss nachgewiesen sein, dass keine aufzubewahrenden Nachweise
seine ID tragen. Nach jeder Rotation und jedem Restore müssen eine alte
synthetische Kette, neue Erfassung, Detailansicht eines `legacy`-Falls und
Fehlerschlüssel-Sperre auf isoliertem PostgreSQL geprüft werden.

### Begrenzte manuelle Attestierung bekannter Altberichte

Für bekannte, strukturell konsistente Voll- und Teilmeldungen ohne
Integritätsnachweis gibt es einen einzelberichtbezogenen Portalpfad zur
menschlichen Attestierung (siehe oben). Jede Meldung muss separat mit ihrem
tatsächlichen externen Original abgeglichen werden. Eine noch nicht attestierte
Nachbar-Meldung verhindert diesen Einzelabgleich nicht; bis sämtliche für den
Verlauf nötigen Meldungen und Abdeckungen gültige Nachweise haben, bleiben
Vergleich und Nachmeldung des Verlaufs gesperrt. Die Attestierung eines
Einzelberichts verifiziert weder andere Meldungen noch die Kette als Ganzes.

Der Portalpfad repariert oder importiert keine Daten und kann fehlende,
widersprüchliche, beschädigte oder fachlich unmögliche Inhalte nicht
attestieren. Stimmen Original und gespeicherter Stand nicht vollständig
überein, fehlt das Original oder besteht Zweifel, ist abzubrechen; es gibt
keinen stillen Datenabgleich, kein Neuberechnen, keine manuelle SQL-Reparatur
und keine automatische Attestierung. Korrekturbedarf bleibt ein separater,
gesperrter Vorgang und erfordert einen ausdrücklich genehmigten, auditierten
Korrekturpfad mit frischer Berechtigung/MFA und fachlicher Prüfung.

Diese manuelle Portalbestätigung ersetzt weder unabhängige HMAC-Schlüssel-
Custody noch Backup-/Restore-Qualifikation. Produktion und Restore bleiben
gesperrt, bis der separate Secretstore-/Recovery-Prozess freigegeben und
erfolgreich geprüft wurde; Details stehen unter „Integrität und Grenzen“ sowie
in `OPERATIONS.md`. Ein erfolgreicher Einzelabgleich erteilt keine
Produktionsfreigabe.

## Kassen-/Finanzintegration (#66/#66-cash/#67; synthetische Annahmen; B09 derzeit nicht softwarerelevant, B03/B05 fachlich durch Auftraggeberfestlegung 26.12.2026 geklärt und am 26.12.2026 umgesetzt)

Die Verbandspositionen aus abgerechneten Beitragssnapshots (effektive Korrekturabrechnung, ohne Ortsvereinsbeitrag) fließen aggregiert in das Kassierer-Dashboard und den vollständigen Finanzexport ein: Soll je wirtschaftlichem Empfänger, Ist aus dokumentierten manuellen Abführungsnachweisen (`AssociationEvidence`, nur `remittance`), Offen = Soll − Ist (Überzahlung sichtbar und formatiert). Die Gruppierung nutzt den historischen Empfänger aus dem unveränderlichen Abrechnungs-/Korrektur-Snapshot (normalisiert für Groß-/Kleinschreibung/Leerraum, keine Auflösung über den heutigen `FeeItem.recipient`), sodass Groß-/Kleinschreibung und Leerraumvarianten zusammenfallen, ein späterer Katalog-Empfängerwechsel aber historische Soll-Positionen nicht verschiebt; Abführungsnachweise werden in SQL je Schreibweise begrenzt aggregiert (>400 Schreibweisen oder >100 Empfänger → fail-closed statt unvollständiger Summe), Auswertungsgrenzen oder unbekannte Meldejahre liefern „unbekannt“ statt einer unvollständigen Summe. Dashboard-Kennzahlen zu Forderungen/Guthaben stammen zentral aus `payments.balances` und werden in SQL aggregiert; Verbandsüberzahlungen werden im Export getrennt ausgewiesen und nicht mit offenen Positionen anderer Empfänger verrechnet, Beitragssnapshot und Abführungen sind stichtagsbezogen. Der Export autorisiert Basis- und Exportrecht frisch in einer eigenen, unter `RoleControl` serialisierten Transaktion vor dem Export-Snapshot; Export und Audit laufen danach atomar in einer PostgreSQL-`REPEATABLE READ`-Transaktion. Ein Widerruf nach Abschluss der Autorisierungstransaktion wirkt auf Folgeanfragen, nicht mehr auf den laufenden Export. Strukturierte Mitglieds-/Kontakt-/Spender-/Bankdaten und `CashEntry.counterparty` werden nicht exportiert, Freitextfelder sind als operatorgepflegte Geschäftsdaten begrenzt dokumentiert. Keine automatische Meldung, Überweisung oder Zahlung. Details: `docs/FINANCE_CASHBOOK_IMPLEMENTATION.md`.
