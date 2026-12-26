# Benutzeranleitung und Demo-Instanz – Pflege- und Stilvertrag

Diese Datei ist der verbindliche Arbeitsvertrag für die Mitgliederanleitung und die geschlossenen Funktions-PDFs unter `docs/anleitung/`. Sie beschreibt Aufbau, Stil, Screenshot-Aufnahme, Funktionsbündel, Demo-Daten und die Pflege nach Website-Änderungen.

## Umfang

- **Mitglieder-PDF (`ausgaben/mitglied.pdf`):** einzige vollständige Benutzeranleitung für normale Mitglieder mit allen normalen Mitgliedsfunktionen (Kapitel 1–11): Einladung/Anmeldung/Passwort, Dashboard und Mein Konto, Geräte, Sammelbestellungen, Termine, Völker und Jahresmeldungen, Meine Beiträge, Nachrichten, Dokumente, Suche/Benachrichtigungszentrale sowie Mitgliederübersicht.
- **Entscheidungsvorlage (`ausgaben/vorstandsentscheidungen.pdf`):** sammelt die Auftraggeberfestlegungen vom 26.12.2026 zu B01–B09, die noch offenen Entscheidungen des Vorstands und der zuständigen Vereinsorgane sowie weitere organisatorische, rechtliche und finanzielle Entscheidungen und formale Freigaben. Grundlage sind die gepflegten Fachregeln, das Lastenheft und die Release-Freigaben; die Vorlage ersetzt keinen Beschluss.
- **Geschlossene Funktions-PDFs (`ausgaben/funktionen/`):** je eine in sich geschlossene Anleitung für eine Website-Funktion, unabhängig von Rollennamen:
  - `geraeteverwaltung.pdf` – Bestand, Typen, Geräte, Reservierungen, Ausleihen, Rückgaben, Erinnerungen
  - `sammelbestellungen.pdf` – Katalog, Kampagnen, Bestellungen, Abwicklung, Auswertung
  - `redaktion.pdf` – Seiten/Nachrichten mit WYSIWYG-Editor, Medien, Vorschau, Veröffentlichung, Archiv
  - `termine.pdf` – Einzeltermine/Serien, Zielgruppe, Kapazität, Anmeldungen/Gäste, Erinnerungen, Zustellung
  - `mitgliederverwaltung.pdf` – Mitglieder, Aufnahme, Anträge, Einladungen/Konto, Lebenszyklus, Typen, Import/Export
  - `rollen-und-rechte.pdf` – Rollen, Einzelrechte, Grundrolle, Delegation, Audit
  - `finanzen.pdf` – Beitragstarife/Abrechnungen, Zahlungen, Kasse, Verband, Prüfung, Export
  - `vereinsauftritt.pdf` – Identität, Bilder, Design/Veröffentlichung, Kontakteinstellungen
  - `dokumente.pdf` – geschützte PDF-Dokumente, Versionen, Freigabe/Widerruf
  - `rundschreiben.pdf` – Entwurf, Empfänger, Vorschau, Versand, Nachweise
  - `jahresablauf.pdf` – Jahresvorlagen/Prozesse und Völkermeldungsverwaltung
- **Keine Rollen-PDFs:** Die frühere Rollenmatrix ist durch die Funktionsbündel ersetzt. Ein Funktions-PDF enthält keine Einladungs-/Login-Erklärung; diese steht ausschließlich im Mitglieder-PDF. Mitgliederbezogene Teilsichten (z. B. eigene Bestellung oder Terminanmeldung) stehen im Mitglieder-PDF, die Verwaltungsfunktion im jeweiligen Funktions-PDF.
- Keine Änderungen an `src/`, keine Produktion, keine echten Mitglieds-, Zahlungs- oder Zugangsdaten, keine echten E-Mails, kein Push/PR/Merge und keine eigenmächtigen CI-Änderungen im Rahmen dieses Anleitungspakets; CI-Läufe zur Validierung sind ohne zusätzliche Freigabe zulässig.
- Alle Demo-Daten sind synthetisch. Personen stammen ausschließlich aus dem Motivumfeld „Biene Maja“ mit neutralen Nachnamen und `@example.invalid`-Adressen. Passwörter und TOTP-Geheimnisse liegen ausschließlich in `local-data/` (gitignored) und niemals im Repository, im PDF oder in Screenshots.

## Aufbau

