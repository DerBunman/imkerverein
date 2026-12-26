# Befunde aus Etappe 1 (Pilot)

Stand: 21.12.2026. Gesammelt beim Aufbau der lokalen Demo-Instanz, beim idempotenten Seed und bei den Screenshot-/PDF-Prüfungen. Es wurden keine Änderungen an `src/` vorgenommen.

Sicherheits- und rechtebezogene Beobachtungen stehen ausschließlich in `local-data/BEFUNDE-SICHERHEIT.md` (nicht eingecheckt).

## B1 – `make backup` scheiterte vor dem lokalen Reset an inkonsistenten CMS-Medien

- **Beobachtung:** Vor dem frischen Aufsetzen der lokalen Instanz brach `make backup` ab, weil `audit_cms_media` im damaligen lokalen Bestand `invalid references: 1` meldete. Der Reset wurde anschließend nach ausdrücklicher lokaler Freigabe ausgeführt.
- **Nachprüfung nach Reset/Seed:** `audit_cms_media --check` meldet `Assets: 10; missing: 0; size mismatch: 0; invalid references: 0; unused assets: 0; orphaned files/directories: 0`.
- **Bewertung:** Der Altbestand ist durch den lokalen Reset nicht mehr reproduzierbar; die Ursache der damaligen ungültigen Referenz wurde nicht abschließend geklärt. Vor Etappe 2 sollte ein Backup/Restore-Test mit der frisch geseedeten Instanz eingeplant werden. Kein Fix in `src/`.
- **Nachtrag 22.12.2026:** Der lokale synthetische Backup-/Restore-Drill auf der frisch geseedeten Instanz war erfolgreich (Details und Grenzen in [LOCAL_DEVELOPMENT.md](../LOCAL_DEVELOPMENT.md#lokaler-backup-restore-drill-72)). Marker-Daten und -Medien wurden entfernt, DB-/Medienbestand und Mail-Sperre korrekt wiederhergestellt; die damalige Altbestandsursache bleibt historisch offen.

## B2 – Ehrenmitgliedschaft ist im UI gesperrt (Portal-Verleihvorgang noch nicht freigegeben)

- **Beobachtung:** Der Menüpunkt „Ehrenmitgliedschaft verleihen“ im Mitgliedschaftslebenszyklus zeigt den Status „Noch nicht freigegeben“ und erklärt die rein lokale Ehrenmitgliedschaft (kein IVR-/DIB-Ehrenstatus) mit den Typen `HONORARY` (mit Bienen, aktiv) und `HONORARY_NO_BEES` (ohne Bienen, passiv). `member_admin.admit_manually` akzeptiert außerdem nur die Satzungsklassen `ordinary` und `passive`.
- **Konsequenz für die Demo:** Die Regelversionen für `ORDINARY`, `PASSIVE`, `HONORARY` und `HONORARY_NO_BEES` sind genehmigt; Mitglieder werden aber nur `ORDINARY` oder `PASSIVE` zugeordnet. Es wurden bewusst keine Ehrenmitgliedschaften an der Produktoberfläche vorbei angelegt.
- **Bewertung:** Kein Fehler der Demo, sondern ein noch nicht freigegebener Verwaltungsvorgang; die fachliche Definition ist durch Owner-Präzisierung 26.12.2026 geklärt. In der Anleitung werden keine Ehrenmitgliedschafts-Funktionen beschrieben.

## B3 – Schmale Spalten in den Portaltabellen brechen Status/Aktion um

- **Beobachtung:** In den 1280×800-Aufnahmen von „Meine Reservierungen“, „Meine Ausleihen“, „Sammelbestellungen“ und „Meine Bestellungen“ brechen Wörter wie „Bestätigt“, „Ausgeliehen“, „Bestellung ändern“ und „Ansehen“ in den schmalen Tabellenspalten um (z. B. „Bestäti gt“, „Ansehe n“, „Bestellu ng ändern“). Die Funktion bleibt bedienbar und verständlich.
- **Bewertung:** Rein optischer UI-Befund; kein Fix im Pilotumfang. Für Etappe 2 kann die Spaltenbreite/Textumbruch-Regel geprüft werden.

## B4 – Lokale Hinweisbalken werden in den Screenshots ausgeblendet

- **Beobachtung:** Die Startseite zeigt im lokalen Entwicklungsstack den Balken „Designvorschau (lokal)“; das Portal zeigt „Lokaler Testmodus … simuliertes Datum 02.01.2027“. Beides sind beabsichtigte Schutz-/Testfunktionen der lokalen Instanz, für die Mitgliederanleitung aber nur Ballast.
- **Bewertung:** Die finalen Screenshots blenden diese beiden lokalen Hinweisbalken ausschließlich per Screenshot-CSS aus (`section[aria-label="Lokaler Testmodus"]`, `.preview-panel`); die Anwendung selbst wurde nicht geändert. `devtools/capture_anleitung.py` dokumentiert das Vorgehen im Manifest.

## B5 – Native Datums-/Zeitfelder in der Headless-Aufnahme

- **Beobachtung:** Auf der Geräte-Detailseite zeigen die nativen Eingabefelder für Datum und Uhrzeit das Platzhalterformat der Browser-Locale (`mm/dd/yyyy`, `--:-- --`), obwohl die Seitensprache Deutsch ist. Die deutsche Oberfläche und die übrigen Texte sind korrekt.
- **Bewertung:** Aufnahme-/Browserlocale-Eigenheit; in einem deutsch lokalisierten Browser erscheint das gewohnte deutsche Format. Kein Anwendungsfehler, kein Eingriff in die Seite für die Screenshots.

## B6 – Quellseiten-Bilder und urheberrechtlich unbedenkliche Alternativen

- **Beobachtung:** Die alte IV-Brohltal-Seite enthält neben Logo und Bienenfoto auch Artikel als Textbilder und eine Mitgliederliste mit personenbezogenen Daten. Diese beiden Bilder wurden nicht übernommen. Die Bildgenerierungsfunktion der Arbeitsumgebung war mit `Invalid credential` nicht nutzbar.
- **Konsequenz:** Für News und öffentliche Profile wurden eigene, ursprünglich gestaltete SVG-Illustrationen erstellt und als PNG gerendert. Sie enthalten keine realen Personen, keine kopierten Figuren und keine fremden Logos.
- **Bewertung:** Vor einer späteren öffentlichen Nutzung sollten die Verwendungsrechte für die beiden von der Quellseite übernommenen Dateien (Wappen/Logo, Bienenfoto) durch den Verein bestätigt werden.

## B7 – Testumfang der Formularstrecken

- **Getestet:** Startseite, Anmeldung, Zwei-Faktor-Anmeldung (TOTP) mit anschließendem Dashboard, Mein Profil, Sicherheit, öffentliches Profil, Benachrichtigungen, Gerätekatalog, Gerätedetail, Reservierungsliste/-detail, Ausleihliste/-detail, Mobilansicht, Sammelbestellungen mit Kampagnendetail, „Meine Bestellungen“ und Bestelldetail (inkl. angelegter Beispielbestellung), Terminliste/-detail mit Anmeldung, Jahresmeldungen, Meine Beiträge, interne Nachrichten, Meine Dokumente, Vereinsdokumente sowie die Verwaltungsübersichten für Geräte, Bestellungen, Redaktion/WYSIWYG-Editor, Termine, Mitglieder, Rollen/Rechte, Finanzen/Beiträge, Vereinsidentität, Dokumente, Rundschreiben, Jahresablauf und Jahresmeldungen; Öffnen der Einladungsseite über den Mailpit-Link (Formular nicht abgeschickt, um die Einladung für die Demo zu erhalten); Anfordern eines Passwort-Links (Weiterleitung und Testmail in Mailpit), ohne das Demo-Passwort zu ändern.
- **Nicht vollständig durchgespielt:** Abschluss der Kontoeinladung mit Kontoanlage sowie Abschluss eines Passwort-Resets mit neuem Passwort. Beide Strecken sind vorhanden und werden in der Anleitung nur im Rahmen der sichtbaren Schritte beschrieben; ein vollständiger Durchlauf mit Zurücksetzen der Demo-Zugangsdaten bleibt für eine spätere Prüfung offen.

## B8 – Ameisensäure als Beispiel für Sammelbestellungen

- **Beobachtung:** Die Ameisensäure-Kampagne wurde mit Katalogprodukten, Fixpreisen, offenem Bestellfenster und einer verbindlichen Beispielbestellung für Maja angelegt. Die Bestellung erzeugt im lokalen Ledger eine offene Forderung; es gibt keine Online-Zahlung und keine echten Zahlungen.
- **Bewertung:** Das Thema wird in Kapitel 4 „Sammelbestellungen“ als normales Mitgliederverfahren erklärt; eine eigene Arzneimittel-Sonderanleitung entsteht nicht. `audit_finance_integrity` und `audit_payment_ledger` bleiben nach dem Seed ohne Befund.

## B9 – Bildfelder in den vorhandenen Modulen

- **Beobachtung:** Für Seiten, Nachrichten, Theme (Logo/Titelbild) und freiwillige öffentliche Mitgliedsprofile sind Bildfelder vorhanden und befüllt. Die Modelle für Geräte, Termine und Sammelbestellungen besitzen derzeit keine eigenen Bildfelder.
- **Konsequenz:** Passende Illustrationen wurden dort eingesetzt, wo die Anwendung Bilder vorsieht: als Titelbild, Seiten-/News-Titelbilder und Profilbilder. Geräte- und Ameisensäure-Themen sind über die verknüpften News-/Seiteninhalte bebildert; es wurden keine Schema- oder `src/`-Änderungen für zusätzliche Bildfelder vorgenommen.
- **Bewertung:** Kein Fehler, sondern der aktuelle Funktionsumfang. Weitere Bildfelder wären eine Produktentscheidung für eine spätere Etappe.


## B10 – Mitglieder-PDF und geschlossene Funktions-PDFs

- **Beobachtung:** Die ursprünglichen Rollen-PDFs enthielten allgemeine Einladungs-/Kontokapitel und waren an Rollennamen statt an Website-Funktionen gebunden. Auf Owner-Feedback wurde die Struktur auf ein vollständiges Mitglieder-PDF und elf geschlossene Funktions-PDFs umgestellt (`funktionen.json`, `ausgaben/mitglied.pdf`, `ausgaben/funktionen/*.pdf`, Einzelkapitel der Mitglieder unter `ausgaben/kapitel/`).
- **Bewertung:** Funktions-PDFs erklären ausschließlich ihre jeweilige Verwaltungsfunktion; Mitgliederfunktionen stehen im Mitglieder-PDF. Die Demo-Daten enthalten zusätzlich Völkermeldungsjahr/Reports, interne Nachricht, zwei geschützte Dokumente, Terminanmeldungen und eine Beispielbestellung. Screenshots werden für alle Funktionen mit passenden Demo-Konten erzeugt (99 PNGs). Keine Rollen-PDFs mehr.
