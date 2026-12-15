# Verbindliches Berechtigungsmodell

Aktuelle Präzisierung der Owner-Entscheidung vom 14.12.2026; ersetzt widersprüchliche pauschale Aussagen zur Selbstprivilegierung und Schreib-MFA in älteren ADRs/Specs, nicht die produktiven Guards.

| Aktion | Delegierte Administration | Recovery-Administration |
|---|---|---|
| Fachliche Rollen/Einzelrechte verwalten | nur ausdrücklich delegierter Rahmen und passende manage/assign-Fähigkeit | explizit zulässig, auch eigene fachliche Rechte und andere Verwaltungskonten |
| Eigene Rechte direkt/indirekt erweitern | verboten, auch über Rollenedits, künftige Zuordnungen oder Reaktivierung | fachliche Rechte zulässig, vollständig auditieren |
| Verwaltungsautorität vergeben/entziehen | verboten | explizite separate Delegation mit frischer MFA; eigener Entzug verboten |
| Letzten funktionsfähigen Recovery-Admin entfernen | verboten | verboten, auch indirekt über Konto/MFA/Passwort/Lifecycle |

Rollen/Einzelrechte ergeben eine Vereinigung gültiger Grants; fest implementierte Codes, Objekt-Scope, aktive Mitgliedschaft sofern fachlich nötig, MFA und serverseitige Policy begrenzen diese. Amt, Staff, Superuser, Recovery-Flag und Mitgliedstyp verleihen allein keine fachlichen Berechtigungen. Neue Codes standardmäßig ohne Grants; keine automatische Rechteausweitung bei Updates. Anzeigen effektiver Rechte mit Quelle/Scope/Gültigkeit und nachvollziehbare Denial-Tests. Recovery kann sich ein fachliches Recht geben, aber keine fehlende Mitgliedschaft vortäuschen oder objektbezogene Schutzregeln umgehen.

MFA: gültige sitzungsgebundene MFA aus Login (bestehende maximale Gültigkeit acht Stunden, Epoch/Device/Revocation beachten) genügt für gewöhnliche fachliche und Rollen-/Einzelrechtsaktionen. Keine erneute TOTP-Abfrage pro Bearbeitung. Frische MFA (bestehendes 30-Minuten-Fenster) für separate Verwaltungsdelegation, Faktorersatz/Sessionwiderruf und Recovery entsprechend ADR-0011; keine pauschale Verlängerung oder Umgehung. Passwortbestätigung dort, wo Faktorwechsel/Recovery sie verlangen. Sessionablauf, CSRF, Sperren, atomarer Audit und sofortiger Widerruf bleiben. Produktivaktivierung weiterhin #39/#29/#13/#77 und Freigabegates.

Zentrale Policy und trusted adapters für alle Endpunkte, QuerySets vor Pagination/Aggregation/Export/Autocomplete, Downloads/Feeds, Navigation und Dashboard. Deny by default; keine aus Requestdaten abgeleiteten Berechtigungsfakten; öffentliche Projektion separat. Keine produktiven Rechte aus der Dokumentationsänderung.

CMS/Identität (#166): content.edit/content.publish und website.manage_theme/website.publish_theme bleiben getrennte feste Codes. Direkte Übernahme von Vereinsidentität einschließlich feldbezogenem Upload und Löschung inaktiver Vereinsbilder erfordert beide vorhandenen Theme-Rechte, gültige sitzungsgebundene MFA, CSRF, serverseitige Objekt-/Versionsprüfung und Audit bzw. protokollierte Löschung. Keine zusätzlichen impliziten Rechte. Normale redaktionelle Publikation benötigt keine erneute TOTP-Abfrage; geschützte News-Zielgruppen einschließlich Historie benötigen die passenden Leserechte. Vorschau, Status und Navigation ersetzen keine Autorisierung. G1/G4, #39 und Rechtstextsperren bleiben unverändert.


#34 – Owner-Präzisierung 15.12.2026: Allgemeine interne Vereinsdownloads dürfen mit Passwortanmeldung und explizitem nicht-privilegiertem Recht `downloads.read_internal` (global oder objektbezogen auf `content:internal-downloads`) gelesen werden; dieses Recht allein erzwingt keine MFA-Einrichtung. Aktive Mitgliedschaft bleibt erforderlich (bis #39 nur synthetischer lokaler Adapter). Bereits eingerichtete MFA und sonstige privilegierte Grants behalten die bestehende MFA-Pflicht. `content.read_internal` bleibt als bisheriges MFA-pflichtiges Leserecht für interne Nachrichten und als kompatibler Zugriff auf die internen Downloads erhalten. Redaktion/Publikation und Upload erfordern zusätzlich ihre unveränderten privilegierten Rechte und gültige MFA. Keine automatische Vergabe neuer Rechte; keine vertraulichen Vorstands-, Finanz- oder personenbezogenen Dokumente in allgemeinen Downloads. #44 erhält eigene fachliche Zugriffspolitik.