- **LaTeX-Quellen:** `main.tex` (Mitglieder-PDF), `preamble.tex`, `makros.tex`, `kapitel/*.tex` (Mitgliederkapitel 1–11), `funktionen/*.tex` (elf geschlossene Funktionskapitel).
- **Funktionsmatrix:** `funktionen.json`. Sie ordnet Kapitel den Dokumenten zu: ein Hauptdokument `mitglied`, elf Funktionen und die Entscheidungsvorlage `vorstandsentscheidungen` (`entscheidungen/vorstand.tex`). Jedes Kapitel muss mindestens einem Dokument zugeordnet sein; jede Funktion referenziert bekannte Kapitel.
- **Ausgaben:**
  - `main.pdf` und `ausgaben/mitglied.pdf` – vollständige Mitgliederanleitung (identischer Inhalt).
  - `ausgaben/funktionen/<funktion>.pdf` – je ein geschlossenes Funktions-PDF.
  - `ausgaben/vorstandsentscheidungen.pdf` – Entscheidungsvorlage für Vorstand und Mitgliedsversammlung.
  - `ausgaben/kapitel/<kapitel>.pdf` – Einzelkapitel der Mitgliederanleitung.
- **Screenshots:** `bilder/01-…` bis `bilder/100-…` (99 PNG-Dateien), Manifest `screenshots.yml`.
- **Demo-Daten:** `devtools/demo-data.json`, `devtools/seed_demo.py`, Assets unter `devtools/assets/`.
- **Skripte:** `devtools/build_anleitung.py` (LaTeX-Ausgaben), `devtools/capture_anleitung.py` (Screenshots), `tests/test_anleitung_demo.py` (Vertragsprüfungen).
- **Nicht eingecheckt:** `local-data/` mit `demo-credentials.json`, `PERSONEN.md`, `BEFUNDE-SICHERHEIT.md`; `.build/` ist temporär.

## Verbindlicher Stilvertrag

Damit die Anleitung auch nach Website-Anpassungen im selben Stil neu erzeugt werden kann, gelten diese festen Vorgaben:

- **Sprache und Anrede:** Deutsch, sachlich, Du-Form; die Anredeformen werden großgeschrieben (`Du`, `Dein`, `Deine`, `Dich`, `Dir`). Nur tatsächlich vorhandene und getestete Funktionen beschreiben; keine Verwaltungs-/Rollenkapitel im Mitglieder-PDF.
- **Endanwender-Verständlichkeit:** Die Anleitungen richten sich an Endanwender ohne IT-Kenntnisse. Keine URL-Pfade, keine englischen Rechte-/API-Bezeichner, keine Entwicklerbefehle im Fließtext. Berechtigungen werden auf Deutsch beschrieben (z. B. „Du benötigst die Berechtigung zur Geräteverwaltung“); wenn ein Bereich fehlt, verweist der Text an den Vorstand. Jeder Schritt nennt die sichtbare Menü- oder Schaltflächenbezeichnung und hat einen passenden Screenshot. Funktions-PDFs sind so ausführlich wie die Mitgliederanleitung, aber ohne unnötigen Text; der Screenshot zeigt den relevanten Ausschnitt bzw. die Aktion (z. B. WYSIWYG-Werkzeugleiste, Formular, Bestätigungsbereich). Bei unklaren Aktionen dürfen per Aufnahme-CSS rote Markierungen/Hervorhebungen gesetzt werden, ohne die Anwendung zu ändern.
- **Modell für die Dokumentation:** Für die Erstellung und Pflege der Anleitung ausschließlich DeepSeek-Agenten verwenden; keine ChatGPT-/OpenAI-Agenten für Doku-Erstellung, Screenshots oder Doku-Reviews. (Das ersetzt keine unabhängigen Sicherheitsreviews kritischer Softwareänderungen.)
- **LaTeX:** `scrartcl` (11 pt, A4), LuaLaTeX, `ngerman`, UTF-8; Schriften TeX Gyre Pagella (Text) und TeX Gyre Heros (Überschriften/Sans); Farben `primary` `#234D3C`, `accent` `#D99B2B`, `muted` `#5D6B64`; Margins 2,0/2,0/2,3/2,1 cm; gemeinsame Makros in `makros.tex` (`\screenshot`, `\hinweis`, `\tipp`, `\menue`, `\schaltflaeche`). Layoutänderungen nur zentral in `preamble.tex`/`makros.tex`, nicht pro Kapitel.
- **Screenshots:** exakt 1280×800 (Desktop) bzw. 360×800 (Mobil), `deviceScaleFactor=1`, deutschsprachige Seite; gleiche Bedingungen; keine Passwörter, TOTP-Codes, QR-Codes, Wiederherstellungscodes oder Einladungstokens; **keine Demo-Hinweise** (`Designvorschau (lokal)`, `Lokaler Testmodus`) im Bild. Die Aufnahme blendet diese lokalen Hinweisbalken ausschließlich per Screenshot-CSS aus; die Anwendung bleibt unverändert. Jeder Screenshot steht mit Datei, Route, Rolle, Zustand und Viewport in `screenshots.yml`; die Aufnahme schreibt das Manifest automatisch. Screenshots werden für gut lesbare Darstellung mit ca. 0,72–0,78 Textbreite gesetzt (Mobilansicht ca. 0,40).
- **Bilder:** Logo/Wappen und Bienenfoto von der IV-Brohltal-Seite; keine Mitgliederliste und keine personenbezogenen Textbilder. Fehlende Motive als eigene, urheberrechtsfreie SVG-/PNG-Illustrationen (aktuell in `devtools/assets/`). Die Bildgenerierungsfunktion der Arbeitsumgebung war nicht verfügbar (`Invalid credential`); die vorhandenen Illustrationen sind eigenständige Originale und passen stilistisch zusammen. Keine fremden Logos oder kopierten Figuren.
- **Demo-Daten:** ausschließlich synthetisch; alle fachlichen Rollen mit mindestens einem Konto; technische Recovery-Rolle separat; Ameisensäure/Varroa als realistischer Bestellkatalog und offene Sammelbestellungskampagne mit Beispielbestellung; Völkermeldungsjahr mit Meldungen, interne Nachricht, geschützte Dokumente und Terminanmeldungen. Keine echten Zahlungen oder Mails.
- **Funktions-PDFs:** Jede Funktion ist ein eigenständiges Dokument mit Titelblatt und ohne Recap von Einladung/Login. Neue Funktionen werden als eigener Eintrag in `funktionen.json` und eigene Datei unter `funktionen/` ergänzt; Mitgliederkapitel bleiben in `kapitel/`. Die Matrix wird durch Tests erzwungen.

