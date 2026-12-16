# UI-/UX-Konsolidierung – Umsetzung und Abnahme

Status 16.12.2026: erste systemweite Implementierungsrunde auf feature/62-payment-hardening; keine visuelle Freigabe. UI-Q01–11 bleiben für alle bestehenden und neuen Ansichten verbindlich.

## Implementiert, lokal zu prüfen

- Gemeinsame Kennzahlen, Formularfelder, leere Zustände, Vergleichsraster, Status und Copy-Interaktionen.
- Mitgliederlisten, Zahlungsauswahl, Beitragskatalog, Mitgliedschaftstypen, Dokumente, Rollen-Personenauswahl sowie CMS/News: progressive Live-Suche und Pagination; vorhandene serverseitige GET-Filter und Fallback.
- Mitgliedereinladungen: Auswahl über Seiten, sichtbare Empfängerliste und bestehendes serverseitiges Limit.
- Beiträge und Finanzen: gefilterte Zahlungssummen, Salden, detaillierte Abrechnungen, Guthaben-Drilldown, Sammelabrechnungsauswahl, rein lesende serverseitige Buchungsvorschauen.
- Mitgliederprofil, Jahresmeldungen, Mitgliederdetail, Änderungswünsche, Historie, CSV-Import-/Exportformulare, Rollenformular und Kontakteinstellungen: strukturierte Informationsdarstellung; Import-Auswahlzähler.
- Website-Verwaltung: Seiten-Suche/Archivfilter, News-Statusfilter und Suche in öffentlichen sowie internen Nachrichten.

## Noch offen (kein Abschluss behauptet)

- Echte Browserabnahme sämtlicher geänderter Ansichten und Rollen, 360 px bis Desktop, Tastatur/Fokus, sichtbare Fehler-/Leerzustände und JS-deaktivierter Fallback; öffentliche Themes und weitere vorhandene Ansichten visuell abgleichen.
- Live-Listen verwenden zunächst den autorisierten vollständigen GET-Response und übernehmen nur das markierte Fragment. Tatsächliche Payloads, Query-Budgets und Laufzeiten messen; bei Bedarf dedizierte Fragmentantworten. Keine zusätzliche Frontend-Abhängigkeit.
- Vorhandenen Verbands-AJAX-Drilldown bei weiteren geeigneten Einsatzfällen konsolidieren; native Details für bereits geladene Daten bleiben zulässig.
- Rollen-/Rechtefilter vertiefen, Vorschau ungespeicherter öffentlicher Profiländerungen sowie vollständige Exportvorschau prüfen und ergänzen; sonstige verbleibende Formulare und Detailseiten anhand UI-Q01–11 nachziehen.
- Regressionstests und bestehende Qualitätsprüfung lokal ausführen; erst nach Freigabe CI. Keine Abnahme allein aus Quellcode ableiten.

## Lokale Prüfreihenfolge

1. Aktualisieren, Migrationen des gesamten Branchs anwenden und bestehende Make-Prüfung ausführen.
2. Finanzen: Zahlungsliste filtern, buchen/zuordnen/umbuchen/rückbuchen, Vorschau mit tatsächlicher Buchung vergleichen. Negative Beträge, überschrittenes Guthaben, parallele Änderungen, fehlende Rechte und CSRF prüfen.
3. Mitglieder: Live-Suche schnell ändern, Seiten wechseln, Empfängerauswahl über Seiten und Filter testen, Limit prüfen, CSV-Vorschau mit Konflikten und optionalen Änderungen testen.
4. Beiträge/Jahresmeldungen/Verbandsabgaben: Auswahlsummen, Einzelpositionen, Korrekturen und Meldestatus prüfen.
5. Rollen, Dokumente, CMS, Nachrichten, Kontakte: Suche/Filter, Pagination, Rücknavigation, Rechtewechsel sowie direkte URLs prüfen.
6. Alle Ansichten: schmale und breite Fenster, Tastatur, vergrößerte Schrift, Fehler bei Netzabbruch, ohne JS sowie mit anderen Vereinsfarben. Keine personenbezogenen Testdaten veröffentlichen.

Dieser Meilenstein ist erst abgeschlossen, wenn die offenen Punkte umgesetzt und die realen Prüfergebnisse dokumentiert sind.
