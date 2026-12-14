# ADR: Eigenständiges Vereinsportal (#166)

Status: vorgeschlagen zur Abnahme, 14.12.2026.

Das angemeldete Portal nutzt ein gemeinsames, kompaktes Designsystem, unabhängig von den öffentlichen Presets A/B/C. Vereinsidentität und veröffentlichte Inhalte bleiben erhalten. Historische Theme-Payloads inklusive portal_nav bleiben lesbar und unverändert; die öffentliche Theme-Verwaltung bietet keinen wirksamen Portalnavigation-Schalter mehr.

Die bestehende Login-/MFA-Zielroute /konto/ wird zum Dashboard; keine neue Authentifizierung oder Berechtigungsquelle. Nur die bestehende Nachrichten-Lesepolicy wird für die Übersicht verwendet. Kontoeinstellungen sind getrennte GET-Seiten; bestehende Sicherheitsaktionen und POST-Logout bleiben unverändert. CMS-Listen zeigen nur berechtigte Seiten, getrennt von News und Design. Alte CMS-URL bleibt erreichbar bzw. leitet auf das vorhandene berechtigte Ziel weiter.

Navigationsgruppen werden serverseitig nach effektiven Rechten aufgebaut; Browser-Speicher hält lediglich den Ein-/Ausklappzustand. Die fachlichen Module ergänzen später eigene Dashboard-Sektionen unter #41/#123. Keine neuen Abhängigkeiten, Datenmodelle, Dienste oder Migrationen. Lokale und CI-Abnahme vor Merge erforderlich.
