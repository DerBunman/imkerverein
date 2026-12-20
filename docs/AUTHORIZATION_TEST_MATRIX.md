# Berechtigungsprüfung EPIC-02 (#29)

## Prüfumfang
Diese Abnahme betrifft ausschließlich den vorhandenen Identity-/Access-Control-Unterbau. Die Mitgliedschafts-, Objekt-, Export-, API- und Medienmodule sind noch nicht implementiert; synthetische Policy-Kontexte sind keine Bestätigung realer Objektberechtigungen. Die Rollenverwaltung ist weiterhin nur in der isolierten lokalen Entwicklungsumgebung verfügbar. Kein Go-live, keine Produktionsfreigabe und keine Freigabe G1–G5.

| Prüfung | Automatisierte Nachweise |
|---|---|
| Fester Katalog aller 20 Rechte | test_authorization_matrix.py: unabhängige Katalogmatrix, Direktrecht/Rolle, fehlende Rechte, anonyme Nutzer, falscher Benutzer, inaktive Mitgliedschaft, MFA, fehlende/falsche Objekt-/Eigentümerkontexte |
| Scope, Ablauf und Entzug | dieselbe Matrix: exakte Objekt-ID, kein Export aus Objektgrant, zukünftige/abgelaufene/widerrufene Rechte, inaktive Rolle |
| Amtsvorlagen, technische Admins | keine Rechte allein aus Amtsbezeichnung oder Django-Superuser |
| Aktuelle HTTP-Sitzung | allows_request prüft tatsächliche MFA, aktuellen Grant und Session-Hash; keine vom Browser gelieferten Wahrheitswerte |
| Existierende Verwaltungsrouten | test_authorization_endpoints.py: GET/POST-Matrix, anonym, gewöhnliches Konto, technische Admins, ohne MFA, außerhalb lokaler Umgebung, Delegationsrahmen, keine fremden Rollen/Grants |
| Schreibschutz | POST/CSRF, fremde und null-Origin, keine Teilvergabe, Audit-Rollback, Schutz zukünftiger Rollenzuordnungen |
| Recovery, Einladungen und MFA | vorhandene Tests #26/#27/#28/#85; test_mfa_concurrency.py: parallele Wiederverwendung desselben TOTP bzw. Recovery-Codes |
| Noch fehlende Schnittstellen | nur Nichtvorhandensein ausgewählter Django-Admin/API/Medien/Export-Routen (404), keine Aussage über spätere Endpunkte |

## Verbindliche offene Integrationsprüfungen
- EPIC-03/G1: veröffentlichte vs. Entwürfe, interne Inhalte, interne Links, Redaktions-/Publikationsrechte, Medienzugriff. Bis zur tatsächlichen Mitgliedschafts-/Objektanbindung dürfen interne oder privilegierte Funktionen nicht öffentlich zugänglich werden.
- EPIC-04/#39/G2: echter aktiver Member-/Membership-Adapter, eigener vs. fremder Datensatz, Offline-Mitglieder, Eintritt/Austritt, Widerruf von Rechten/Sitzungen/Einladungen, rollenbasierter CSV-Export mit Zeilenfilter. Produktive Rollenverwaltung und Einladungsvergabe erst nach autorisierter Zielkonto-/Mitgliedschaftsprüfung, delegierter Vergabe, Audit, Recovery-Initialisierung und Schutz des letzten Recovery-Admins bei Account-Lifecycle-Änderungen.
- EPIC-05–10/14/15: bei jeder tatsächlichen Route/API/Datei/ICS/Export einen positiven autorisierten und negativen anonymen, fremden, widerrufenen, abgelaufenen sowie ggf. MFA-losen Zugriff prüfen. Keine direkte Freigabe privater Dateien über den Proxy; nur geprüfte autorisierte Auslieferung. Filterung der Ergebnismenge vor Serialisierung/Export. Keine erfundenen Testendpunkte.
- EPIC-11/#13/G4: vollständige rollenübergreifende E2E-Matrix, unabhängiges Security Review, reale Proxy-/TLS-/CSRF- und Recovery-Tests, Last-/Restore-Tests, Audit und Datenbankrechte. Noch nicht vorhandene Endpunkte können jetzt nicht abgenommen werden.
- EPIC-12/#77/G5a/G5b: dokumentierte produktive Initialisierung und Übergabe, SMTP/Outbox, Schlüsselverwahrung und Totalverlust-Recovery mit menschlicher Freigabe.

