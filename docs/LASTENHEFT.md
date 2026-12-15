# Lastenheft – Imkerverein Brohltal 2.0
Stand: 2026-12-14 | Entwurf v0.1 | Vorstandsbeschluss ausstehend

## Ausgangslage und Ziele
Bestehende Informationsseite: https://sites.google.com/site/kreisimkerverbandahrweiler/imkerverein-brohltal. Die bisherige Website soll durch einen modernen, mobil nutzbaren, selbst pflegbaren Auftritt ergänzt bzw. nach Freigabe ersetzt werden. Mitgliederverwaltung, Termine, Sammelbestellungen und Zahlungen sollen auf einer gemeinsamen Datenbasis zusammengeführt werden. Vereinsgröße ca. 60–100 Mitglieder als Planungsannahme laut Projektauftraggeber; technisch mit Wachstumsspielraum planen. Zielgruppen: Öffentlichkeit, Interessierte, Mitglieder (auch ohne Onlinekonto), Vorstand, Kassierer, Redaktion, Bestellwart, technischer Betrieb.

## Muss-Anforderungen (MVP)
| ID | Anforderung | Akzeptanz |
|---|---|---|
| L-01 | Öffentliche Website: Start, Geschichte, Ziele, Vorstand, News, Termine, Kontakt, Mitglied werden, Downloads, Impressum und Datenschutz | mobil und per Tastatur nutzbar; berechtigte Redaktion pflegt Inhalte komfortabel im WYSIWYG-Editor ohne Code |
| L-02 | Mitgliederverwaltung: Nummer, Name, Anschrift, Kontakt, Eintritt/Austritt, Status, Beitragsgruppe, erforderliche Verbandsdaten, frei pflegbare Mitgliedschaftstypen mit Historie (initial ordentlich/passiv/Ehrenmitglied), jährliche Völkerzahlen mit Korrekturhistorie | Import mit Vorschau, Dublettenprüfung, manuelle Anlage, Änderungsprotokoll; Mitgliederliste aus Datenbank, CSV/XLSX/PDF |
| L-03 | Registrierung per Einladung oder genehmigtem Aufnahmeantrag; Konto optional | E-Mail-Verifikation, Vorstand prüft Antrag, genau ein Mitglied entsteht; kein Login-Zwang für Mitgliedschaft |
| L-04 | Mitgliederportal mit Profil, allgemeinen internen Downloads, persönlichen Dokumenten, Bestell- und Zahlungshistorie, internen Terminen | allgemeine Downloads nur für berechtigte aktive Mitglieder; persönliche Daten ausschließlich eigene; Änderungswünsche für amtliche/stabile Stammdaten genehmigbar |
| L-05 | Öffentliche, Mitglieder- und Vorstandstermine; ICS-Export | Sichtbarkeit zuverlässig getrennt; Redaktion kann Termine pflegen |
| L-06 | Sammelbestellungen für Winterfutter, Gläser, Mittelwände etc. | Kampagnen, Produkte, Einheiten, Fristen, positive Mengen, Mindestmengen/Staffeln, verbindliche Preise; nach Frist keine unerlaubten Änderungen |
| L-07 | PayPal Checkout und Überweisung/Barzahlung als Alternative | Zahlung automatisch eindeutig zugeordnet; verifizierte Webhooks; manuelle Zuordnung mit Audit; Rückerstattung nachvollziehbar |
| L-08 | Lieferantenbestellung, Wareneingang, Abholung und Abrechnung | Mengenliste pro Produkt, Abholliste pro Mitglied, offene Beträge, Gebühren und Erstattungen exportierbar |
| L-09 | E-Mail und Benachrichtigungen | Einladungen, Bestellbestätigung, Zahlungsstatus, Fristen, Abholinfo; Versandstatus; keine Empfängerlisten offenlegen |
| L-10 | Rollenbasierte Administration | Frei pflegbare Vereinsrollen (inkl. Grundrolle Mitglied, Vorsitzender, 2. Vorsitzender, Schriftführer, Kassenwart, Gerätewart), kombinierbare Rollen und individuell zugewiesene granulare Rechte; least privilege |
| L-11 | Datenschutz, Sicherheit, Betrieb | MFA für privilegierte Rollen, HTTPS, Backup/Restore, dokumentierte Löschfristen, keine Echt-Daten in Entwicklung |
| L-12 | Inhaltliche Migration und Abnahme | Inhalte/Rechte geprüft, Vorstand geschult, Pilotbetrieb und dokumentierter Go-live |

