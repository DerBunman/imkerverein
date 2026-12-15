# Modulverträge

Monolith, PostgreSQL, keine zusätzlichen Dienste. Schnittstellen und Migrationseigentum vor Parallelentwicklung vereinbaren; keine zwei Agenten an denselben Migrationen.

| Vertrag | Eigentümer | Konsumenten |
|---|---|---|
| AuthZ/QuerySet-Scope, trusted actor/member/object context | accounts #39 | alle Views/API/Dateien/Exporte/Feeds/Navigation |
| Membership/Office/Colony effective-dated snapshot | members #36/#89/#43 | Beiträge, Bestellungen, Geräte, Events, Statistik |
| Receivable/Payment/Allocation | payments #61 v0.3 | #94, #54, spätere Provider #58–63, Bank #126, Kasse #66 |
| Durable job/outbox | notifications #45/#47 v0.3 | Einladungen/Anträge, Erinnerungen, Zahlungen, Jahresablauf |
| Portal navigation/dashboard adapters | #166/#41/#123 | alle Fachmodule |
| Rich text, media and typed internal links | website #31-core/#33; UI-Verfeinerung #166 | CMS #31, Rundschreiben #48, spätere Fachziele |
| Gemeinsame Status-/Publikations-/Form-Komponenten | website #166 | alle Module mit entsprechendem Workflow |

Finanzbasis #61 vor Beitrags- und Bestellmigrationen: stabile source key, Mitglied, Fälligkeit, Währung/EUR, exakte Cent, unveränderliche Forderungspositionen und Korrekturen, eindeutige Zahlung/Allocation/Refund-Identität, atomare Buchung, Sperren, Audit, offene Salden ableiten. Mehrfachzuordnung, Teilzahlung, Überzahlung/unzugeordnetes Guthaben, Rückbuchung, Erstattung und Storno ohne Überschreiben; unklare Fälle zur autorisierten Prüfung, keine automatische Auszahlung/Erlass. Provider-Adapter kennen Ledger, Ledger kennt keinen PayPal-spezifischen Vertrag; Provider-Capture/Events und Integrationstests #59/#60/#63 v0.6. #94 und #54 nutzen dieselbe API, keine zweite Buchungstabelle. Abgaben an Verband getrennt von Mitgliedszahlungen.

Jobs: transaktionale Outbox in derselben DB-Transaktion wie fachliches Ereignis, erst nach Commit verarbeitbar; eindeutiger fachlicher Dedup-Key, Zeitplan UTC/Anzeige Europe/Berlin, begrenzte Batches/Laufzeit/Versuche, Lease/Lock und Wiederanlauf nach Crash, Backoff, Dead-letter/manueller Retry, Status/Fehler redigiert, Cleanup nach freigegebener Frist. Externe Seiteneffekte bei unklarem Ausgang nach Möglichkeit idempotent abgleichen; SMTP kann keine Exactly-once-Zustellung garantieren, keine blinden Wiederholungen bei unklarem Versand, dokumentierte Duplikatrisiken. Gemeinsamer Scheduler (kein Redis/Celery), keine Jobs während konsistenter Backup-Schreibpause.

Dashboard/Navigation: Modul registriert stabile Route/Label/Gruppe, serverseitig autorisierte Abfrage und optional persönliche Frist/Status/Aktionslink; getrennte persönliche und aggregierte Vorstandsdaten, Berechtigung vor Aggregation; keine sensiblen Details aus unberechtigten Summen, keine Platzhalter. Adapter mit Modulrelease, keine Import-Abhängigkeit auf zukünftige Apps; deaktiviertes Modul fehlt. Linkresolver aus #33 prüft Zielrechte separat, GET führt keine Mutation aus.

Listen/Exporte: gemeinsamer Policy-Adapter, Filter vor Pagination und Aggregation; gleiche fachliche Filter für Export, eigene Exportberechtigung, Audit, begrenzte Rows/Dateigröße, CSV-Formelschutz. Stabile Sortierung und keine privaten Metadaten über Suchvorschläge/Fehler.

UI-Komponenten: vorhandene Portal-Templates, Statuslabels mit Symbol/Klartext, Tabellen und Aktionsleisten wiederverwenden. Bei Publikationsworkflows die Aktion mit aktuellem Status oben neben dem gespeicherten Stand rendern; fachliche Freigabe- und Berechtigungsprüfung bleibt im jeweiligen Service. Identität ist eine direkt wirksame Einstellung, keine eigene Publikationsstufe. Rich-Text-Konsumenten übernehmen die gemeinsame Werkzeugleiste und das validierte Schema; Ausgabe-/Zieladapter und Medienrechte bleiben kanalspezifisch (insbesondere E-Mail #48).

Grundrollen-Vertrag (#34 → #39): `MEMBER` ist eine Vorlagenkennung, keine Berechtigungsentscheidung. #39 besitzt den realen Mitgliedschaftsadapter und die ausdrücklich konfigurierte automatische Rollenzuweisung mit Herkunft, Audit, Eintritt/Wiedereintritt und Entzug; #44 und weitere Module konsumieren die zentrale Policy, keine parallele Rechteverwaltung. Nichtprivilegierte allgemeine Downloads erlauben Passwort-only mit explizitem Recht, sensible und administrative Aktionen behalten ihre jeweilige MFA-/Objektpolicy.

Kontakt #34: `website.contact.deliver()` ist lokaler synchroner Adapter mit festem Testempfänger, kein produktiver Outbox-Ersatz. #45/#47 übernehmen den zentralen Versandvertrag, produktive Empfängerkonfiguration, Zustell-/Retry-Verhalten, Datenschutz/Retention und Freigabe; kein Auto-Reply aus unbestätigter Eingabe. Rate-Limit nutzt bestehende DB-Buckets mit eigenem Action-Key.

Kontakt-Konfiguration (Owner-Freigabe 15.12.2026): #45 implementiert unter Webseitenverwaltung → Kontakteinstellungen eine separat berechtigte, MFA-geschützte und auditierte Konfiguration: ein oder mehrere validierte Empfänger, Aktivierung/Deaktivierung, editierbarer Bestätigungstext; optional konfigurierbare Anliegen mit Empfängerzuordnung und festem Standardempfänger als Fallback. Empfänger ausschließlich serverseitig aus freigegebener Konfiguration, keine frei übermittelten Adressen, keine Offenlegung von Empfängerlisten, kein Auto-Reply. Fehlende/ungültige Konfiguration verweigert Annahme. #47 bindet das Formular an die persistente Outbox an, bestätigt nur erfolgreich gespeicherte Annahme (nicht Zustellung), behandelt Wiederholungen und Fehler nach zentralem Vertrag; keine blinden Wiederholungen bei unklarem SMTP-Ausgang. SMTP-Zugangsdaten bleiben außerhalb der Inhaltsverwaltung. Keine echten E-Mails vor Freigabe; lokale Mailpit-Tests, Datenschutz/Retention und Missbrauchsschutz bleiben Pflicht.