Die lokalen synthetischen Testkonten und ihre Rechte sind keine echten Vereinsmitglieder. Für produktive HTTP-Geschäftsfunktionen ist `allows_request()` mit unabhängig serverseitig bestimmten Mitgliedschafts-/Objektfakten verpflichtend. Keine delegierte Selbstprivilegierung; explizite fachliche Selbstzuweisung durch Recovery gemäß PERMISSION_MODEL.md erlaubt, kein implizites Amtsrecht und kein Staff-/Superuser-Bypass. Negative Tests müssen gemeinsam mit neuen Endpunkten implementiert werden.

## Erweiterung #34/#39 (15.12.2026)
Historische 20-Rechte-Abnahme oben bleibt erhalten. Der aktuelle Katalog enthält kein `downloads.read_internal` mehr. Interne Nachrichten bleiben nicht privilegiert; geschützte persönliche und gemeinschaftliche Dokumente nutzen ausschließlich die #44-ACL/MFA-Policy. Regressionstests prüfen die verweigerte Alt-URL, CMS-/Medienzugriffe, Objekt-Scope, Widerruf, wirksames Mitgliedschaftsende und direkte Datei-URL. Standardrolle initial leer; #39 prüft reale Aufnahme/Wiederaufnahme, konfigurierte Zuweisung, Widerruf, Offline-Mitglieder und unabhängige Grants. Aktuelle Laufzeitabnahme ausstehend.

#37: 26 Permission-Codes nach `members.import` (privilegiert, keine Objekt-Scopes). Unabhängige Matrix plus Endpunkttests für anonym, andere Rechte, scoped Grant, MFA, CSRF, Produktionsguard. Aktuelle Laufzeitausführung offen.

#45: 27 Rechte nach `website.manage_contact` (privilegiert, global), unabhängige Matrix und negative Endpunkttests. Keine implizite Freigabe durch Content-Bearbeitungsrecht. Laufzeitabnahme offen.

#39: Katalog 30 Rechte nach members.accounts.read / members.invitations.send, beide privilegiert/objektbezogen. Unabhängige Matrix erweitert; Negativtests für getrennte Kontometadaten/Versand, kein Grant aus members.manage. Laufzeitausführung und vollständiger Lifecycle-Review offen.

#39: Katalog 31 Rechte nach members.lifecycle.manage. Mitgliederstammdatenrecht allein erlaubt keinen Lebenszyklus; separate negative Tests einschließlich administrativer Zielkonten, Tod und Kontodeaktivierung ergänzt. Laufzeitausführung offen.

#48: Katalog um das globale privilegierte MFA-Recht `members.circulars.send` erweitert (keine Objekt-Scopes, keine automatische Vergabe). Unabhängige Matrix `test_authorization_matrix.py` enthält den Code mit globaler Collection-Semantik; `tests/integration/website_cms/test_circulars.py` prüft zusätzlich globale `content.edit`/`content.publish`-Pfade, rollenvergebene globale Rechte, gebundene beendete/archivierte Konten, gescopte Content-/Members-Grants, fehlende MFA, Widerruf (auch Senderecht nach Vorschau), CSRF mit vollständiger MFA-Sitzung ohne/mit Token, Rollenwiderruf/-archiv/-intervall vor Materialisierung und SMTP, Rollen-/Mitgliedschafts-/Zuordnungsgrenzen, Empfängerunion/Dedup/Ausschlüsse/Rollenadresse, versiegelte Empfängermenge, Vorschau-Bindung inkl. Linkzieländerung/Restore-Generation, Idempotenz, Parallelität, Outbox-/Restore-Fence/Worker-Fehlerpfade und PII-freie Historie auf PostgreSQL. Migrationen `accounts.0026`, `notifications.0006`/`0007`/`0008` und `circulars.0001`/`0002`/`0003` mit Bestandserhalt/Upgrade/Reverse-Guards in `test_circulars_migration.py`/`test_notification_preferences_migration.py`; Laufzeit-, Browser- und unabhängige Abnahme bleiben offen.

## Beitragsverwaltung (#93, lokaler synthetischer Adapter)
- Katalog-/Tarifmutation: globales fees.catalog.manage und MFA; Freigabe: globales fees.schedule.approve und MFA. Abrechnungserzeugung fees.assessments.generate ist unabhängig und gewährt hier keinen Zugriff. Rollen-/Objektgrants, fehlende oder widerrufene Rechte, fehlende MFA, CSRF, fremde Tarifpositionen, veraltete Generationen und Änderungen genehmigter Tarife negativ testen.
- Freigabe prüft Pflichtpositionen, Beträge, Quellen, Beschluss, Stichtag und Befreiungsregeln erneut innerhalb der Transaktion. Vorschau ohne Ledger und ohne Datenänderung. Navigationsprojektion nur globale Rechte und keine Schreibautorisierung; Listen-/Audit-Wachstumsprüfung. Keine produktive Berechtigung erteilt. Lokale Ausführung und unabhängige Abnahme ausstehend.
