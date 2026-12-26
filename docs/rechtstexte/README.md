# Rechtstexte und Datenschutzdokumente – Entwürfe

**Status: ungeprüfte Entwürfe, Stand 23.12.2026, fachlich aktualisiert am 26.12.2026.** Es liegt keine rechtliche Freigabe vor. B08 (Datenschutz, Einwilligungen, Inhaltsrechte) ist durch die Auftraggeberfestlegung vom 26.12.2026 fachlich abschließend erledigt; die Rechtstexte bleiben jedoch ungeprüfte Entwürfe. Die Freigaben G1 (öffentliche Inhalte, Rechte, Rechtstexte) und G2 (Mitgliedschaft, Datenschutz, Datenmigration) bleiben offen (siehe [`RELEASE_GATES.md`](../RELEASE_GATES.md) und [`vorstand.tex`](../anleitung/entscheidungen/vorstand.tex)). Keine Veröffentlichung, kein Produktivbetrieb und keine echten Daten.

## Grundlagen

- Alte Vereinsseite: `imkerverein-brohltal.de` leitet auf die Unterseite des Kreisimkerverbands Ahrweiler e. V. um. Dort liegen die **Datenschutzhinweise des Imkervereins Brohltal (Stand Januar 2019)**, die **Satzung vom 17.03.2019** und die Beitragsordnung. Ein eigenständiges Impressum des Imkervereins Brohltal existiert dort nicht; das Impressum der Seite gehört dem Kreisimkerverband und verweist für die Unterseiten auf die jeweilige Eigenverantwortung der Imkervereine.
- Technische und organisatorische Grundlagen im Repository: [`PRIVACY_CONCEPT.md`](../PRIVACY_CONCEPT.md), [`SECURITY_OPERATIONS.md`](../SECURITY_OPERATIONS.md), [`BACKUP_RESTORE.md`](../BACKUP_RESTORE.md), [`OPERATIONS.md`](../OPERATIONS.md), [`DATA_MODEL.md`](../DATA_MODEL.md), [`ASSET-LICENSES.md`](../../ASSET-LICENSES.md) sowie die Modul- und Betriebsdokumentation.
- Altdokumente der alten Vereinsseite (Datenschutzhinweise, Satzung, Beitragsordnung) sind nicht Teil dieses öffentlichen Repositories. Personenbezogene Angaben (Namen, Anschriften, E-Mail-Adressen) werden gemäß R10 nicht in das Repository übernommen.

## Dateien

| Datei | Inhalt | Verwendung |
|---|---|---|
| [`IMPRESSUM.md`](IMPRESSUM.md) | Entwurf der CMS-Seite `imprint` mit Platzhaltern | Im CMS-Editor vorbelegt; vor Veröffentlichung ausfüllen und rechtlich prüfen |
| [`DATENSCHUTZ.md`](DATENSCHUTZ.md) | Entwurf der Datenschutzinformation / CMS-Seite `privacy` mit Platzhaltern | Im CMS-Editor vorbelegt; vor Veröffentlichung ausfüllen und rechtlich prüfen |
| [`VERARBEITUNGSVERZEICHNIS.md`](VERARBEITUNGSVERZEICHNIS.md) | Entwurf eines Verzeichnisses der Verarbeitungstätigkeiten nach Art. 30 DSGVO | Intern; Vorstand/Datenschutzprüfung |
| [`LOESCHMATRIX.md`](LOESCHMATRIX.md) | Entwurf einer Lösch- und Aufbewahrungsmatrix inkl. offener Fristen | Intern; vor Go-live verbindlich festlegen |
| [`AVV.md`](AVV.md) | Muster und Anbieter-Prüfliste für Auftragsverarbeitung (Hosting/Backup) | Intern; mit Platzhaltern, kein abgeschlossener Vertrag |

## Owner-Vorgaben aus dem Grill vom 23.12.2026 (Entwurfsgrundlage, keine Vorstandsfreigabe)

