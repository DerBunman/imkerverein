# Auftragsverarbeitungsvertrag (AVV) – Muster und Anbieter-Prüfliste

**Status: ungeprüfter Entwurf/Muster, Stand 23.12.2026, fachlich aktualisiert am 26.12.2026.** Dieses Dokument ist ein Muster für einen Vertrag zur Auftragsverarbeitung nach Art. 28 DSGVO für Hosting- und Backup-Anbieter des Imkervereins Brohltal sowie eine Prüfliste für die Anbieterauswahl. Es enthält **keine Anbieternamen, keine echten Vertragsdaten und keine echten personenbezogenen Daten**, ist **kein abgeschlossener Vertrag**, keine Rechtsberatung und keine pauschale Aussage zur DSGVO-Konformität. Alle Angaben in `[[...]]` sind Platzhalter. B08 ist durch die Auftraggeberfestlegung vom 26.12.2026 fachlich abschließend erledigt; G1/G2, die anbieter-/instanzbezogenen Vertragsdaten und eine rechtliche Prüfung bleiben offen; siehe [`README.md`](README.md), [`RELEASE_GATES.md`](../RELEASE_GATES.md) und [`vorstand.tex`](../anleitung/entscheidungen/vorstand.tex).

**Verwandte Dokumente:** [`VERARBEITUNGSVERZEICHNIS.md`](VERARBEITUNGSVERZEICHNIS.md), [`LOESCHMATRIX.md`](LOESCHMATRIX.md), [`DATENSCHUTZ.md`](DATENSCHUTZ.md), [`PRIVACY_CONCEPT.md`](../PRIVACY_CONCEPT.md), [`SECURITY_OPERATIONS.md`](../SECURITY_OPERATIONS.md), [`BACKUP_RESTORE.md`](../BACKUP_RESTORE.md), [`OPERATIONS.md`](../OPERATIONS.md), [`ADMINISTRATION.md`](../ADMINISTRATION.md).

## 1. Hintergrund und Geltung

