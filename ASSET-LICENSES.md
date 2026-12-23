# Lizenz- und Rechtehinweise für Software, Vereinsinhalte und Drittmaterial

Dieses Dokument ergänzt die Lizenzdatei [`LICENSE`](LICENSE) und trennt den unter der GNU Affero General Public License lizenzierten Softwarecode von vereinsbezogenen Inhalten, Kennzeichen und Drittmaterial. Es schränkt die durch die AGPL-3.0-or-later eingeräumten Rechte am Softwarecode nicht ein.

## Softwarelizenz

Der Quellcode dieses Projekts steht unter der GNU Affero General Public License, Version 3 oder später (**AGPL-3.0-or-later**), gemäß der im Repository enthaltenen Lizenzdatei [`LICENSE`](LICENSE). Copyright (C) 2026 Imkerverein Brohltal und Lorenz Werner. Die vollständige Lizenzdatei wird nicht durch dieses Dokument verändert.

Die Software wird primär für die organisatorischen und fachlichen Anforderungen des Imkervereins Brohltal entwickelt. Die Veröffentlichung unter der AGPL-3.0-or-later ermöglicht auch anderen Imkervereinen die eigenständige Nutzung, Anpassung und Weitergabe des Softwarecodes im Rahmen dieser Lizenz.

## Vereinsbezogene Inhalte und Kennzeichen

Die im Folgenden genannten vereinsbezogenen Inhalte und Kennzeichen sind nicht Bestandteil der AGPL-Lizenzierung des Softwarecodes, soweit sie separat geschützt sind und nicht bereits wirksam unter einer freien Lizenz veröffentlicht wurden. Soweit die entsprechenden Rechte beim Imkerverein Brohltal liegen, bleiben diese Rechte vorbehalten. Eine darüber hinausgehende Nutzung, Vervielfältigung oder Weitergabe dieser Inhalte bedarf einer entsprechenden Berechtigung, sofern sie nicht bereits gesetzlich gestattet ist. Die Lizenzierung des Softwarecodes beinhaltet keine Erlaubnis zur Verwendung geschützter Vereinskennzeichen oder zur Darstellung einer nicht bestehenden organisatorischen Verbindung zum Imkerverein Brohltal.

Die nachfolgende Zuordnung ist eine dokumentierte Abgrenzung auf Basis des aktuellen Repositorybefunds. Sie trifft keine Aussage über nicht abschließend geklärte Rechteinhaberschaften und überträgt keine Rechte.

| Datei / Verzeichnis | Inhalt / Zuordnung | Lizenzstatus / Hinweis |
|---|---|---|
| `devtools/assets/iv-brohltal-logo.png` | Logo beziehungsweise Wappen des Imkervereins Brohltal | Nicht unter AGPL-3.0-or-later lizenziert. Rechteinhaber und Umfang der Nutzungsrechte sind im Repository nicht abschließend dokumentiert; Verwendung im Projektkontext des Imkervereins Brohltal. Keine Freigabe für fremde Vereinsidentitäten oder irreführende Verwendung. |
| `docs/anleitung/bilder/logo-iv-brohltal.png` | Logo beziehungsweise Wappen im Anleitungsprojekt | Wie vorstehend; nicht unter AGPL-3.0-or-later lizenziert. |
| `devtools/assets/quelle-biene-krokus.jpg` | Bienenfotografie mit Bezug zur bisherigen Vereinsseite | Rechte und genaue Herkunft sind nicht abschließend dokumentiert; nicht unter AGPL-3.0-or-later lizenziert. Das Bild enthält Metadaten (EXIF-/GPS-Informationen); die Werte werden hier nicht dokumentiert. Vor weiterer Veröffentlichung oder externer Nutzung sind Rechteklärung und Metadatenbereinigung erforderlich. |
| `devtools/assets/news-*.png`, `devtools/assets/profil-*.png` | Synthetische Demo-Illustrationen für Nachrichten und öffentliche Beispielprofile | Nach der Projektbeschreibung eigenständige Original-Illustrationen ohne bekannte Drittrechte; soweit urheberrechtlich schutzfähig, im Rahmen der Projektlizenz AGPL-3.0-or-later. Keine realen Personen. |
| `docs/anleitung/` (Texte, LaTeX-Quellen, Screenshots, PDFs, Manifeste) | Projektdokumentation und synthetische Demo-Anleitung für den Imkerverein Brohltal | Dokumentation und Screenshots stehen im Rahmen der Projektlizenz AGPL-3.0-or-later, soweit sie nicht eingebettete Vereinslogos, das vorgenannte Bienenfoto, geschützte Vereinsnamen/-kennzeichen oder sonstige Drittinhalte enthalten. Für diese eingebetteten Bestandteile gelten die Einschränkungen dieser Datei beziehungsweise die Rechte Dritter. Der Vereinsname wird ausschließlich beschreibend verwendet. |
| `devtools/demo-data.json`, `devtools/seed_demo.py`, `devtools/capture_anleitung.py`, `devtools/build_anleitung.py` | Synthetische Demo- und Dokumentationswerkzeuge | Software beziehungsweise synthetische Beispieldaten unter AGPL-3.0-or-later, soweit kein Drittmaterial oder geschütztes Kennzeichen betroffen ist. Enthaltene Vereinsnamen und Beispieltexte dienen ausschließlich der synthetischen Demo und begründen keine Rechte an Kennzeichen. Keine echten Mitglieds- oder Zahlungsdaten. |
| `src/website/static/website/landscape.svg` | Eigene stilisierte Landschaftsillustration der Anwendung | Soweit urheberrechtlich schutzfähig, unter AGPL-3.0-or-later; keine bekannten Drittrechte. |
| `src/website/cms.py`, `src/website/context.py` und Templates mit Standardwerten | Softwarecode mit konfigurierbaren Standardwerten für Name, Untertitel und Erscheinungsbild | Softwarecode unter AGPL-3.0-or-later. Die Standardwerte können über Umgebungsvariablen beziehungsweise die Vereinsidentitätsverwaltung angepasst werden; die Nennung des Vereinsnamens ist beschreibend und keine Kennzeichenlizenz. |
| Historische Seed-/Migrationsdaten mit Vereinsnamen, z. B. `src/fees/migrations/0002_seed_2027_draft.py` | Softwaremigration mit synthetischem Standardempfänger | Softwarecode unter AGPL-3.0-or-later; die enthaltene Namensnennung ist kein eigenständiger Kennzeichenlizenzhinweis. Bestehende Datenbestände werden durch dieses Dokument nicht verändert. |

