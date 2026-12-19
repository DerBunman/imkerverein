# ADR-0021: Historische Kalenderrechte und Versandsperre nach Restore

Status: Lokaler Implementierungsstand #49; unabhängige Prüfung der Korrekturen bestätigt; vollständige Abnahme und betriebliche Freigabe offen.

## Historische Rechte

Ein späterer öffentlicher Zustand belegt keine Freigabe älterer Daten. Deshalb gilt pro Vorkommen für Historie und Zustellungen die strengste nachgewiesene Zielgruppe zusammen mit dem aktuellen objektbezogenen Verwaltungsrecht und MFA. Die PostgreSQL-Funktion `events_history_scope` ist `STABLE`: sie wertet die unveränderte Auditfolge in derselben Lesesicht aus, aus der die Abfrage die geschützten Zeilen liefert. Dies gilt separat für Zählung und Ausgabe; bei parallelen Änderungen kann eine Seite weniger Einträge enthalten. Die Reihenfolge folgt den unter `RoleControl` vergebenen Audit-IDs. Unbekannte Zielgruppen, fehlende oder inkonsistente Übergänge und ein Widerspruch zu Revision oder aktuellem Stand geben keine Daten frei. Die Funktion erkennt keine nachträgliche konsistente Fälschung der gesamten Datenbank. Bei fehlender Evidenz keine stillen Korrekturen. Die verborgene Serienrevision wird nur aus historisch sichtbaren und verwaltbaren Vorkommen gebildet. Die optimistische Prüfung vergleicht nur die tatsächlich betroffenen Schreibziele mit dieser sichtbaren Revision; fremde verborgene oder nicht betroffene Vorkommen lösen keine Veraltung aus. Ein Schreibziel oder gewähltes Vorkommen außerhalb dieser Sicht wird fail-closed abgelehnt; die Serienseite bleibt dann lesend.

## Rückmigration

Die Guards von `events.0016` und `events.0015` laufen in Rückreihenfolge vor dem ersten Schemaabbau und sperren die Termin- und Erinnerungstabellen exklusiv. Mit vorhandenem Kalenderbestand bricht ein Rollback auf `events.0013` dadurch ohne Schemaänderung ab. Ohne Termine und Erinnerungen bleibt die Rückmigration möglich. PostgreSQL-DDL ist je Migration atomar, nicht über die gesamte Migrationskette; eine später nach `0016` ergänzte rückwärts ausführbare Migration könnte vor dem Guard abgebaut werden und muss einen eigenen frühen Guard mitbringen. Direkte Datenbankänderungen am Migrationsverlauf oder manuelles DDL umgehen diese Grenze.

## Messung

Eine lokale synthetische PostgreSQL-Messung mit 100 Vorkommen ergab rund 2–4 ms für die Zählung und 5–7 ms für 20 Auditzeilen; mit je rund 100 Einträgen pro Vorkommen rund 11–13 ms bzw. 23–26 ms. Das ist eine Momentaufnahme im Testcontainer, kein Lastnachweis; echte Bestände und Webbrowserabnahme bleiben offen.

## Versandsperre

Alle aktuellen Einreihungen und der letzte Versandabschnitt halten die Sperrzeile mit `FOR SHARE` bis zum Transaktionsende. Die Aktivierung wartet unter `RoleControl` auf exklusiven Zugriff, sperrt dann die Wiederholung der betroffenen Aufträge. Ein Postgres-Trigger verweigert auch älteren Anwendungen `pending` und `sending`, wenn die Sperre aktiv ist oder die Zeile fehlt. Das lokale SMTP-Backend schützt direkte Django-Aufrufe. Bei einem abgebrochenen Versand bleibt die zuvor separat gespeicherte Lease maßgeblich; kein automatischer erneuter Versand bei unbekanntem Ergebnis.

Der lokale Restore ersetzt die Sperrtabelle ohne deren archivierte Daten in derselben Transaktion wie die Aufträge. Bis zur Initialisierung der Sperre ist damit keine Freigabe vorhanden. Der Versionswechsel auf `notifications.0004` mit bestehendem Datenbestand verlangt eine manuelle Prüfung; eine automatische Rückmigration der Datenbanksperre ist ausgeschlossen. Es gibt keine zusätzlichen Anwendungsrechte. Die ausdrückliche Bestätigung ist an die aktuelle Sperre und das isolierte lokale Profil gebunden. Wer uneingeschränkten Zugriff auf Shell, Datenbank oder Transport besitzt, kann diese Grenze außerhalb des Programms umgehen. Kein Nachweis eines externen Abgleichs oder einer unabhängigen Freigabe. Alte Direktversender, bereits laufende SMTP-Versuche, andere Checkouts und ältere Archive erfordern separate betriebliche Isolation. Näheres in [OPERATIONS](../OPERATIONS.md).