- **Verantwortliche Stelle:** Imkerverein Brohltal; Anschrift gemäß den alten Datenschutzhinweisen (Januar 2019) – im Repository nur Platzhalter, vom Vorstand zu bestätigen. Sitz gemäß Satzung: Burgbrohl.
- **Vertretung:** nach § 26 BGB durch den 1. und 2. Vorsitzenden (Namen der alten Seite als Entwurfsgrundlage; im Repository nur Platzhalter, vom Vorstand zu bestätigen).
- **Kontakt:** Kontaktformular und Postanschrift; keine persönliche E-Mail-Adresse wird im Repository hinterlegt.
- **Hosting/Backup/AVV:** nur Platzhalter und Muster/Prüfliste; keine Anbieternamen. Die geplante Hosting-Basis (kleiner EU-VPS) und das Offsite-Backup sind laut [`OPERATIONS.md`](../OPERATIONS.md) und [`BACKUP_RESTORE.md`](../BACKUP_RESTORE.md) noch nicht beauftragt bzw. nicht abgeschlossen.
- **Aufbewahrung Mitglieder:** alte Regeln übernehmen (10 Jahre nach Ende der Mitgliedschaft gemäß gesetzlichen Aufbewahrungsfristen, danach Löschung; Chronikdaten unbefristet; übrige Daten mit Ende löschen), als zu bestätigen markiert. Der Widerspruch in den alten Hinweisen (alle Daten zehn Jahre gegenüber sofortiger Löschung von Bank-, Anschrift- und Kontaktdaten) bleibt sichtbar und ist vor Veröffentlichung zu klären.
- **Weitere Fristen:** abgelehnte Anträge, Kontaktanfragen, Betriebslogs, Backups, Audits und sonstige nicht belegte Kategorien bleiben im Entwurf offen; belegte technische Fristen sind als Fakten dokumentiert.
- **Fotos/Verzeichnis:** alte Regel (Veröffentlichung von Fotos/Veranstaltungsberichten auf Basis berechtigten Interesses, internes Mitgliederverzeichnis an alle Mitglieder, externe Kontakte nur nach gesonderter Einwilligung) übernommen. Der Widerspruch zum [`PRIVACY_CONCEPT.md`](../PRIVACY_CONCEPT.md) (öffentliche Profile/Fotos nur mit separater widerrufbarer Einwilligung) und zum technischen Opt-in des öffentlichen Profils bleibt sichtbar; rechtliche Prüfung offen.
- **Impressum:** keine Übernahme der Haftungs-, Link- und Urheberrechtshinweise des Kreisimkerverbands Ahrweiler; eigenständige Pflichtangaben.
- **Datenschutzbeauftragter/Aufsichtsbehörde:** kein eigener Datenschutzbeauftragter benannt; Datenschutzkontakt über den Vorstand; Aufsichtsbehörde ist der Landesbeauftragte für Datenschutz und die Informationsfreiheit Rheinland-Pfalz (offizielle Kontaktdaten geprüft: Hintere Bleiche 34, 55116 Mainz, https://www.datenschutz.rlp.de/).
- **Kennzeichnung:** alle Dokumente sind Entwurf; Vorstandsbeschluss und rechtliche Prüfung stehen aus.

## Auftraggeberfestlegung 26.12.2026 zu B08 (fachlich abschließend)

Quelle: Owner-Angabe vom 26.12.2026 (Grill), Auftraggeberfestlegung – kein behaupteter formaler Vorstandsbeschluss. Grundlage ist das von der Auftraggeberin verlinkte Dokument „Informationspflichten nach Artikel 13 und 14 DSGVO“ (Stand Januar 2019); echte Kontaktdaten und Personennamen daraus werden nicht in das Repository übernommen (R10).

- **Zwecke:** Mitgliedschaftsverwaltung, Versammlungen, Veranstaltungen, Protokolle, Informationen, Beiträge, Ehrungen.
- **Datenkategorien:** Kontakt, Geburtsjahr/Alter, Völkerzahl, Fotos, ggf. Bankdaten.
- **Rechtsgrundlagen:** Art. 6 Abs. 1 lit. b DSGVO (Mitgliedschaftsverhältnis), lit. a für nicht erforderliche Daten, lit. f für Veröffentlichungen/Vereinschronik.
- **Empfänger:** IVR Rheinland, Kreisimkerverband Ahrweiler, DIB (Gewährverschlüsse), einziehende Bank; Kontaktdaten als Gesamtmitgliederübersicht an alle Mitglieder; externe Kontaktaufnahme nur mit Einwilligung.
- **Aufbewahrung:** alle Mitgliedsdaten 10 Jahre nach Ende der Mitgliedschaft (eingeschränkte Verarbeitung), dann Löschung; Chronikdaten (Vorname, Nachname, Wohnort, Ehrungen, ggf. Vorstandstätigkeit) unbefristet aus berechtigtem Interesse. Der Widerspruch in den alten Hinweisen ist damit aufgelöst; so bestätigt.
- **Gesamtmitgliederübersicht:** bleibt erhalten, seit 26.12.2026 im Portal für eingeloggte aktive gebundene Mitglieder mit den festgelegten Kontaktfeldern aller aktiven, nicht archivierten Mitglieder umgesetzt (Name/Organisation, Anschrift, Telefon/Mobil, E-Mail).
- **Fotos/Veranstaltungsberichte:** künftig auf Basis berechtigten Interesses (Art. 6 Abs. 1 lit. f DSGVO); öffentliche Profile bleiben freiwilliges Opt-in.
- **Verantwortlichen-Daten:** echte Anschrift/Vertretung/E-Mail nur in der Instanz konfigurieren, im öffentlichen Repository Platzhalter.
- **Technische Umsetzung:** Die 10-Jahres-Löschung folgt erst in einem späteren Paket #71 (R6: keine destruktive Löschung ohne Freigabe); die Portal-Mitgliederübersicht ist seit 26.12.2026 umgesetzt.
- **Abgrenzung:** Formale Release-Gates G1/G2, die Kennzeichnung als noch nicht rechtsgeprüfte Entwürfe und anbieter-/instanzbezogene Platzhalter (z. B. AVV/Hosting) bleiben unberührt und werden nicht erfunden.

## Umsetzung in den CMS-Seiten

- Die CMS-Seiten `imprint` und `privacy` sind als `RESTRICTED` geschützt; eine Veröffentlichung ist im CMS bis zur Klärung von #39/#74 gesperrt.
- Beim ersten Öffnen einer noch leeren Seite im CMS-Editor wird der Entwurf aus [`src/website/legal_drafts.py`](../../src/website/legal_drafts.py) vorbelegt. Die Redaktion ergänzt die Platzhalter `[[...]]` und speichert den Entwurf.
- Die lokale Demo-Befüllung (`devtools/seed_demo.py`) legt für beide Seiten ausschließlich Entwürfe an und veröffentlicht sie nicht.
- Die Entwürfe enthalten bewusst keine echten Namen, Anschriften, E-Mail-Adressen, Anbieter- oder Vertragsdaten. Diese Angaben sind im CMS beziehungsweise in den internen, nicht versionierten Unterlagen zu ergänzen.

## Offene Punkte vor jeder Veröffentlichung

1. Rechtliche Prüfung der Texte (B08 ist fachlich durch Auftraggeberfestlegung 26.12.2026 abgeschlossen; Rechtsgrundlagen, Fotos/Verzeichnis und Aufbewahrung sind darin bestätigt; offen bleiben formale Rechtsprüfung und Impressumspflichten).
2. Konkrete Angaben zu Verantwortlichen, Vertretung, Anschrift, Kontakt, Registereintrag und ggf. Umsatzsteuer-Identifikationsnummer (nur in der Instanz konfigurieren, im Repository Platzhalter). Das Kontaktformular ist produktiv bis zur Freigabe (#45/#47) deaktiviert; vor Veröffentlichung muss eine erreichbare elektronische Kontaktmöglichkeit (Formular oder E-Mail) und eine Postanschrift bestehen.
3. Hosting-/Backup-/SMTP-/Zahlungsdienstleister, Standort, Drittlandtransfer und abgeschlossene AVV nach Art. 28 DSGVO; AVV-Muster in [`AVV.md`](AVV.md); keine Anbieternamen oder Vertragsdaten erfinden.
4. Verbindliche Löschfristen für die von B08 nicht erfassten offenen Kategorien und ein dokumentierter Auskunfts-/Löschprozess einschließlich Dateien, Backups und Restore-Reconciliation (#71); technische 10-Jahres-Löschung der Mitgliedsdaten #71.
5. G1-/G2-Freigabe; unabhängige Prüfung nach R28, soweit erforderlich. Bis dahin keine Veröffentlichung und kein Produktivbetrieb.