## Inhalte Dritter und Abhängigkeiten

Fremdabhängigkeiten und gekennzeichnete Inhalte unterliegen ihren jeweiligen Lizenzen und Rechten. Dazu gehören insbesondere die in `frontend/package-lock.json` gebundenen JavaScript-Pakete, deren Lizenztexte beim Editor-Build in `LICENSES.txt` gesammelt werden, sowie die in Dockerfiles und Lockfiles referenzierten Basis-Images und Python-Pakete. Maßgeblich sind die jeweiligen Upstream-Lizenzen und die im Build erzeugten Lizenzhinweise. Eine pauschale Übernahme oder Weiterlizenzierung dieser Inhalte unter AGPL-3.0-or-later ist nicht beabsichtigt.

## Personenbezogene und vertrauliche Daten

Im Repository werden ausschließlich synthetische Fixtures und Demo-Daten (`@example.invalid`) verwendet. Echte Mitglieds-, Zahlungs-, Produktions- oder Zugangsdaten gehören nicht in das öffentliche Repository, in Logs, Testdaten, Screenshots oder Docker-Artefakte. Die Lizenzhinweise in diesem Dokument ersetzen keine datenschutzrechtlichen Pflichten. Wer vertrauliche oder personenbezogene Inhalte im Repository entdeckt, meldet dies bitte gemäß [`SECURITY.md`](SECURITY.md), ohne die Daten erneut öffentlich auszubreiten.

## Docker- und Release-Artefakte

Die veröffentlichten Produktions-Software-Images enthalten den Anwendungscode und die zugehörigen Laufzeitabhängigkeiten, nicht jedoch die Vereinsmedien aus `devtools/assets/` oder das Anleitungsprojekt unter `docs/anleitung/` (das lokale Entwicklungs-Image enthält `devtools/` ausschließlich für synthetische Entwicklungstests). Das Anwendungs-Image enthält `LICENSE` und diese Datei und trägt die OCI-Kennzeichnung `org.opencontainers.image.licenses=AGPL-3.0-or-later` für die Anwendung sowie einen Quellcodeverweis; Laufzeitabhängigkeiten und die auf Upstream-Images basierenden PostgreSQL-/Caddy-Images behalten ihre jeweiligen Upstream-Lizenzen. SBOM-Berichte und Lizenzhinweise der enthaltenen Pakete werden im Build beziehungsweise in der CI erzeugt und aufbewahrt. Für eine Weitergabe von Images sind die Pflichten der AGPL-3.0-or-later einschließlich des Quellcodezugangs sowie die Lizenzen der enthaltenen Drittkomponenten zu beachten.

## Ungeklärte Rechteverhältnisse

- Die Rechtekette für das Vereinslogo beziehungsweise Wappen und für das Bienenfoto ist im Repository nicht mit Dokumenten hinterlegt. Vor einer Nutzung außerhalb des Projekts oder einer ausdrücklichen Freigabe sollte der Imkerverein Brohltal die Rechteinhaberschaft und den zulässigen Nutzungsumfang klären.
- Das Bienenfoto enthält EXIF-/GPS-Metadaten. Eine Bereinigung oder ein Austausch betrifft auch bereits veröffentlichte Git-Historie; eine Änderung der Historie erfolgt nicht eigenmächtig und bedarf einer ausdrücklichen Entscheidung.
- Nachträglich ergänzte Hinweise heben bereits wirksam erteilte Nutzungsrechte nicht rückwirkend auf. Die Veröffentlichung im öffentlichen Repository verhindert technisch nicht, dass Dritte Inhalte kopieren; die Angaben dienen der eindeutigen Dokumentation der Rechte und Nutzungsbedingungen.