## Lokale Demo-Daten befüllen

1. Stack starten und Migrationen ausführen:

   ```sh
   make up
   ```

2. Demo-Daten idempotent einspielen. Die Zugangsdaten werden ausschließlich aus `local-data/demo-credentials.json` über die Umgebung `DEMO_SEED_CREDENTIALS` übergeben:

   ```sh
   DEMO_SEED_CREDENTIALS="$(cat local-data/demo-credentials.json)" \
     docker compose --project-directory "$PWD" --env-file .env -p imkerverein-dev -f compose.yaml \
     run --rm --no-deps -T -e DEMO_SEED_CREDENTIALS app python devtools/seed_demo.py
   ```

   Das Skript verweigert jeden Lauf außerhalb des isolierten lokalen Entwicklungsstacks. Ein zweiter Lauf mit gleicher Datenbasis ist idempotent (`kept`).

- **Deklarative Daten:** `devtools/demo-data.json` (Branding, Mitgliedschaftsregeln, Rollen, Mitglieder, Seiten, Nachrichten inkl. intern, öffentliche Profile, Termine inkl. Anmeldungen, Geräte, Ausleihen/Reservierungen, Bestellkatalog, Ameisensäure-Kampagne und Beispielbestellung, Völkermeldungsjahr 2026 mit Meldungen, geschützte Dokumente).
- **Rollen/Rechte:** alle fachlichen Rollen mit Konten; technische Recovery-Administration `kassandra.system@example.invalid` separat.
- **Mitglieder:** synthetische Mitglieder inkl. langjährigem/neuem Mitglied, Offline-Mitgliedern ohne Konto und ausstehender Einladung (Beatrix Sommer).
- **Mitgliedschaftstypen:** genehmigte Regelversionen für `ORDINARY`, `PASSIVE`, `HONORARY` (Ehrenmitglied mit Bienen, aktiv) und `HONORARY_NO_BEES` (Ehrenmitglied ohne Bienen, passiv); Zuordnung nur zu real nutzbaren Typen `ORDINARY`/`PASSIVE`, da der Portal-Verleihvorgang für Ehrenmitgliedschaften noch gesperrt ist. Die Ehrenmitgliedschaft ist rein lokal (Owner-Präzisierung 26.12.2026).
- **Inhalte:** IV-Brohltal-Logo und -Wappen, Titelbild, Theme A, Seiten (`home`, `about`, `contact`, `history`, `goals`), fünf öffentliche News mit Bildern, eine interne News, drei Termine (davon zwei mit Mitgliedsanmeldung), zwei öffentliche Profile mit Original-Illustrationen, zwei geschützte PDF-Dokumente und ein Völkermeldungsjahr 2026.
- **Geräte:** fünf Typen, sechs Exemplare inkl. Wartung, aktive Ausleihe, bestätigte Reservierung, offene Anfrage.
- **Sammelbestellung:** Katalog (Kategorie, Einheit, Lieferant, zwei Ameisensäure-Produkte), offene Kampagne „Winterbehandlung 2026/2027 – Ameisensäure“ mit Fixpreisen und einer verbindlichen Beispielbestellung für Maja. Keine Online-Zahlung, keine Produktion.