- **Geplante Hosting-/Backup-Struktur:** Laut [`OPERATIONS.md`](../OPERATIONS.md) („Hosting baseline and budget“, „Production deployment“) ist ein kleiner EU-VPS als Planung vorgesehen (1 vCPU, 1 GiB RAM, 30 GB SSD, deutscher Standort, Debian minimal); die Bestellung ist **nicht erfolgt**, G5a und die Kostenfreigabe stehen aus. Anbieter, Anschrift, Standort, Subunternehmer und AVV sind **Platzhalter**.
- **Backup:** Laut [`BACKUP_RESTORE.md`](../BACKUP_RESTORE.md) (Abschnitte 1–5) existieren nur lokale Backup-/Restore-Werkzeuge für synthetische Daten; ein produktives verschlüsseltes Offsite-Backup, Retention, Schlüssel-Custody und Restore-Reconciliation sind **nicht implementiert/validiert** (#73/#96). Der Backup-Anbieter, das Offsite-Ziel und der Standort sind offen.
- **Rollen:** Der Imkerverein Brohltal handelt als Verantwortlicher (Art. 4 Nr. 7 DSGVO); der Anbieter soll als Auftragsverarbeiter (Art. 4 Nr. 8 DSGVO) tätig werden. Ob der Anbieter einzelne Daten für eigene Zwecke verarbeitet (z. B. Abrechnung, Missbrauchsabwehr, Telemetrie), ist vor Vertragsschluss zu klären; eigene Zwecke sind gesondert zu bewerten und dürfen nicht ungeklärt in die Auftragsverarbeitung hineinreichen.
- **Geltung:** Dieses Muster gilt vorrangig für Hosting und Backup. Für spätere SMTP-/Zahlungsdienste sind **separate** Prüfungen und AVV erforderlich; sie sind nicht Gegenstand dieses Musters. Lokale/Testumgebungen mit synthetischen Daten sind keine Produktivverarbeitung; echte Daten dürfen erst nach G2/G5a, AVV und Freigabe verarbeitet werden.
- **Abgrenzung:** Dieses Dokument ersetzt keine Rechtsberatung und keine Vorstandsfreigabe. Vertragsfassung, Anlagen und Nachweise sind **sicher außerhalb des Repositories** aufzubewahren; keine echten Vertragsdaten, Zugangsdaten oder personenbezogenen Daten in dieses Repository aufnehmen (R10).

## 2. Anbieter-Prüfliste (Checkboxen)

### 2.1 Gegenstand, Dauer, Art und Zweck

- [ ] Gegenstand der Verarbeitung (Hosting der Anwendung/Datenbank/Medien; ggf. Backup-Speicherung) und Abgrenzung zu nicht erfassten Diensten (z. B. Domain, DNS, E-Mail, Zahlungsdienst) ist beschrieben.
- [ ] Dauer der Verarbeitung (Vertragslaufzeit, Kündigung, Lösch-/Rückgabefrist, Backup-Nachlauf) ist bestimmt.
- [ ] Art der Verarbeitung (Erheben, Speichern, Bereitstellen, Sichern, Wiederherstellen, Löschen; ggf. Fernwartung) ist beschrieben.
- [ ] Zweck der Verarbeitung ist ausschließlich die Erbringung der vertraglich vereinbarten Leistungen nach dokumentierter Weisung des Verantwortlichen.
- [ ] Keine Verwendung der Daten für eigene Zwecke des Anbieters (insbesondere Werbung, Produktverbesserung, Training, Weitergabe, Verkauf) ohne gesonderte Rechtsgrundlage und ausdrückliche Vereinbarung.
- [ ] Verarbeitungsort(e) und Zugriffswege (Rechenzentrum, Standort, Remote-Zugriff, Support) sind benannt und mit dem Verarbeitungsverzeichnis abgeglichen.

### 2.2 Datenarten und betroffene Personen

- [ ] Datenarten nach [`VERARBEITUNGSVERZEICHNIS.md`](VERARBEITUNGSVERZEICHNIS.md) sind als Anlage 1 beigefügt, insbesondere Mitglieds-/Kontaktdaten, Konto-/Login-/MFA-Daten, Antrags-/Kontakt-/Gästedaten, Finanz-/Zahlungs-/Kassendaten, Veranstaltungs-/Geräte-/Bestelldaten, Rundschreiben-/Outbox-Daten, CMS-/Profildaten, Audit-/Logdaten, Sessions und Backups.
- [ ] Betroffene Personen (Mitglieder, Kontaktanfragende, Gäste, Kontoinhaber, Verwaltung, ggf. Dritte in Inhalten) sind benannt.
- [ ] Besondere Kategorien personenbezogener Daten (Art. 9 DSGVO) sind geprüft; falls keine beabsichtigt sind, ist dies dokumentiert und der Anbieter darf keine solchen Daten verarbeiten.
- [ ] Datenminimierung ist vereinbart: keine Verarbeitung von Standortdaten, Bankdaten, Inhalten oder Metadaten über den vereinbarten Zweck hinaus; keine Kopien außerhalb der vereinbarten Systeme.

### 2.3 Weisungen und Vertraulichkeit

- [ ] Dokumentierte Weisungen des Verantwortlichen (schriftlich/Textform, benannte Ansprechpersonen, Änderungsverfahren) sind vereinbart; der Anbieter verarbeitet nur auf Weisung, einschließlich Übermittlung in Drittländer, und informiert bei Bedenken wegen Rechtsverstoßes.
- [ ] Weisungswidrige Verarbeitung, Pflichtverletzungen und Haftung sind geregelt.
- [ ] Vertraulichkeit (Art. 28 Abs. 3 lit. b DSGVO): Mitarbeitende und Beauftragte sind schriftlich zur Vertraulichkeit verpflichtet, auch nach Ende der Tätigkeit; Need-to-know-Zugriff, Vertretungsregelung und Zugriffsentzug bei Austritt sind geregelt.
- [ ] Hintergrundprüfung/Verlässlichkeit der zugriffsberechtigten Personen und MFA/SSH-Schlüssel für administrative Zugänge sind zugesichert.

### 2.4 TOM / Art. 32 DSGVO

- [ ] **Zugriffskontrolle:** Eindeutige persönliche Konten (keine geteilten Konten), MFA/SSH-Schlüssel, Least Privilege, dokumentierte Rechtevergabe/-entziehung, Protokollierung administrativer Zugriffe, sichere Passwort-/Schlüsselablage.
- [ ] **Verschlüsselung:** Transportverschlüsselung (TLS) und Verschlüsselung at rest für DB, Medien und Backups sind spezifiziert; Schlüsselverwaltung und Rotation sind beschrieben; keine Schlüssel im Repository oder in Backups zusammen mit den Daten.
- [ ] **Offsite/Backup:** Backup-Verfahren, Frequenz, Aufbewahrung, Integritätsprüfung, Restore-Tests und getrennte Ablage sind beschrieben; Backup-Zugriff ist von Produktivzugriff getrennt; 3-2-1-Orientierung geprüft.
- [ ] **Trennung:** Mandanten-/Kunden-/Umgebungstrennung (Dev/Test/Produktion), Trennung von Produktions- und Backup-Zugängen sowie logische/physische Isolation sind beschrieben.
- [ ] **Protokollierung/Monitoring:** Zugriffs- und Fehlerprotokolle, Aufbewahrung, Schutz vor Manipulation, Auswertung und Meldung von Auffälligkeiten sind geregelt; keine übermäßige Protokollierung personenbezogener Inhalte.
- [ ] **Löschung/Vernichtung:** Sichere Löschung (inkl. Backups und Datenträger) nach Frist/Weisung, Nachweis und Umgang mit gesetzlichen Aufbewahrungspflichten sind geregelt.
- [ ] **Verfügbarkeit/Wiederherstellbarkeit:** Patch-/Update-Prozess, Ausfallschutz, RPO/RTO, Notfallplan und regelmäßige Wiederherstellungsproben sind zugesichert; RPO 24 h/RTO 4 h gelten nur als Vorschlag, nicht als Garantie.
- [ ] **Organisatorische TOM:** Zutrittskontrolle, Weitergabe-/Einsichtnahmekontrolle, Verantwortlichkeiten, Schulung und Vorfallprozess sind beschrieben.

### 2.5 Subunternehmer und Wechsel

- [ ] Subunternehmerliste (Anlage 3) mit Leistung, Standort und Verarbeitungsort ist vollständig und aktuell.
- [ ] Vorherige schriftliche Genehmigung für Subunternehmer; Mitteilung von Änderungen mit angemessener Widerspruchsmöglichkeit und Kündigungsrecht; bei Widerspruch Wechsel oder Kündigung.
- [ ] Subunternehmer werden nach Art. 28 DSGVO verpflichtet (insbesondere Weisung, Vertraulichkeit, TOM, Unterauftragsvergabe, Löschung, Audit, Haftung); der Anbieter haftet für ihre Pflichtverletzungen im gesetzlichen Umfang.
- [ ] Keine Unterauftragsvergabe an Anbieter mit ungeklärtem Drittlandtransfer oder ohne geprüfte TOM.

### 2.6 Drittland und Übermittlungen

- [ ] Verarbeitungsstandort, Support-Standorte und Zugriffe aus Drittländern sind offengelegt; Übermittlungen in Drittländer nur auf dokumentierte Weisung und mit geeigneter Grundlage (Art. 44 ff. DSGVO; z. B. Angemessenheitsbeschluss oder Standardvertragsklauseln) sowie nach Transfer-Folgenabschätzung.
- [ ] Keine Übermittlung an Behörden/Dritte ohne rechtliche Prüfung und Information des Verantwortlichen, soweit gesetzlich zulässig.
- [ ] Bei US-/Drittlandsanbietern: Zugriff durch Muttergesellschaft/Support, Cloud-/Hyperscaler-Einsatz, Regierungszugriffe und Verschlüsselungsschlüssel-Custody sind gesondert zu prüfen.

### 2.7 Unterstützung bei Betroffenenrechten

- [ ] Unterstützung bei Auskunft, Berichtigung, Löschung, Einschränkung, Datenübertragbarkeit und Widerspruch nach Art. 12–22 DSGVO; Anfragen werden unverzüglich an den Verantwortlichen weitergeleitet und nicht eigenmächtig beantwortet.
- [ ] Bereitstellung von Informationen/Exporten in strukturiertem Format und Mitwirkung bei der Identitätsfeststellung nur nach Weisung; Antwortfristen und Kostenregelung sind benannt.
- [ ] Keine Offenlegung von Daten an Betroffene/Dritte ohne Autorisierung durch den Verantwortlichen.

### 2.8 Meldepflichten bei Verletzungen des Schutzes personenbezogener Daten

- [ ] Meldung von Vorfällen/Verdachtsfällen **unverzüglich** an benannte Kontaktstelle des Verantwortlichen, mit Frist `[[z. B. 24/48/72 Stunden – festzulegen]]`; unabhängig davon Unterstützung bei der 72-Stunden-Meldung nach Art. 33 DSGVO.
- [ ] Inhalt der Meldung (Art, Zeit, Umfang, betroffene Daten/Personen, Auswirkungen, ergriffene Maßnahmen, Ansprechpartner) und Nachmeldung bei neuen Erkenntnissen sind geregelt.
- [ ] Unterstützung bei Benachrichtigung Betroffener (Art. 34), bei Behördenkommunikation und bei Beweissicherung/Logs; keine öffentliche Kommunikation ohne Abstimmung.
- [ ] Dokumentation von Vorfällen, Ursachenanalyse, Abhilfe und Nachweis.

### 2.9 Datenschutz-Folgenabschätzung (DPIA)

- [ ] Unterstützung des Verantwortlichen bei der DPIA nach Art. 35 DSGVO, insbesondere mit Informationen zu TOM, Verarbeitungszwecken, Datenarten, Empfängern, Subunternehmern und Risikobewertung.
- [ ] Mitwirkung bei der Bewertung von Risiken für Rechte/Freiheiten Betroffener und bei der Prüfung von Abhilfemaßnahmen.

### 2.10 Audit und Nachweise

- [ ] Audit-/Inspektionsrechte des Verantwortlichen (Vorlage von Zertifikaten/Berichten, schriftliche Auskunft, Remote-/Vor-Ort-Prüfung mit angemessener Ankündigung) sind vereinbart; Kostenregelung und Vertraulichkeit sind geregelt.
- [ ] Nachweise über TOM, Subunternehmer, Schulungen, Patch-/Backup-/Restore-Tests und Vorfallsbearbeitung werden auf Anforderung vorgelegt.
- [ ] Der Verantwortliche kann die Einhaltung durch eigene oder beauftragte Prüfer prüfen; keine unzulässige Beschränkung der Aufsichtsbehörden.

### 2.11 Löschung/Rückgabe nach Vertragsende

- [ ] Nach Ende der Verarbeitung: Wahlweise Löschung oder Rückgabe der Daten nach Weisung des Verantwortlichen, Löschung verbleibender Kopien und Bestätigung (Art. 28 Abs. 3 lit. g DSGVO).
- [ ] Regelung für Backups/Rotation, Aufbewahrungspflichten, gesperrte Kopien und sichere Löschung; keine Aufbewahrung über die vereinbarte Frist hinaus.
- [ ] Rückgabeformat, Zeitplan, Übergangsunterstützung und Lösch-/ Rückgabenachweis sind benannt.

### 2.12 Haftung, Weisungswidrigkeit, Form und Anlagen

- [ ] Haftung und Freistellung im gesetzlichen Umfang (insbesondere bei Weisungswidrigkeit, Pflichtverletzung, unzulässiger Unterauftragsvergabe/Drittlandübermittlung) sind geregelt; keine Haftungsbegrenzung, die zwingende Rechte Betroffener oder gesetzliche Ansprüche unzulässig einschränkt.
- [ ] Schriftliche Form/Textform (Art. 28 Abs. 9 DSGVO), Vertragssprache, anwendbares Recht und Gerichtsstand sind benannt.
- [ ] Anlagen sind vollständig: **Anlage 1** Verarbeitungsbeschreibung/Datenarten/betroffene Personen, **Anlage 2** TOM, **Anlage 3** Subunternehmerliste, ggf. **Anlage 4** Backup-/Schlüssel-Custody-Beschreibung.
- [ ] Vertragsfassung, Version, Datum, Unterzeichnende und Änderungshistorie sind dokumentiert und sicher außerhalb des Repositories abgelegt.
- [ ] Nachweis über den Abschluss und die aktuelle Fassung liegt dem Verantwortlichen vor; jährliche Überprüfung/Anpassung ist vorgesehen.

## 3. Mustervertrag zur Auftragsverarbeitung (Art. 28 DSGVO)

> **Hinweis:** Dies ist ein unverbindliches Muster mit Platzhaltern. Es enthält keine Anbieternamen und keine echten Vertragsdaten. Es ist vor Verwendung rechtlich zu prüfen, an den konkreten Dienst anzupassen und **sicher außerhalb des Repositories** zu speichern. Die Anlagen 1–3 sind Bestandteil des Vertrags.

### Präambel

Zwischen

**[[Auftraggeber]]**, [[Anschrift]], vertreten durch [[Vertretung]] (nachfolgend „Verantwortlicher“ oder „Auftraggeber“),

und

**[[Auftragnehmer]]**, [[Anschrift]], vertreten durch [[Vertretung]] (nachfolgend „Auftragsverarbeiter“ oder „Auftragnehmer“),

geschlossen am **[[Datum]]** in **[[Ort]]** zur Verarbeitung personenbezogener Daten im Rahmen des Hauptvertrags über [[Leistungsgegenstand, z. B. Hosting und/oder Backup]] (nachfolgend „Hauptvertrag“).

Der Auftragnehmer verarbeitet personenbezogene Daten im Auftrag des Auftraggebers. Der Auftraggeber ist Verantwortlicher im Sinne von Art. 4 Nr. 7 DSGVO, der Auftragnehmer Auftragsverarbeiter im Sinne von Art. 4 Nr. 8 DSGVO. Die Parteien berücksichtigen Art. 28 DSGVO sowie die einschlägigen Datenschutzvorschriften. Gegenstand und Umfang ergeben sich aus diesem Vertrag und den Anlagen, insbesondere **[[Anlage 1]]** (Verarbeitungsbeschreibung), **[[Anlage 2]]** (Technische und organisatorische Maßnahmen) und **[[Anlage 3]]** (Subunternehmerliste).

### § 1 Gegenstand der Verarbeitung

(1) Der Auftragnehmer erbringt für den Auftraggeber die im Hauptvertrag und in **[[Anlage 1]]** beschriebenen Leistungen, insbesondere [[Hosting/Betrieb der Anwendung, Datenbank und Medien; Bereitstellung von Backup-Speicher]].

(2) Der Auftragnehmer verarbeitet personenbezogene Daten ausschließlich zur Erbringung dieser Leistungen, nach dokumentierter Weisung des Auftraggebers und nur im vereinbarten Umfang. Eine Verarbeitung für eigene Zwecke, zur Produktentwicklung, für Werbung, zum Training von Modellen oder zur Weitergabe an Dritte ist untersagt, soweit nicht gesetzlich zwingend oder ausdrücklich schriftlich vereinbart.

(3) Der Auftragnehmer stellt die vertraglich geschuldeten Leistungen mit der gebotenen Sorgfalt und Fachkunde bereit und hält die vereinbarten TOM ein.

### § 2 Art und Zweck der Verarbeitung

(1) Art, Umfang, Zweck, Dauer und Datenarten der Verarbeitung sowie die betroffenen Personen ergeben sich aus **[[Anlage 1]]**; diese ist Bestandteil dieses Vertrags. Es werden keine anderen als die dort beschriebenen Daten verarbeitet.

(2) Verarbeitungshandlungen sind insbesondere [[Speichern, Bereitstellen, Sichern, Wiederherstellen, Löschen]]; die Verarbeitung erfolgt ausschließlich auf Servern/Systemen am vereinbarten Standort [[Standort/Platzhalter]] und nach Maßgabe der Anlagen.

(3) Der Auftragnehmer darf Daten nur insoweit einsehen, kopieren, übertragen oder löschen, wie dies zur Vertragserfüllung, zur Fehlerbehebung nach Weisung oder zur Erfüllung gesetzlicher Pflichten erforderlich ist. Kopien außerhalb der vereinbarten Systeme sind untersagt, soweit nicht in **[[Anlage 2]]**/ **[[Anlage 4]]** vorgesehen.

(4) Der Auftragnehmer benennt [[Ansprechpartner/Datenschutzkontakt]] als Ansprechstelle für Datenschutzfragen und Weisungen.

### § 3 Dauer der Verarbeitung

(1) Die Verarbeitung beginnt mit [[Datum/Leistungsbeginn]] und läuft für die Laufzeit des Hauptvertrags [[Laufzeit/Kündigungsregelung]].

(2) Nach Beendigung des Hauptvertrags gelten die Lösch-/Rückgaberegeln nach § 12. Bis dahin darf der Auftragnehmer Daten nur zur Vertragserfüllung, zur sicheren Beendigung oder aufgrund gesetzlicher Aufbewahrungspflichten verarbeiten; gesetzliche Aufbewahrungspflichten sind ihm vom Auftraggeber mitzuteilen und nachzuweisen.

(3) Verlängert sich der Hauptvertrag oder ändern sich Leistungsumfang/Datenarten, werden **[[Anlage 1]]** und ggf. **[[Anlage 2]]/[[Anlage 3]]** vor Wirksamkeit angepasst.

### § 4 Weisungsrecht

(1) Der Auftragnehmer verarbeitet personenbezogene Daten nur nach dokumentierten Weisungen des Auftraggebers. Weisungen können in Textform (einschließlich E-Mail an die benannte Kontaktstelle) erteilt werden; mündliche Weisungen sind unverzüglich schriftlich zu bestätigen. Der Auftraggeber benennt weisungsbefugte Personen [[Namen/Funktionen/Platzhalter]].

(2) Hält der Auftragnehmer eine Weisung für rechtswidrig oder für nicht mit diesem Vertrag/dem Datenschutzrecht vereinbar, informiert er den Auftraggeber unverzüglich und setzt die Weisung bis zur Klärung aus, soweit ihm keine unmittelbare gesetzliche Pflicht entgegensteht.

(3) Weisungen, die über den vertraglich vereinbarten Umfang hinausgehen oder Mehrkosten verursachen, sind nur nach Zustimmung des Auftraggebers auszuführen; die Parteien streben eine einvernehmliche Regelung an.

(4) Der Auftragnehmer unterstützt den Auftraggeber bei der Einhaltung der Pflichten nach Art. 28 Abs. 3 lit. f DSGVO und informiert ihn über alle Umstände, die die Einhaltung beeinträchtigen könnten.

### § 5 Vertraulichkeit

(1) Der Auftragnehmer verpflichtet alle Personen, die Zugriff auf personenbezogene Daten haben, zur Vertraulichkeit und zur Einhaltung der Datenschutz- und Sicherheitsregeln, einschließlich der Pflichten aus diesem Vertrag. Die Verpflichtung wirkt über das Ende der Tätigkeit hinaus.

(2) Zugriffe erfolgen nur nach dem Need-to-know-Prinzip; geteilte Konten sind unzulässig. Administrative Zugänge werden mit individuellem Konto, MFA/SSH-Schlüssel und sicherer Schlüsselverwaltung eingerichtet. Bei Austritt/Wechsel werden Zugriffe unverzüglich entzogen.

(3) Der Auftragnehmer hält personenbezogene Daten vertraulich und gibt sie nicht unbefugt an Dritte weiter. Gesetzlich vorgeschriebene Offenlegungen an Behörden sind – soweit zulässig – vorab dem Auftraggeber zu melden und zu dokumentieren.

### § 6 Technische und organisatorische Maßnahmen

(1) Der Auftragnehmer trifft geeignete TOM nach Art. 32 DSGVO unter Berücksichtigung des Stands der Technik, der Implementierungskosten und der Risiken für Betroffene. Die maßgeblichen TOM sind in **[[Anlage 2]]** beschrieben; sie sind Bestandteil dieses Vertrags.

(2) Die TOM umfassen mindestens: Zugriffskontrolle, Verschlüsselung bei Übertragung und Speicherung, sichere Schlüsselverwaltung und getrennte Schlüssel-Custody, Offsite-/Backup-Schutz, Trennung von Umgebungen/Kunden, Protokollierung, Löschung/Vernichtung, Verfügbarkeit, Wiederherstellbarkeit und regelmäßige Prüfung/Restore-Tests.

(3) **Backup-Verschlüsselung und Schlüssel-Custody:** Backups müssen verschlüsselt at rest gespeichert werden. Verschlüsselungs-/Recovery-Schlüssel dürfen **nicht auf demselben Server** wie die Backups oder Produktivdaten liegen. Zugangsdaten zum Backup-Ziel sind von Server-/Produktivzugängen zu trennen; die Schlüsselverwahrung (Custody), Zugriffsbeschränkung, Rotation, Wiederherstellung und Löschung sind in **[[Anlage 4]]** bzw. **[[Anlage 2]]** zu dokumentieren. Keine Schlüssel im Repository oder in Backups.

(4) Der Auftragnehmer darf die TOM nicht unter das vereinbarte Schutzniveau absenken. Änderungen, die das Schutzniveau nicht verschlechtern, sind zulässig; über wesentliche Änderungen informiert er den Auftraggeber rechtzeitig. Der Auftraggeber kann angemessene Anpassungen verlangen, wenn sich Risiken oder Rechtslage ändern.

(5) Der Auftragnehmer unterstützt bei der Gewährleistung der Vertraulichkeit, Integrität, Verfügbarkeit und Belastbarkeit der Systeme sowie bei der schnellen Wiederherstellung nach Zwischenfällen (Art. 32 Abs. 1 lit. b/c DSGVO).

### § 7 Subunternehmer

(1) Der Auftragnehmer bedarf zur Weitergabe von Daten an Subunternehmer der vorherigen schriftlichen Genehmigung des Auftraggebers. Die aktuell genehmigten Subunternehmer mit Leistung, Standort und Verarbeitungsort sind in **[[Anlage 3]]** aufgeführt.

(2) Beabsichtigt der Auftragnehmer, einen Subunternehmer zu wechseln oder einen neuen hinzuzunehmen, teilt er dies dem Auftraggeber rechtzeitig (mindestens [[Frist/Platzhalter]]) mit. Der Auftraggeber kann aus sachlich gerechtfertigtem Grund, insbesondere aus Datenschutz- oder Sicherheitsgründen, widersprechen; bei Widerspruch kann der Auftragnehmer die Leistung mit einem anderen Subunternehmer erbringen oder der Auftraggeber den Vertrag mit angemessener Frist kündigen.

(3) Der Auftragnehmer verpflichtet Subunternehmer vertraglich auf die wesentlichen Pflichten dieses Vertrags (insbesondere Weisung, Vertraulichkeit, TOM, Unterauftragsvergabe, Drittland, Betroffenenrechte, Vorfallmeldung, Audit, Löschung, Haftung). Er haftet für ihre Pflichtverletzungen im gesetzlichen Umfang.

(4) Keine Unterauftragsvergabe zur Umgehung von TOM, Drittlandregeln oder Haftung; die Liste nach **[[Anlage 3]]** ist aktuell zu halten.

### § 8 Drittland und Übermittlungen

(1) Verarbeitungsort und Support-Standorte sind in **[[Anlage 1]]/[[Anlage 3]]** anzugeben. Eine Übermittlung in ein Drittland oder an eine internationale Organisation erfolgt nur auf dokumentierte Weisung des Auftraggebers und nur, wenn die Voraussetzungen der Art. 44 ff. DSGVO erfüllt sind (z. B. Angemessenheitsbeschluss oder Standardvertragsklauseln einschließlich ergänzender Maßnahmen).

(2) Der Auftragnehmer informiert den Auftraggeber vorab über geplante Drittlandübermittlungen, Zugriffe aus Drittländern (auch durch Konzern-/Supportgesellschaften) und Änderungen; ohne rechtskonforme Grundlage und Weisung ist eine Übermittlung untersagt.

(3) Der Auftragnehmer unterstützt den Auftraggeber bei einer Transfer-Folgenabschätzung und stellt die erforderlichen Informationen bereit. Bei Wegfall der Rechtsgrundlage informiert er den Auftraggeber unverzüglich und setzt die Übermittlung aus.

### § 9 Betroffenenrechte

(1) Der Auftragnehmer unterstützt den Auftraggeber bei der Beantwortung von Anfragen Betroffener nach Art. 12–22 DSGVO, insbesondere Auskunft, Berichtigung, Löschung, Einschränkung, Datenübertragbarkeit und Widerspruch.

(2) Anfragen Betroffener, die direkt an den Auftragnehmer gerichtet werden, leitet er unverzüglich an den Auftraggeber weiter und beantwortet sie nicht eigenmächtig. Er stellt die für die Bearbeitung erforderlichen Informationen und Daten in angemessenem Format bereit.

(3) Der Auftragnehmer öffnet Daten oder erteilt Auskünfte an Dritte nur auf dokumentierte Weisung des Auftraggebers oder gesetzliche Verpflichtung.

### § 10 Vorfallmeldung

(1) Der Auftragnehmer meldet dem Auftraggeber unverzüglich, spätestens innerhalb von **[[Frist, z. B. 24/48/72 Stunden – festzulegen]]** nach Kenntnis, jede Verletzung des Schutzes personenbezogener Daten (Art. 4 Nr. 12 DSGVO), jeden Verdacht und jede Störung mit möglicher Auswirkung auf die Daten. Die Meldung erfolgt an **[[Kontaktstelle des Auftraggebers]]**.

(2) Die Meldung enthält mindestens: Art des Vorfalls, Zeitpunkt/Entdeckung, betroffene Datenarten/Personen, mutmaßliche Ursache, Auswirkungen, bereits ergriffene und geplante Maßnahmen sowie Ansprechpartner. Bei unvollständigen Angaben sind Nachmeldungen unverzüglich nachzureichen.

(3) Der Auftragnehmer unterstützt den Auftraggeber bei der Meldung nach Art. 33/34 DSGVO und bei der Benachrichtigung Betroffener, bei der Beweissicherung und bei der Ursachenanalyse, soweit erforderlich; er trifft Maßnahmen zur Begrenzung und Wiederherstellung und dokumentiert den Vorfall einschließlich Abhilfe.

(4) Öffentliche Erklärungen oder Kommunikation mit Betroffenen/Behörden erfolgen nur in Abstimmung mit dem Auftraggeber, soweit keine gesetzliche Pflicht entgegensteht.

### § 11 Audit und Nachweise

(1) Der Auftraggeber hat das Recht, die Einhaltung dieses Vertrags und der datenschutzrechtlichen Pflichten durch eigene Mitarbeitende oder beauftragte Prüfer zu kontrollieren; Gegenstand sind insbesondere TOM, Subunternehmer, Drittland, Löschung, Backup und Vorfallbearbeitung.

(2) Der Auftragnehmer stellt auf Anforderung geeignete Nachweise bereit (z. B. Zertifikate, Prüfberichte, TOM-Dokumentation, Schulungsnachweise, Backup-/Restore-Testergebnisse, Subunternehmerliste). Prüfungen vor Ort/Remote erfolgen mit angemessener Ankündigung [[Ankündigungsfrist]] und in den üblichen Geschäftszeiten; Kosten und Vertraulichkeit werden angemessen berücksichtigt. Das Auditrecht der Aufsichtsbehörden bleibt unberührt.

(3) Der Auftragnehmer informiert den Auftraggeber unverzüglich über wesentliche Änderungen seiner TOM, Zertifizierungen, Subunternehmer oder Risikolage, soweit sie diesen Vertrag betreffen.

### § 12 Löschung und Rückgabe nach Vertragsende

(1) Nach Beendigung des Hauptvertrags oder auf Weisung des Auftraggebers übergibt der Auftragnehmer die personenbezogenen Daten in einem vereinbarten Format zurück oder löscht sie – nach Wahl des Auftraggebers –, soweit keine gesetzliche Aufbewahrungspflicht entgegensteht. Die Wahl des Auftraggebers ist zu dokumentieren.

(2) Der Auftragnehmer löscht auch verbleibende Kopien, Sicherungen und Backups nach Maßgabe der vereinbarten Fristen/Rotation [[Frist/Platzhalter]] und bestätigt die Löschung schriftlich. Kann er wegen gesetzlicher Aufbewahrungspflichten nicht löschen, informiert er den Auftraggeber und verarbeitet die betroffenen Daten bis zum Ablauf der Pflicht nur zu diesem Zweck, weiterhin vertraulich und geschützt.

(3) Die Pflichten zur Vertraulichkeit, Sicherheit und Löschung bestehen nach Vertragsende fort, solange Daten noch aufbewahrt werden. Der Auftragnehmer gewährleistet keine Aufbewahrung über die vereinbarte Frist hinaus.

(4) Rückgabe und Löschung sind nachweislich zu dokumentieren; **[[Anlage 4]]**/Betriebsdokumentation regelt Backup-Rotation und Restore-Reconciliation (zwischenzeitliche Löschungen/Widerrufe müssen nach einem Restore erneut angewandt werden).

### § 13 Haftung und Weisungswidrigkeit

(1) Die Parteien haften nach den gesetzlichen Bestimmungen und dem Hauptvertrag, soweit dieser dem nicht zwingend entgegensteht. Der Auftragnehmer haftet insbesondere für Schäden, die auf einer Weisungswidrigkeit, einer Pflichtverletzung nach diesem Vertrag, einer unzulässigen Unterauftragsvergabe oder einer unzulässigen Drittlandübermittlung beruhen, im gesetzlichen Umfang.

(2) Der Auftragnehmer stellt den Auftraggeber im gesetzlichen Umfang von Ansprüchen Dritter/Betroffener frei, die auf einer Weisungswidrigkeit oder schuldhaften Pflichtverletzung des Auftragnehmers oder seiner Subunternehmer beruhen. Eine Haftungsbegrenzung darf zwingende Rechte Betroffener und gesetzliche Ansprüche nicht einschränken.

(3) Der Auftragnehmer informiert den Auftraggeber unverzüglich über drohende oder geltend gemachte Ansprüche im Zusammenhang mit der Verarbeitung und unterstützt bei der Verteidigung.

### § 14 Schlussbestimmungen und Anlagen

(1) Änderungen und Ergänzungen dieses Vertrags bedürfen der schriftlichen Form/Textform; dies gilt auch für die Aufhebung dieser Klausel. Dokumentierte Weisungen können in Textform erfolgen, soweit sich aus den Anlagen nichts anderes ergibt.

(2) Sollte eine Bestimmung unwirksam sein, bleiben die übrigen Bestimmungen wirksam; die Parteien ersetzen die unwirksame Bestimmung durch eine zulässige Regelung, die dem Zweck am nächsten kommt.

(3) Es gilt das Recht von **[[anwendbares Recht, z. B. Bundesrepublik Deutschland]]**. Gerichtsstand ist **[[Ort/Gerichtsstand]]**, soweit zulässig. Die Parteien arbeiten vertrauensvoll zusammen, um Streitigkeiten zunächst einvernehmlich zu klären.

(4) Bestandteile dieses Vertrags sind: **[[Anlage 1]]** Verarbeitungsbeschreibung (Gegenstand, Zweck, Datenarten, betroffene Personen, Verarbeitungsort, Dauer), **[[Anlage 2]]** Technische und organisatorische Maßnahmen (Art. 32 DSGVO), **[[Anlage 3]]** Subunternehmerliste, **[[Anlage 4]]** Backup-/Schlüssel-Custody-Beschreibung (soweit einschlägig). Bei Widersprüchen zwischen diesem Vertrag und Anlagen gehen die spezifischen Datenschutzregelungen dieses Vertrags und der Anlagen dem Hauptvertrag vor.

(5) Vertragsfassung/Version: **[[Version, Datum]]**; diese Fassung ist mit den Anlagen sicher außerhalb des Repositories zu archivieren. Die Unterschriften der Parteien sind hier einzusetzen.

**Für den Auftraggeber:** [[Name/Funktion, Ort, Datum, Unterschrift]]

**Für den Auftragnehmer:** [[Name/Funktion, Ort, Datum, Unterschrift]]

## 4. Besondere Hinweise für Hosting, Backup und Schlüssel-Custody

- **Backup-Verschlüsselung:** Produktiv- und Backup-Daten müssen verschlüsselt gespeichert und übertragen werden. Der Backup-Schlüssel darf **nicht auf demselben Server** wie das Backup oder die Produktivdaten liegen; die Schlüsselverwahrung (Custody) muss getrennt, zugriffsbeschränkt und dokumentiert sein. Ein Schlüsselverlust darf die Wiederherstellung nicht unmöglich machen; ein Schlüsselabfluss darf nicht die Daten offenlegen. Keine Schlüssel in Repository, Tickets, Agents oder Backups.
- **Getrennte Zugangsdaten:** Backup-Ziel, Hosting, SSH, Datenbank und Anwendungs-Secrets benötigen getrennte Zugangsdaten und minimal erforderliche Rechte. Backups sind nicht im selben Volume/System wie DB/Medien zu halten; Offsite-Kopien außerhalb des Servers sind vorzusehen. Lokale Backups sind nur für synthetische Daten bestimmt; Pilotbackups können echte Daten enthalten und sind gesondert zu schützen.
- **Restore und Reconciliation:** Wiederherstellungen sind vor Produktivbetrieb und regelmäßig auf isolierter Umgebung zu testen (Zielvorgabe RPO 24 h/RTO 4 h als Vorschlag, nicht als Garantie). Nach einem Restore müssen zwischenzeitliche Löschungen, Berichtigungen und Widerrufe erneut angewandt werden (Reconciliation); ein automatisches Wiedereinspielen alter Daten ohne Prüfung ist unzulässig. Nach lokalem Restore ist die Mail-Sperre zu beachten; produktiv ist die externe Reconciliation nach #73 erforderlich.
- **Aufbewahrung/Löschung:** Retention, Rotation und Löschung inklusive Backups sind vor Vertragsschluss festzulegen (siehe [`LOESCHMATRIX.md`](LOESCHMATRIX.md)); gelöschte Daten können bis zum Ablauf der Backup-Rotation fortbestehen. Ein Löschkonzept muss Dateien, Datenbank und Backups abdecken und den Nachweis erbringen; gesetzliche Aufbewahrungspflichten sind zu berücksichtigen.
- **Keine produktiven Daten in Entwürfen:** Dieses Muster enthält keine echten Anbieter-, Vertrags- oder Personendaten. Die ausgefüllte Vertragsfassung ist außerhalb des öffentlichen Repositories zu speichern; im Repository bleiben nur Platzhalter.
- **Spätere Dienste:** Für spätere SMTP-/Zahlungsdienste sind separate AVV und Prüfungen erforderlich; sie sind nicht durch dieses Muster abgedeckt. Derzeit ist kein Live-SMTP und keine Live-Zahlungsanbindung freigegeben; Zahlungen erfolgen nur manuell nach den bestehenden Freigaben.

## 5. Offene Punkte vor Vertragsabschluss und Produktivbetrieb

1. Anbieter, Anschrift, Vertretung, Rolle (Verantwortlicher/Auftragsverarbeiter), Leistungsgegenstand, Laufzeit und Kosten klären; keine Bestellung vor G5a.
2. Verarbeitungsort, Support-Standorte, Subunternehmer und Drittlandtransfers vollständig erheben und bewerten; Transfergrundlage und ggf. Risikobewertung dokumentieren.
3. TOM prüfen und als Anlage 2 beifügen, insbesondere Zugriff/MFA, Verschlüsselung, Trennung, Protokollierung, Offsite-Backup, Restore-Tests und Löschung.
4. Backup-Verschlüsselung und getrennte Schlüssel-Custody konkret vereinbaren; keine Schlüssel auf demselben Server; Wiederherstellungs- und Löschprozess inklusive Rotation und Reconciliation festlegen.
5. Lösch-/Rückgabefristen und Nachweise nach Vertragsende regeln; gesetzliche Aufbewahrungspflichten benennen.
6. Vorfallmeldefrist, Kontaktstelle, Berichtsinhalt und Unterstützung bei Art. 33/34 sowie DPIA-Unterstützung festlegen.
7. Auditrechte, Nachweise und Kostenregelung vereinbaren; Vertragsfassung/Version und Anlagen sicher außerhalb des Repositories ablegen.
8. Rechtliche Prüfung, G1/G2 sowie G5a-Freigabe durch den Owner einholen; B08 ist fachlich geklärt (Auftraggeberfestlegung 26.12.2026), die konkreten Anbieter- und Vertragsdaten bleiben Platzhalter und sind außerhalb des Repositories zu ergänzen; keine pauschale DSGVO-Konformität behaupten.

**Quellen:** [`OPERATIONS.md`](../OPERATIONS.md) (Hosting-Basis, Backup and maintenance, Persistent volumes), [`BACKUP_RESTORE.md`](../BACKUP_RESTORE.md) (Abschnitte 1–6), [`SECURITY_OPERATIONS.md`](../SECURITY_OPERATIONS.md) (Abschnitte 2, 3, 7, 12), [`PRIVACY_CONCEPT.md`](../PRIVACY_CONCEPT.md), [`DATA_MODEL.md`](../DATA_MODEL.md), [`VERARBEITUNGSVERZEICHNIS.md`](VERARBEITUNGSVERZEICHNIS.md), [`LOESCHMATRIX.md`](LOESCHMATRIX.md), [`vorstand.tex`](../anleitung/entscheidungen/vorstand.tex). Dies ist ein ungeprüfter Entwurf und ersetzt keine Rechtsberatung.