| L-13 | Geräteinventar und Geräteverleih | Gerätewart verwaltet Einzelgeräte, Reservierung, Ausgabe, Rückgabe und Leihhistorie; keine Doppelbelegung; eigene Ausleihen und Verfügbarkeit im Portal |
| L-14 | Öffentliche Mitgliederprofile | Standardmäßig privat; globales Opt-in und einzeln widerrufbare Feldfreigaben, öffentliche Ansicht ohne sensible Verwaltungsdaten |

| L-15 | Jahresbeiträge und Verbandsabgaben | Pflegbare Jahres- und Völkerbeiträge, Beitragsgruppen, optionale Versicherungen, jährliche Freigabe und Abrechnung mit Historie, Nachmeldungen und Abgabenübersicht; Mitglied sieht eigene Forderungen und Zahlungen |

## Soll / Kann nach MVP
Teilnehmeranmeldung mit Kapazität/Warteliste und Erinnerungen sowie private widerrufbare Kalenderfeeds sind MVP (EPIC-07). Nach MVP: freiwilliger Honigfinder; Schwarmhilfe mit Datenschutz und Moderation; Imkerpatenschaften; Einsteigerwissen und offizielle Hornissen-Meldestellen; internes Schwarzes Brett ohne Zahlungsabwicklung; PWA-Installation. Jahresbeiträge berechnen und verwalten im MVP; automatisierter SEPA-Lastschrifteinzug erst nach gesonderter Klärung. Digitale Stockkarten nicht Bestandteil des MVP.