## Screenshots reproduzierbar aufnehmen

Bei laufendem lokalen Stack und geseedeten Daten:

```sh
python3 devtools/capture_anleitung.py
```

Das Skript:

- liest die synthetischen Zugangsdaten aus `local-data/demo-credentials.json` (keine Ausgabe),
- liest die aktuellen UUIDs für Gerät, Reservierung, Ausleihe, Kampagne, Beispielbestellung, Termin und Mitglied dynamisch aus der lokalen DB (funktioniert daher nach Reset/Seed ohne manuelle UUID-Anpassung),
- öffnet die Einladungsseite über den Link aus Mailpit (Token wird nicht ausgegeben),
- meldet sich nacheinander mit den synthetischen Funktionskonten (Maja, Alexander, Ben, Fred, Thekla, Beatrice, Kassandra, Puck, Flip) mit TOTP an, blendet die lokalen Hinweisbalken nur für die Aufnahme per CSS aus und schreibt alle 99 PNGs sowie `screenshots.yml` mit aktuellem Git-SHA,
- bricht bei fehlenden Daten oder unerwartetem Seitenzustand sichtbar ab.

Nach einem `make reset CONFIRM=local-dev` und erneutem Seed ändern sich UUIDs; die erneute Aufnahme aktualisiert Bilder und Manifest automatisch. Kapiteltexte enthalten keine UUIDs.

## PDF-Ausgaben erstellen

Im Verzeichnis `docs/anleitung/` oder vom Repo-Root:

```sh
make -C docs/anleitung pdf
make -C docs/anleitung clean
make -C docs/anleitung cleanall
```

- `make pdf` baut `main.pdf`, `ausgaben/mitglied.pdf`, alle Einzelkapitel unter `ausgaben/kapitel/`, alle elf Funktions-PDFs unter `ausgaben/funktionen/` und die Entscheidungsvorlage `ausgaben/vorstandsentscheidungen.pdf`.
- `make clean` entfernt LaTeX-Zwischendateien und `.build/`, behält die PDFs.
- `make cleanall` entfernt zusätzlich `ausgaben/` und `main.pdf`.
- Das Anleitungspaket selbst ändert keine Root-Makefile, CI, Images oder Abhängigkeiten; CI-Läufe zur Validierung bleiben ohne zusätzliche Freigabe möglich.

## Pflege nach Website-Änderungen (Verbindliche Checkliste)

Diese Checkliste setzt Regel R23 um und ist durch `tests/test_anleitung_demo.py` sowie die Build-/Capture-Skripte abgesichert:

