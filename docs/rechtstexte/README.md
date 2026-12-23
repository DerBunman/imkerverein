# Rechtstexte und Datenschutzdokumente – Entwürfe

**Status: ungeprüfte Entwürfe, Stand 23.12.2026.** Es liegt keine rechtliche Freigabe vor. Die offenen Vorstandsentscheidungen B08 (Datenschutz, Einwilligungen, Inhaltsrechte), die Freigaben G1 (öffentliche Inhalte, Rechte, Rechtstexte) und G2 (Mitgliedschaft, Datenschutz, Datenmigration) bleiben offen (siehe [`RELEASE_GATES.md`](../RELEASE_GATES.md) und [`vorstand.tex`](../anleitung/entscheidungen/vorstand.tex)). Keine Veröffentlichung, kein Produktivbetrieb und keine echten Daten.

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

## Umsetzung in den CMS-Seiten

- Die CMS-Seiten `imprint` und `privacy` sind als `RESTRICTED` geschützt; eine Veröffentlichung ist im CMS bis zur Klärung von #39/#74 gesperrt.
- Beim ersten Öffnen einer noch leeren Seite im CMS-Editor wird der Entwurf aus [`src/website/legal_drafts.py`](../../src/website/legal_drafts.py) vorbelegt. Die Redaktion ergänzt die Platzhalter `[[...]]` und speichert den Entwurf.
- Die lokale Demo-Befüllung (`devtools/seed_demo.py`) legt für beide Seiten ausschließlich Entwürfe an und veröffentlicht sie nicht.
- Die Entwürfe enthalten bewusst keine echten Namen, Anschriften, E-Mail-Adressen, Anbieter- oder Vertragsdaten. Diese Angaben sind im CMS beziehungsweise in den internen, nicht versionierten Unterlagen zu ergänzen.

## Offene Punkte vor jeder Veröffentlichung

1. Vorstandsbeschluss zu B08 und rechtliche Prüfung der Texte (insbesondere Rechtsgrundlagen, Fotos/Verzeichnis, Widerspruch bei den Mitgliederfristen, Impressumspflichten).
2. Konkrete Angaben zu Verantwortlichen, Vertretung, Anschrift, Kontakt, Registereintrag und ggf. Umsatzsteuer-Identifikationsnummer. Das Kontaktformular ist produktiv bis zur Freigabe (#45/#47) deaktiviert; vor Veröffentlichung muss eine erreichbare elektronische Kontaktmöglichkeit (Formular oder E-Mail) und eine Postanschrift bestehen.
3. Hosting-/Backup-/SMTP-/Zahlungsdienstleister, Standort, Drittlandtransfer und abgeschlossene AVV nach Art. 28 DSGVO; AVV-Muster in [`AVV.md`](AVV.md).
4. Verbindliche Löschfristen für alle offenen Kategorien und ein dokumentierter Auskunfts-/Löschprozess einschließlich Dateien, Backups und Restore-Reconciliation (#71).
5. G1-/G2-Freigabe; unabhängige Prüfung nach R28, soweit erforderlich. Bis dahin keine Veröffentlichung und kein Produktivbetrieb.