## Erweiterung redaktioneller und späterer Anforderungen (#108)
- MVP (L-01/L-12): News und Seiten über einen komfortablen WYSIWYG-Editor mit Überschriften, Formatierung, Listen, Tabellen, Links, Bildern (Drag-and-drop, Alternativtext, Bildunterschrift), Titelbild und Anhängen pflegen. Entwurf, Vorschau, Veröffentlichung (auch terminiert), Archivierung, Historie/Wiederherstellung; öffentliche, Mitglieder- und Vorstandsinhalte getrennt. Rechte zur Bearbeitung und Veröffentlichung unabhängig vergeben. Vereinsname, Untertitel, Logo, Favicon und Titelbild getrennt vom Erscheinungsbild administrierbar und bei ausdrücklichem Speichern bzw. einzelnem Upload direkt wirksam; nur aktuell verwendete Vereinsbilder vor Löschung schützen. Farben, Schriften und öffentliche Navigation mit separatem Designentwurf, Vorschau und Veröffentlichung. Kontaktdaten und Rechtstexte administrierbar; Rechtstexte nur nach Freigabe. Gemeinsamer UI-Vertrag mit Dashboard als Login-Ziel, klaren Statusanzeigen und Veröffentlichungsaktionen oben im Statusbereich (UI_GUIDELINES.md). Redaktion und spätere Rundschreiben nutzen denselben Editor.
- Soll nach MVP: Bildergalerien (#109), öffentlicher freiwilliger Newsletter mit Bestätigung und Abmeldung (#110), XLSX-Mitgliederimport auf vorhandenem Importprozess und vollständige dokumentierte Datenportabilität (#111). Bestehende Rundschreiben, Honigfinder, Profile und Marktplatz bleiben erhalten.
- Soll nach MVP: Schnittstellen zum Imkerverband Rheinland klären (#112); kontrollierter Abgleich freigegebener Daten (#114) nur mit dokumentiertem Zugang und Datenschutzfreigabe, andernfalls Exportfallback. Keine doppelte manuelle Pflege freigegebener Vorstandsdaten und Termine soweit technisch möglich.
- Soll nach MVP: Wiederverwendbare Vereinsinstanzen (#113), getrennte Datenhaltung und gemeinsamer Code; Vereinsregeln administrierbar, keine hartcodierten Brohltal-Regeln. Öffentliche Lizenzierung, Support und Drittbetrieb separat beschließen.

- MVP (L-01): Redaktion kann aus News und Vereinsseiten externe URLs sowie interne Ziele (Seiten, andere News, Termine, Dokumente, konkrete Sammelbestellungen, Geräteverleih, Völkermeldung, eigene Beitragsübersicht und später Honigfinder) über einen Linkdialog auswählen, als Textlink oder Aktionsbutton mit frei wählbarer Beschriftung. Öffentliche, Mitglieder- und Vorstandsinhalte getrennt; Verlinkung erweitert niemals Zielberechtigungen. Nicht mehr verfügbare Ziele werden verständlich behandelt. Linkgrundfunktion ab v0.2.0, fachliche Ziele mit jeweiligem Modulrelease.

## Fachliche Regeln
Mitgliedschaftsart (ordentlich/passiv/Ehrenmitglied), Mitgliedschaftsstatus, Vereinsamt, Berechtigung und Benutzerkonto sind getrennt. Wechsel der Mitgliedschaftsart mit Gültigkeitszeitraum historisieren; Satzung bestimmt Rechte, Beiträge und Pflichten. Ehrenmitgliedschaft mit Verleihungsdatum und optionalem Beschlussverweis erfassen; Ehrenmitglieder sind laut Projektauftraggeber vom Ortsvereinsbeitrag befreit. Stimmrecht und Verhältnis zu ordentlicher/passiver Mitgliedschaft anhand der Satzung klären. Beide fachlichen Varianten (eigenständiger Typ oder zusätzliche historisierte Auszeichnung) technisch vorbereiten; die konkrete Regel bleibt bis zur Vorstandsvorführung offen. Völkerzahlen pro Meldejahr inkl. Revisionen, Meldedatum, Stichtag, Autor und Korrekturgrund; fehlende Meldung ist nicht null. Historische Jahresmeldungen bleiben nachvollziehbar. Öffentliche Profile und Feldfreigaben werden vom Mitglied selbst verwaltet, Standard aus, Widerruf unmittelbar in der Anwendung wirksam. Geräteverleih ist MVP. Bestellungen sind nur für Berechtigte; Organisatoren können offline Bestellungen erfassen. Zwei Preisverfahren: Fixpreis mit sofortiger Zahlung oder unverbindliche Mengenreservierung bis verbindlicher Preisfreigabe und ausdrücklicher Bestätigung. Zahlungs-, Bestell- und Abholstatus separat. Keine Veröffentlichung privater Kontakte oder Standorte ohne spezifische Freigabe. Vereinskonto statt persönlichem PayPal-Konto.

## Vorstandsentscheidungen (offen)
- Betreiber, Domain, Logo/Bildrechte, Impressum, Datenschutz, Verantwortlichkeiten.
- Satzung, Aufnahmeprozess, Beitragsordnung, Verbandsmeldungen und benötigte Felder/Exportformate; vorhandene Dateien noch vollständig prüfen.
- Bestellregeln: Verbindlichkeit, Fristen, Staffelpreis, Storno, Erstattung, Nichtabholung, Preis-/Steuerbehandlung und Gebühren.
- PayPal-Geschäftskonto, anwendbarer Tarif, Zahlungs-/Buchführungsprozesse und alternative Zahlungsmethoden.
- Aufbewahrung, Dienstleister, Wartungszuständigkeit, Support und Lizenzentscheidung; formelle Freigabe des Hostingbudgets und der Bestellung durch den Vorstand.

## Beitragswesen
Siehe MEMBERSHIP_FEES.md. Aktueller Ortsvereinsjahresbeitrag laut Projektauftraggeber 12 EUR (vormals 5 EUR ab 2020; Änderungsdatum noch offen). Ehrenmitglieder sind vom Ortsvereinsbeitrag befreit; keine rückwirkende Übernahme. Vorstand bzw. explizit Berechtigte pflegen Tarife, Zusatzposten und Freigaben.
Mitgliedschaftstypen sind im Adminbereich durch ausdrücklich Berechtigte anlegbar, umbenennbar, konfigurierbar und deaktivierbar; die drei bekannten Typen werden initial angelegt. Pro Typ sind fachliche Flags und Regeln (Ortsvereinsbeitrag befreit, Völkermeldung erforderlich, Stimmrecht, Zulässigkeit von Sammelbestellungen und Geräteausleihe, optionale Standard-Verbandsgruppe) pflegbar. Ungeklärte Regeln als offen kennzeichnen, nicht automatisch erlauben. Keine automatische Befreiung von Verbandsabgaben; Mitgliedschaftstypen ersetzen keine Rollen/Rechte und keine Einwilligung in öffentliche Profile. Änderungen versionieren, mit Gültigkeit und Audit; historische Abrechnungen unverändert.

## Wirtschaftlichkeit und Entwicklungsbetrieb (Muss)
- Zielplattform netcup VPS pico (1 vCPU, 1 GiB RAM, 30 GB SSD, deutscher Standort), vorbehaltlich Angebots- und Vertragsprüfung vor Bestellung. Zielbudget maximal 35 EUR/Jahr brutto für VPS und .de-Domain (Planwert 31,56 EUR); zusätzliche Backup-, SMTP- und Zahlungsgebühren separat transparent ausweisen und genehmigen lassen. Keine kostenpflichtige Infrastruktur während der Entwicklung voraussetzen.
- Vollständige lokale Entwicklung nach Git-Clone/Pull mit Docker Compose, synthetischen Testdaten, lokalem E-Mail-Fänger und simulierten Zahlungen; PayPal Sandbox optional. Keine produktiven Daten, Konten oder Cloud-Abhängigkeiten für Standardtests.
- Öffentliche Website und geschütztes Mitgliederportal gemeinsam auf einer kleinen, portablen Instanz; Sicherheit, Datenschutz, verschlüsselte externe Backups und Wiederherstellbarkeit nicht aus Kostengründen reduzieren. Keine Bestellung vor expliziter Pilot-/Hostingfreigabe G5a.

## Wartbarkeit und Datenerhalt (Muss)
- Reguläre Anwendungs-, Container- und Datenbank-Patchupdates sowie Neustarts dürfen bestehende Vereinsdaten, Medien, Historien und administrativ gepflegte Einstellungen nicht zurücksetzen. Updates müssen mit einem bestehenden repräsentativen synthetischen Datenbestand nachweislich funktionieren; notwendige Migrationen sind kontrolliert durchzuführen.
- Produktivdaten und Dateien bleiben unabhängig vom Lebenszyklus der Container erhalten. Sicherung vor jedem produktiven Release, tägliche verschlüsselte externe Sicherungen, getestete Wiederherstellung und dokumentierter Rückfallplan sind verbindlich. Fehlgeschlagene Sicherungen verhindern das Deployment.
- Abhängigkeiten über die kostenlose gehostete Mend Renovate Community App für dieses Repository pflegen; kein zusätzlicher Runner auf dem Vereinsserver, kein kostenpflichtiger Tarif ohne Genehmigung. Reguläre Updates bündeln, Sicherheitsupdates priorisieren. Wartungsarmer Betrieb mit LTS bzw. stabilen unterstützten Versionslinien und möglichst unveränderten Upstream-Komponenten. Kompatible Security-Updates sollen nach erfolgreichen, nachweislich verpflichtenden Tests automatisiert gemergt werden; normale Patch-/Digest-Updates sind als nachgelagerte Automatisierungsstufe vorgesehen. Produktivupdates erst nach erfolgreicher Pilotphase, getesteter Wiederherstellung und ausdrücklicher Freigabe der automatisierten Updateklasse; bis dahin keine unbeaufsichtigten Deployments. Major-/Breaking-Updates, unsichere Migrationen und fachliche Änderungen bleiben freigabepflichtig.


## Ergänzung Vereinsorganisation und Verwaltungsautomatisierung (#116)
### Muss bis MVP
- Persönliche Mitgliederübersicht (#41) und rollen-/objektberechtigte Vorstandsübersicht (#123) mit offenen Aufgaben, Fristen, Status, Mitglieder-/Völkerstatistik und direkten Aktionslinks; mit den verfügbaren Modulen wachsen. Keine fremden Daten oder unberechtigten Summen.
- Mitgliedschaftslebenszyklus (#39): Eintritt, Wechsel, Austritt, Wiederaufnahme, Archivierung, Kontosperrung und Entzug nicht mehr zulässiger Rechte; Historie/aufbewahrungspflichtige Daten erhalten, Offline-Mitglieder weiterhin möglich.
- Konfigurierbarer Jahresablauf (#124) für Völkermeldung, Beitragsentwurf, Bestellvorlagen, Erinnerungen und Jahresübersichten; keine automatische verbindliche Freigabe. Wiederkehrende Termine mit Ausnahmen/Absage (#49).
- Berechtigungsgefilterte Suche und persönliche Benachrichtigungszentrale mit Lesestatus (#125), druckoptimierte Ansichten; fachliche Aktionslinks gemäß CMS-Konzept.
- Kontoauszugimport CSV/CAMT (#126) mit Vorschau, Dublettenprüfung, eindeutiger Zuordnung und manueller Klärung; bestehende Finanzverwaltung nutzen. Zeitlich begrenzter Nur-Lese-Zugriff für Kassenprüfer (#127); erweiterte Jahresberichte nach MVP möglich. Keine Vollbuchhaltung und keine kostenpflichtige Bank-API.
- Datenschutzprozesse (#71): Auskunft, Export, Berichtigung, genehmigte Aufbewahrung, Löschung/Anonymisierung mit Freigabe. Amts- und Betriebsübergabe inkl. Recovery, Zuständigkeiten und technischer Zustandsübersicht (#77) vor Go-live testen.
### Soll nach MVP
- Sitzungen, Tagesordnung, Protokolle, Beschlussregister, Aufgaben und digitales Vereinsarchiv (#128/#129); Dokumentvorlagen, Mitglieds-/Aufnahme-/Teilnahmebestätigungen, Beitragsaufstellungen, Serienbriefe und PDF im Vereinsdesign (#130).
- Helferschichten, Lehrgänge und Teilnahmehistorie (#131), unverbindliche interne Umfragen (#132), Fachwissen/FAQ und redaktionell geprüfte offizielle Warnhinweise (#133), Verbrauchsmaterialverwaltung (#134).
- SEPA-Mandate und Dateiexport (#135) nur nach gesonderter fachlicher, rechtlicher und Bankfreigabe; keine automatische Live-Übermittlung.
- Versicherungsschadensmeldungen und digitale Stockkarten ausdrücklich außerhalb des Scopes; Versicherungsbeiträge und Verbandsabgaben bleiben Bestandteil des MVP.

## Konsolidierte Referenzen
MVP gemäß ROADMAP.md/roadmap.json; Portal gemäß UI_GUIDELINES.md, Fachregeln und offene Entscheidungen gemäß BUSINESS_RULES.md. #111 XLSX-Import und vollständige Portabilität nach MVP, bestehende CSV/XLSX/PDF-Exporte bleiben MVP. Offline-Mitglieder durch Berechtigte in allen fachlichen Modulen berücksichtigen. Keine digitalen Stockkarten oder Versicherungsschadensmeldungen.

Die offenen Vorstandsentscheidungen B01–B09 werden gesammelt anhand eines weitgehend fertigen synthetischen Demonstrationsstands v0.9 geklärt. Sie blockieren fachliche Freigabe und Produktivbetrieb, nicht die vorbereitende Entwicklung. Siehe BUSINESS_RULES.md.

Grundrolle „Mitglied“: zentral und frei pflegbare Grundrechte unabhängig von Amt und Mitgliedschaftstyp; spätere ausdrücklich konfigurierte automatische Zuordnung/Entzug im Mitgliedschaftslebenszyklus (#39). Allgemeine interne Vereinsdownloads mit Passwortanmeldung und Leserecht ohne verpflichtende MFA-Einrichtung; privilegierte Verwaltung, sensible Daten und bereits eingerichtete MFA behalten ihre Schutzregeln.