1. **Betroffene Kapitel prüfen:** Bei Änderungen an mitgliedersichtlicher UI, Portaltexten, Formularen, Statusanzeigen, Demo-Daten, Geräten, Sammelbestellungen, Terminen, Nachrichten, Dokumenten, Völkermeldungen, Rollen oder Finanzen die passenden Dateien unter `docs/anleitung/kapitel/` (Mitglieder) bzw. `docs/anleitung/funktionen/` (geschlossene Funktion) aktualisieren. Keine veralteten Schaltflächennamen, URLs, englischen Rechtebezeichnungen oder Abläufe stehen lassen; jeden betroffenen Schritt mit sichtbarer Klickbeschreibung und passendem Screenshot prüfen. Wenn eine Funktion ausgebaut wird (z. B. neuer Katalogschritt, neues Geräteformular, neuer Editorbereich), den gesamten Prozess von der Übersicht bis zur Bestätigung ergänzen, nicht nur die geänderte Seite.
2. **Funktionsmatrix aktualisieren:** Neues Mitgliederkapitel in `funktionen.json` (eindeutigen Slug, Nummer, Titel, Datei) eintragen und in `documents` dem Mitglieder-Dokument zuordnen. Neue Funktion als eigenen Eintrag unter `documents` mit eigener Datei unter `funktionen/` anlegen; keine Login-/Einladungserklärung in Funktions-PDFs duplizieren. `funktionen.json` wird im Test auf Vollständigkeit geprüft.
3. **Demo-Daten anpassen:** `devtools/demo-data.json` und bei Bedarf `devtools/seed_demo.py` erweitern; Seed idempotent halten, synthetische Daten und Schutzabfrage bewahren. Zweiten Seed-Lauf auf `kept` prüfen.
4. **Screenshots neu aufnehmen:** `python3 devtools/capture_anleitung.py`; Ergebnis visuell prüfen (keine Demo-Hinweise, keine Geheimnisse, deutsche Oberfläche, lesbare Größe, 1280×800 bzw. 360×800).
5. **PDFs neu bauen:** `make -C docs/anleitung pdf`; Seitenzahl, Log auf Overfull/Underfull/undefinierte Referenzen prüfen und Mitglieder- sowie Funktionsausgaben öffnen.
6. **Tests aktualisieren und ausführen:** `pytest tests/test_anleitung_demo.py` (Daten, Assets, Manifest, Funktionsmatrix, Stilregeln, R23-Verweis); bei neuen Kapiteln/Assets die Musterprüfungen ergänzen. Zusätzlich `make lint` und bei Roadmap-Änderungen `python3 docs/tools/validate_roadmap.py --self-test`.
7. **Entscheidungsvorlage pflegen:** Werden offene Vorstandsentscheidungen, Satzungs-/Beitragsregeln, Freigabegates oder organisatorische Rahmenbedingungen geändert oder neu beschlossen, `docs/anleitung/entscheidungen/vorstand.tex` aktualisieren und die Entscheidungsvorlage neu bauen. Beschlossene Punkte klar von weiterhin offenen trennen; keine Entscheidung erfinden.
8. **Dokumentieren:** Normale Befunde in `docs/anleitung/BEFUNDE.md`, sicherheits-/rechtebezogene ausschließlich in `local-data/BEFUNDE-SICHERHEIT.md`; keine eigenmächtigen `src/`-Fixes. Bei bewusst nicht aktualisierten Kapiteln den Grund im selben Arbeitspaket festhalten.

Die Regel ist in `AGENTS.md` (R23) und `docs/agents/README.md` verankert; `make check-agent-rules` prüft die Regelkonsistenz, die Pytest-Suite prüft Funktionsmatrix, Manifest, Screenshot-Vertrag und Kapitelumfang.

## Befunde und Prüfungen

- **Normale Befunde:** `docs/anleitung/BEFUNDE.md`.
- **Sicherheits-/rechtebezogene Befunde:** ausschließlich `local-data/BEFUNDE-SICHERHEIT.md` (gitignored, nicht Teil des Repositories).
- Nach Graphänderungen: `python3 docs/tools/validate_roadmap.py --self-test`.
- Agentenregeln: `make check-agent-rules`.
- Lokale Prüfungen zuerst; CI-Läufe zur Validierung auf kostenlosen Standard-Runnern sind ohne zusätzliche Freigabe zulässig (Push/PR/Merge/Deployment bleiben freigabepflichtig).

## Datenschutz und Sicherheit

- Keine echten Mitglieder-, Zahlungs- oder Produktionsdaten verwenden oder in Prompts, Logs, Fixtures oder Screenshots übernehmen.
- `local-data/` nicht committen, nicht in Tickets/PRs kopieren und nicht an Modelle oder Dritte übermitteln.
- Keine echten E-Mails versenden; Mailpit bleibt lokaler Testtransport. Keine Zahlungen, keine Produktion, kein PayPal-Live.
- Screenshots und PDFs dürfen ins Repository (Owner-Bestätigung), Quell-Credentials und `local-data/` niemals.
- Bei einem Reset zuerst die lokalen Auswirkungen prüfen; destruktive Befehle nur mit `CONFIRM=local-dev` und Owner-Freigabe.
