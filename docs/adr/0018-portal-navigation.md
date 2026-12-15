# ADR: Eigenständiges Vereinsportal (#166)

Status: vorgeschlagen zur Abnahme, 14.12.2026.

Das angemeldete Portal nutzt ein gemeinsames, kompaktes Designsystem, unabhängig von den öffentlichen Presets A/B/C. Vereinsidentität und veröffentlichte Inhalte bleiben erhalten. Historische Theme-Payloads inklusive portal_nav bleiben lesbar und unverändert; die öffentliche Theme-Verwaltung bietet keinen wirksamen Portalnavigation-Schalter mehr.

Die bestehende Login-/MFA-Zielroute /konto/ wird zum Dashboard; keine neue Authentifizierung oder Berechtigungsquelle. Nur die bestehende Nachrichten-Lesepolicy wird für die Übersicht verwendet. Kontoeinstellungen sind getrennte GET-Seiten; bestehende Sicherheitsaktionen und POST-Logout bleiben unverändert. CMS-Listen zeigen nur berechtigte Seiten, getrennt von News und Design. Alte CMS-URL bleibt erreichbar bzw. leitet auf das vorhandene berechtigte Ziel weiter.

Navigationsgruppen werden serverseitig nach effektiven Rechten aufgebaut; Browser-Speicher hält lediglich den Ein-/Ausklappzustand. Die fachlichen Module ergänzen später eigene Dashboard-Sektionen unter #41/#123. Keine neuen Abhängigkeiten, Datenmodelle, Dienste oder Migrationen. Lokale und CI-Abnahme vor Merge erforderlich.

## Abgleich mit der Konsolidierung #167

Maßgeblich sind UI_GUIDELINES, PERMISSION_MODEL, MODULE_CONTRACTS, RELEASE_GATES und roadmap.json. `website.portal` stellt registrierbare, code-eigene Navigations- und persönliche Dashboard-Adapter bereit. Module registrieren Route, Label, Gruppe, serverseitige Berechtigungsprüfung und Routenmatcher; nur autorisierte Einträge werden aufgelöst. Dashboard-Provider liefern vorgefilterte persönliche Sektionen mit Status, Fälligkeit, Aktionslink und Priorität oder None. Vorstandsaggregate bleiben #123 vorbehalten. Keine unimplementierten Apps oder Platzhalter. B01–B09 sind keine Entwicklungsblocker; Produktivfreigaben bleiben unverändert. Bestehende Recovery-Selbstzuweisung und Login-MFA bleiben erhalten; Step-up nur für definierte Sicherheitsaktionen.

Sichere lokale next-Ziele werden sitzungsgebunden über die MFA-Prüfung bzw. Ersteinrichtung weitergeführt, vor Nutzung erneut validiert und einmalig verbraucht. Keine fachliche Rechtevergabe durch die Weiterleitung; Ziel-Views prüfen weiterhin selbst. Portal-Tokens gelten einschließlich Dokumenthintergrund und Skip-Link; die CMS-Seitenliste nutzt die gemeinsame semantische Portal-Tabelle, Druckansichten blenden die Navigation aus. Alte Portal-Overrides bleiben auch bei einem Reset öffentlicher Designwerte erhalten.

Designbild-Uploads nutzen analog zum Rich-Text-Editor lokale, begrenzte Browser-Verkleinerung (Original bis 20 MiB/40 MP, Ziel max. 1600 px/4 MiB). PNG bleibt PNG. Browser-Metadaten dienen ausschließlich der Rückmeldung; die serverseitigen Decoder-, Request-, Rechte-, CSRF- und Quotenlimits aus ADR-0016 bleiben verbindlich. HTTP 413 für Designbilder hat eine eigenständige verständliche Fehleransicht, da der Request vor Authentifizierung und Form-Parsing abgefangen wird.

Die Portalnavigation verwendet einheitliche dekorative, lokal gerenderte SVG-Linienicons mit sichtbaren Textlabels. Navigationsadapter können optional einen Icon-Schlüssel aus dem code-eigenen Icon-Template wählen; unbekannte Schlüssel erhalten ein neutrales Dokumentsymbol. Keine externen Icon-Ressourcen, keine Änderung der Berechtigungsprüfung oder nativen Tastaturbedienung.

## Verbindliche Bedienkonventionen (15.12.2026)
Öffentliche Webseite erster Link, Dashboard danach und weiterhin Login-Ziel; Abmelden unten. Administration trennt Vereinsidentität (direkte Übernahme) von Erscheinungsbild (Designentwurf/Publikation), Rollen/Rechte separat. Identität, Löschschutz und historische Theme-Vorschau nach ADR-0015/0016. Farben zuletzt, native Farbauswahl und effektive Farbwerte bei Vererbung. Gemeinsame Icon-Werkzeugleiste direkt über dem Editor, Tabellen-Dropdown. Publikationsstatus und zugehörige Aktion immer gemeinsam in der oberen Statuskarte neben dem Entwurf, nicht als zusätzliche Karte; klare Labels, Icons und Farben auch bei unterschiedlichen Zielgruppen der Revisionen. UI_GUIDELINES.md bindet alle Folgemodule. #31-Abschluss nach #166; Abnahme und CI bleiben offen, keine neue Produktionsfreigabe.

Wartbarkeit: Formulare liefern benannte fachliche Feldgruppen statt positionsabhängiger Template-Slices. CMS-Listen und Bearbeitungsansichten verwenden eine gemeinsame Publikationsprojektion. Seitenlisten und Navigation verwenden die bereits vorhandenen requestlokalen Objekt-Scope-Abfragen; Endpunkte und Mutationen behalten unabhängige aktuelle Berechtigungsprüfungen. Kein persistenter Berechtigungscache. Publikation ohne ausstehende Designänderung wird auch serverseitig abgelehnt.
