"""Unreviewed CMS drafts for the club's legal pages.

The drafts intentionally contain no personal data (R10). The board must
replace all ``[[...]]`` placeholders in the CMS editor and obtain a legal
review before publication. Publishing the restricted imprint/privacy pages is
already blocked by the CMS until #39/#74 is resolved.
"""

DRAFTS = {
    "imprint": {
        "title": "Impressum",
        "description": "Impressum des Imkervereins Brohltal – Entwurf mit offenen Angaben.",
        "body": """ENTWURF – NICHT VERÖFFENTLICHEN. Platzhalter [[...]] vor Veröffentlichung ersetzen und rechtlich prüfen lassen (B08/G1).

Impressum

Angaben gemäß § 5 Digitale-Dienste-Gesetz (DDG)

Imkerverein Brohltal
[[Anschrift des Vereins / Zustellanschrift – vom Vorstand zu bestätigen]]
Sitz des Vereins: Burgbrohl

Vertretung nach § 26 BGB:
[[1. Vorsitzende/r: Name]]
[[2. Vorsitzende/r: Name]]
[[Kontakt/Anschrift der Vertretung, wie sie veröffentlicht werden soll]]

Kontakt:
[[Postanschrift]]
Kontaktformular: [[Link/Route zum Kontaktformular]]
[[Telefon und/oder E-Mail, falls veröffentlicht]]

Registereintrag:
[[Falls vorhanden: Vereinsregister, Amtsgericht, Registernummer. Andernfalls: "Ein Registereintrag besteht nicht." – bitte bestätigen]]

Umsatzsteuer-Identifikationsnummer:
[[Falls vorhanden gemäß § 27a UStG; andernfalls Angabe weglassen – bitte bestätigen]]

Verantwortlich für den Inhalt nach § 18 Abs. 2 MStV:
[[Nur falls einschlägig: Name und Anschrift; rechtlich prüfen]]

Hinweis: Dieser Entwurf ist nicht rechtlich geprüft. Vor einer Veröffentlichung sind alle Platzhalter durch den Vorstand zu bestätigen und die Angaben rechtlich zu prüfen (B08/G1).""",
    },
    "privacy": {
        "title": "Datenschutz",
        "description": "Datenschutzinformationen des Imkervereins Brohltal – Entwurf mit offenen Angaben.",
        "body": """ENTWURF – NICHT VERÖFFENTLICHEN. Platzhalter [[...]] vor Veröffentlichung ersetzen und rechtlich prüfen lassen (B08/G1/G2).

Datenschutzinformationen

1. Verantwortliche Stelle

Verantwortlich für die Verarbeitung personenbezogener Daten ist der Imkerverein Brohltal, [[Anschrift des Vereins / Zustellanschrift – vom Vorstand zu bestätigen]], Sitz: Burgbrohl. Der Verein wird nach § 26 BGB durch den Vorstand vertreten: [[1. Vorsitzende/r: Name]] und [[2. Vorsitzende/r: Name]]. [[Kontakt/Anschrift der Vertretung bestätigen]]

Kontakt in Datenschutzangelegenheiten: per Post an [[Anschrift]] oder über das Kontaktformular [[Link/Route]]. [[Ein Datenschutzbeauftragter ist nicht benannt; vom Vorstand bestätigen.]]

Aufsichtsbehörde: Der Landesbeauftragte für Datenschutz und die Informationsfreiheit Rheinland-Pfalz, Hintere Bleiche 34, 55116 Mainz, poststelle@datenschutz.rlp.de, https://www.datenschutz.rlp.de/.

2. Geltung und Zwecke

Diese Informationen gelten für die Website, das Mitgliederportal und die Vereinsverwaltung. Grundlage sind die Datenschutzhinweise des Imkervereins Brohltal (Stand Januar 2019) sowie die technische Dokumentation des Portals. Die Rechtsgrundlagen für die neuen Portalverarbeitungen sind noch nicht abschließend festgelegt (B08); offene Angaben sind mit [[...]] markiert. Eine rechtliche Prüfung steht aus.

3. Mitgliedschaft und Vereinsverwaltung

3.1 Zwecke: Durchführung der Mitgliedschaft, Einladungen zu Versammlungen und Veranstaltungen, Protokollversand, Weiterleitung von Verbands- und Vereinsinformationen, Beitragszahlungen, Ehrungen, Vereinschronik, interne Kontaktaufnahme sowie – nach gesonderter Einwilligung – externe Kontaktaufnahme.

3.2 Daten: Kontaktdaten (Name, Vorname, Anschrift, Telefon, ggf. E-Mail-Adresse), Geburtsjahr/Alter (Beitragsberechnung, Ehrungen), Anzahl der Bienenvölker (Beitragsberechnung), Fotos (Ehrungen und Veranstaltungen), ggf. Bankdaten (Beitragszahlungen, Fördermittel), Mitgliedschaftsstatus und -historie, Typ, Ehrungen, Vorstandstätigkeit sowie bei juristischen Personen Organisations- und Vertretungsangaben. Soweit gesetzlich erforderlich, werden Nachweise zu Minderjährigen oder Vertretungsberechtigten verarbeitet.

3.3 Rechtsgrundlagen: nach den bisherigen Hinweisen Art. 6 Abs. 1 lit. b DSGVO für die Erfüllung des Mitgliedschaftsverhältnisses, Art. 6 Abs. 1 lit. a DSGVO für Daten, die nicht zur Vertragserfüllung erforderlich sind, Art. 6 Abs. 1 lit. f DSGVO für Veröffentlichungen und Vereinschronik sowie Art. 6 Abs. 1 lit. c DSGVO für gesetzliche Aufbewahrungspflichten [[im Einzelnen prüfen]]. Für die neuen Portalverarbeitungen sind die Rechtsgrundlagen je Zweck durch den Vorstand festzulegen (B08).

3.4 Empfänger: Imkerverband Rheinland e. V., Kreisimkerverband Ahrweiler e. V., Deutscher Imkerbund e. V. (bei Bestellung von Gewährverschlüssen) sowie die einziehende Bank. Die Kontaktdaten der Mitglieder werden nach der bisherigen Regel zum Zwecke der internen Kontaktaufnahme in Form einer Gesamtmitgliederübersicht an alle Mitglieder weitergegeben. [[Alte Regel, vom Vorstand zu bestätigen; der Widerspruch zum aktuellen Datenschutzkonzept (Verzeichnisse nur mit getrennter, widerrufbarer Einwilligung) ist zu klären.]] Eine externe Kontaktaufnahme über die Vereinsseite erfolgt nur nach gesonderter Einwilligung. Interne Zugriffe sind auf berechtigte Rollen beschränkt; Hosting- und Backup-Dienstleister [[Platzhalter]] werden nur im erforderlichen Umfang eingebunden.

3.5 Speicherdauer: Die personenbezogenen Daten werden für die Dauer der Mitgliedschaft gespeichert. Mit Beendigung der Mitgliedschaft werden die Datenkategorien gemäß den gesetzlichen Aufbewahrungsfristen weitere zehn Jahre vorgehalten und dann gelöscht; in dieser Zeit ist die Verarbeitung eingeschränkt. Bestimmte Datenkategorien werden zum Zweck der Vereinschronik unbefristet gespeichert: Vorname, Nachname, Wohnort, Ehrungen und ggf. Art der Vorstandstätigkeit; dies stützt sich auf ein berechtigtes Interesse an der zeitgeschichtlichen Dokumentation. Die übrigen Daten (z. B. Bankdaten, Anschrift, Kontaktdaten) werden nach den alten Hinweisen mit Beendigung der Mitgliedschaft gelöscht. [[Die alten Hinweise sind insoweit widersprüchlich, als einerseits alle Datenkategorien zehn Jahre vorgehalten und andererseits Bank-, Anschrift- und Kontaktdaten bereits mit Beendigung gelöscht werden; Klärung durch Vorstand und Rechtsprüfung erforderlich.]] [[Fristen für Fotos, Anträge, Nachweise und weitere Kategorien sind offen.]]

4. Online-Portal: Konto, Anmeldung und Sicherheit

4.1 Daten: E-Mail-Adresse (Login), Passwort-Hash, MFA-Geheimnis (verschlüsselt) und Wiederherstellungscodes (Hash), Einladungs-, Passwort-Reset- und E-Mail-Wechsel-Token (nur als Hash), Zeitstempel, Login- und Sicherheitsmetadaten (u. a. letzter vollständig erfolgreicher Login), Rollen- und Rechtezuordnungen, Audit-Einträge, Session- und CSRF-Cookies.

4.2 Zweck: Bereitstellung und Absicherung des Kontos, Authentifizierung, MFA, Einladungen, Adresswechsel, Rechteverwaltung und Nachvollziehbarkeit.

4.3 Rechtsgrundlage: [[offen (B08) – je Zweck prüfen]].

4.4 Speicherdauer: Session 8 Stunden Inaktivität bzw. bis Browser-/Logout; Einladung 30 Tage; Passwort-Reset 30 Minuten; E-Mail-Wechsel-Token 24 Stunden; MFA-Geheimnis und Wiederherstellungscodes bis Ersetzung. [[Bereinigung von Login-Metadaten, Session-Zeilen, E-Mail-Wechsel-Nachweisen und Audits offen.]]

4.5 Empfänger: berechtigte Vereinsverwaltung; Mailversand lokal/Test bzw. später freigegebener SMTP-Dienst [[Platzhalter]]; Hosting/Backup [[Platzhalter]].

5. Mitgliedsantrag, Kontaktformular und Anfragen

5.1 Mitgliedsantrag: Anrede, Geburtsdatum (optional), Mobiltelefon, Haltungsabsicht, Völkerzahl, Mitteilung, Satzungsanerkennung, Name, E-Mail-Adresse, Anschrift, Telefon (optional), Datenschutz-Hinweisversion, Zeitstempel, Token-Hash sowie Entscheidung und Beschlussreferenz. Für unbestätigte Anträge ist eine Löschung 7 Tage nach Ablauf vorgesehen; die technische Bereinigung setzt einen freigegebenen Worker-/Mailbetrieb voraus [[Umsetzung und Freigabe prüfen]]. Bestätigte Anträge werden bis zur Festlegung der Löschfrist [[offen]] aufbewahrt. Rechtsgrundlage: [[offen (B08)]].

5.2 Kontaktformular: Name (optional), E-Mail-Adresse, Betreff, Nachricht und Submission-ID. Für die verschlüsselte Outbox-Nutzlast ist eine Löschung spätestens nach 24 Stunden vorgesehen, für technische Metadaten nach 30 Tagen; die Bereinigung setzt einen freigegebenen Worker- und Mailbetrieb voraus. Rate-Limit-Schlüssel werden als HMAC gespeichert. Rechtsgrundlage: [[offen (B08)]].

5.3 Empfänger: zuständige Vereinsverwaltung und Mailversand; Hosting/Backup [[Platzhalter]].

6. Veranstaltungen, Anmeldungen und Kalender

Daten: Termindaten, Anmeldestatus, Warteliste, Mitgliedsbezug, Name und ggf. E-Mail von Gästen, Erinnerungs- und Benachrichtigungsstatus sowie persönliche Kalender-Feed-Token (nur Hash, widerrufbar) und Audit-Daten. Öffentliche Termine enthalten keine Namen; Feed-Tokens gelten nur für das jeweilige Konto. [[Rechtsgrundlage und Fristen offen.]]

7. Geräteausleihe und Reservierungen

Daten: Mitgliedsbezug, Gerät, Reservierungs- und Ausleihzeitraum, Status, Ausgabe- und Rückgabeangaben, Zustand/Zubehör, Notiz, ggf. Standort/Verbleib als Freitext, Erinnerungs- und Benachrichtigungsstatus sowie Historie/Audit. [[Rechtsgrundlage und Fristen offen.]]

8. Sammelbestellungen, Lieferanten und Abholung

Daten: Bestellnummer, Mitgliedsbezug, Bestellpositionen, Preis- und Mengen-Snapshots, Zahlungsfälligkeit, Abholstatus, Bestätigungs- und Stornierungsangaben, Benachrichtigungsstatus, Audit sowie Lieferanten- und Wareneingangsdaten (Firmendaten). [[Rechtsgrundlage und Fristen offen.]]

9. Beiträge, Zahlungen und Kasse

Daten: Mitglied, Beitragszeitraum, Tarif- und Völkerangaben, Forderungen, Zahlungen, Spenden (ggf. Spendername), Refunds, Bankverbindung/IBAN in der Beitragsrichtlinie, Kassenbelege (Datum, Betrag, Zweck, Referenz, optional Zahler/Empfänger), PDF-Bescheinigungen, Verbandsmeldungen sowie Export- und Auditdaten. Rechtsgrundlage: Mitgliedschaftsverhältnis und gesetzliche Aufbewahrungs- und Buchführungspflichten [[im Einzelnen prüfen]]; Fristen [[offen, steuer- und aufbewahrungsrechtlich zu klären]].

Empfänger: zuständige Vereinsverwaltung, Kassenprüfer, Bank, Verbände (manuelle Meldung/Abführung) sowie ggf. ein späterer Zahlungsdienst nur nach gesonderter Freigabe und AVV; Hosting/Backup [[Platzhalter]].

10. Rundschreiben, E-Mails und Benachrichtigungen

Daten: Empfängeradresse, Betreff und Inhalt, verschlüsselte Outbox-Nutzlast (Löschung spätestens nach 24 Stunden vorgesehen; Bereinigung setzt Worker- und Mailbetrieb voraus), Versandmetadaten (30 Tage), HMAC-E-Mail-Digest in Versand-Snapshots, In-App-Benachrichtigungen ohne Titel, Texte oder personenbezogene Daten (maximal 200 sichtbare und 200 Tombstones je Konto) sowie Präferenzen und Audit-Daten. Pflichtmitteilungen (u. a. Konto/Sicherheit, Zahlung/Beiträge, Leihpflichten, gesetzliche/Vereinspflichten) sind nicht abbestellbar. Optionale Kategorien (derzeit Termine und News) sind standardmäßig aktiv und können in den Kontoeinstellungen angepasst werden; die Rechtsgrundlage ist [[offen (B08)]]. [[Fristen für fachliche Statusfelder offen.]]

11. Website, CMS, öffentliche Profile und Suche

CMS: Inhalte, Autor/Speicherzeit, Revisionen, Medien und Veröffentlichungsdaten; öffentliche und interne Redaktionsinhalte; Audits. [[Fristen offen.]]

Öffentliche Mitgliederprofile: freiwillig, standardmäßig privat und nur nach ausdrücklicher, widerrufbarer Einwilligung. Felder sind Name, Ort, ggf. öffentliche E-Mail/Telefonnummer, Völkerzahl, Funktion, Honigangebot, Beschreibung, Website und Profilbild. Ein Widerruf deaktiviert die Projektion; gespeicherte Felder und Bilder bleiben bis zur Löschung [[Frist offen]] gespeichert. Öffentliche Suchmaschinen-Caches können nicht sofort gelöscht werden.

Fotos und Veranstaltungsberichte: nach den bisherigen Hinweisen auf Basis berechtigten Interesses (Art. 6 Abs. 1 lit. f DSGVO). [[Rechtliche Prüfung und Abgrenzung zur Einwilligung offen.]]

Suche: Der Suchbegriff wird nicht gespeichert; Zugriffsrechte werden bei der Suche geprüft. Es werden keine externen Tracker oder Analysedienste eingesetzt.

12. Protokolle, Logs und Backups

Technische Logs (Django, Gunicorn, Caddy, Worker) können Zugriffszeiten, IP- und Verbindungsmetadaten sowie gekürzte Angaben enthalten; Token, Such- und Query-Parameter werden redigiert. Eine völlige Freiheit von personenbezogenen Daten ist nicht garantiert. Aufbewahrung und Logrotation sind [[offen]].

Fachliche Audits sind überwiegend unveränderlich und enthalten Akteur, Aktion, Zeit sowie teilweise personenbezogene Änderungswerte (z. B. Vorher/Nachher-Werte von Stammdaten, Gästenamen, historische Namen). [[Fristen offen.]]

Backups (PostgreSQL, Medien, Caddy-Zustand, Konfiguration und Schlüssel) enthalten personenbezogene Daten. Verschlüsselte Offsite-Sicherung, getrennte Zugangsdaten, Schlüssel-Custody, Retention und Restore-Reconciliation sind [[offen/Platzhalter]]. Gelöschte oder berichtigte Daten können bis zum Ablauf der Backup-Retention in älteren Backups fortbestehen; nach einem Restore werden zwischenzeitliche Löschungen und Widerrufe erneut angewandt.

13. Cookies und Browser-Speicher

Notwendige Session- und CSRF-Cookies dienen Anmeldung und Formularen (Session 8 Stunden Inaktivität bzw. Browser-Close; in Produktion HttpOnly, Secure, SameSite). Lokaler Browser-Speicher wird nur für den Navigationszustand verwendet (Konto-/Gruppenkennung ohne Inhalte). Es gibt keine Analyse- oder Marketing-Cookies und keine externen Tracker. [[Cookie-Dokumentation und Rechtsgrundlagen vor Go-live prüfen.]]

14. Empfänger, Dienstleister und Drittland

[[Hosting-, Backup-, SMTP- und Zahlungsdienstleister: Platzhalter. Auftragsverarbeitungsverträge nach Art. 28 DSGVO sind zu prüfen oder abzuschließen; Standort und Drittlandtransfer offen.]] Empfänger erhalten nur den für ihre Aufgaben erforderlichen Zugriff; Zugriffe sind rollen- und objektbasiert, MFA-geschützt und protokolliert.

15. Ihre Rechte

Sie haben nach Maßgabe der DSGVO das Recht auf Auskunft (Art. 15), Berichtigung (Art. 16), Löschung (Art. 17), Einschränkung der Verarbeitung (Art. 18), Datenübertragbarkeit (Art. 20), Widerspruch gegen die Verarbeitung (Art. 21) und Beschwerde bei einer Aufsichtsbehörde (Art. 77), insbesondere bei der oben genannten Aufsichtsbehörde. Eine erteilte Einwilligung können Sie jederzeit widerrufen; die Rechtmäßigkeit der bis zum Widerruf erfolgten Verarbeitung bleibt unberührt. Zur Ausübung Ihrer Rechte wenden Sie sich per Post an [[Anschrift]] oder über das Kontaktformular [[Link/Route]]. [[Ein vollständiger Auskunfts- und Löschprozess ist noch einzurichten.]]

16. Herkunft der Daten und Automatisierung

Die Daten stammen grundsätzlich aus dem Erwerb der Mitgliedschaft, aus Anträgen, Kontaktanfragen, der Nutzung des Portals, von Ihnen bereitgestellten Inhalten oder aus Ihrer Anmeldung als Gast. [[Weitere Quellen, z. B. Verbands- oder Altunterlagen, vom Vorstand zu bestätigen.]] Eine automatisierte Entscheidungsfindung oder Profilbildung findet nicht statt. [[Bestätigen.]]

17. Stand und offene Prüfpunkte

Entwurf vom 23.12.2026 auf Grundlage der Datenschutzhinweise des Imkervereins Brohltal (Stand Januar 2019), der Satzung (17.03.2019), der Vereinsseite und der technischen Dokumentation. Nicht rechtlich geprüft; B08/G1/G2 offen. Platzhalter [[...]] müssen vor Veröffentlichung durch den Vorstand bestätigt und ersetzt werden; Rechtsgrundlagen, AVV, Löschfristen und Betroffenenprozesse sind vor Produktivbetrieb zu klären.""",
    },
}


def payload(key):
    """Return a fresh CMS payload for a legal draft key."""
    return dict(DRAFTS[key])
