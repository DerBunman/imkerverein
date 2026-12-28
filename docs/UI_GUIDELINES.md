# UI-Vertrag (#166)

**Gültigkeit und Pflege:** Verbindlicher UI-Vertrag für alle neuen oder wesentlich geänderten Oberflächen im Portal und auf der öffentlichen Website. Datierte
Status- und Review-Abschnitte (z. B. 26.12.2026) sind aktuelle Präzisierungen, keine historischen Nachweise; historische Nachweise und Messblöcke stehen im
[Historienanhang](../CHANGELOG.md#historische-nachweise). Pflege: UI-/Produktverantwortung gemeinsam mit den Modulverantwortlichen; Abweichungen nur mit
dokumentierter Owner-Entscheidung.

**Statusnotiz 26.12.2026 (Auftraggeberfestlegungen B01–B09):** **Umsetzungsstand 26.12.2026:** Die Zielregeln B03, B04, B05, B06, B07 und die B08-Portal-Mitgliederübersicht sind im Code umgesetzt.

Im Mitgliederbereich sind dies insbesondere: die Karte „Mitgliedsrechte“ im Mitgliedsdetail mit Status und aufklappbarem Formular zum Setzen/Aufheben des
Ruhen-Flags (Grund, Bestätigung, Audit); der 30.09.-Hinweis samt Ausnahmebestätigung und Pflicht-Begründung (`late_entry_reason`) bei
Aufnahme/Antragsentscheidung/Wiedereintritt, fallbezogene Warnung bei später Völkermeldung/Nachmeldung, unverbindlicher Warnhinweis bei späterer Meldefrist und
die 30.09.-Ausnahme für Neuaufnahme/Erhöhung ausschließlich im Verwaltungsformular (Mitglieder sehen kein Ausnahme-Häkchen; eigene späte Erhöhung fail-closed,
Änderungsantrag/Verwaltung); verbindliche variable Bestellungen mit Preisspanne „von–bis“, serverseitigem Vorschau-Token (Zweischritt „Vorschau berechnen“ →
„Bestellung verbindlich abschließen“ auch ohne JavaScript), automatischer Preisfeststellung/Forderung nur neuer verbindlicher Bestellungen, Altreservierungen
mit ausdrücklicher Altbestätigung, Verwaltungskorrektur nach Preisfeststellung und Fehlmengen-Gutschrift; sichtbare bestätigte aktuelle/zukünftige
Reservierungen sowie aktueller/letzter Ausleiher mit Kontaktdaten im freigegebenen Rahmen und optionalem „Öffentlichem Standort“ (`public_location`) in
Gerätekatalog und -detail, die Mitgliederseite „Weiterverleihungen“ (`/konto/geraete/weiterverleihungen/`) mit Offline-Übernahme-/Entlastungsweg und redigierten
Historien sowie die Verwaltungsfilter/-entscheidungen im Ausleihdetail; die Anzeige früherer Mitgliedschaftszeiträume nach Wiedereintritt mit
10-Jahres-Ausblendung je folgendem Wiedereintritt, geschützter Archivroute und zusammengefassten Typwechseln; die neue Mitgliederübersicht `/konto/mitglieder/`
mit Name/Organisation, Anschrift, Telefon/Mobil und E-Mail aktiver, nicht archivierter Mitglieder ohne Geburtsdaten, Bankdaten, Mitgliedsnummer oder
Loginmetadaten.

Fehlmengen werden über die dokumentierte Fehlmengen-Gutschrift im Verwaltungs-Bestelldetail behandelt, Nichtabholung bleibt ohne Automatik; technische
10-Jahres-Löschung (#71), formale Gates G1/G2 und lokale Browserabnahme (Desktop/360px/Tastatur/Zoom) bleiben offen.

Die nachfolgenden historischen UI-Beschreibungen (z. B. unverbindliche variable Reservierung oder anonyme Ausleiheransicht) sind insoweit nicht als aktuelle Zielregel zu lesen.

### Review-Fixes 26.12.2026 (B04/B05/B06/B07 – UI)

- **Bestellungen Mitglied:** Kampagnendetail zeigt im Warenkorb den Hinweis auf serverseitige Prüfung, die Vorschau und die Buttons „Vorschau
  berechnen“/„Bestellung verbindlich abschließen“; variable Bestellungen zeigen die Preisspanne „von–bis“ und verlangen bei geänderten/fehlenden/abgelaufenen
  Vorschauen eine neue Berechnung; auch Änderungen an bestehenden Bestellungen nutzen den Zweischritt „Vorschau berechnen“ → speichern.
  - Bestelldetail: Altreservierungen sind als „Unverbindlicher Altbestand (Preis ausstehend)“ gekennzeichnet und zeigen den Bereich „Altbestellung verbindlich
    bestätigen“ (Checkbox „Verbindlichen Endpreis und Mengen ausdrücklich bestätigen“, Button „Bestellung verbindlich bestätigen“); neue verbindliche
    Bestellungen werden automatisch bestätigt.
  - Erfasste Gutschriften erscheinen separat unter „Fehlmengen-Gutschriften“ (Datum/Grund, ggf. Nachweis, Position, Fehlmenge, Einzelpreis, Betrag, „Gutschrift gesamt“).
  - Nach Preisfeststellung erscheint der Link „Rechnung“ zur druckbaren HTML-Rechnung; bei Altreservierungen ohne Festpreis nicht.
  - Die Rechnung weist den unveränderlichen Ursprungsbeleg sowie getrennt Korrekturen/Nachtrag, Gutschriften/Fehlmengen, weitere Forderungsanpassungen (z. B.
    Storno) und den aktuellen Forderungs-/Zahlungsstand (Ledger) aus; Statuslabels „Offen / unbezahlt“, „Teilweise bezahlt“, „Bezahlt“, „Teilweise
    gutgeschrieben · …“, „Durch Gutschrift ausgeglichen“ oder „Storniert“.
  - Nach Storno bzw. vollständiger Gutschrift zeigt die aktuelle Zahlungsfälligkeit „Keine Zahlungsfälligkeit (storniert)“ bzw. „Keine Zahlungsfälligkeit (durch
    Gutschrift ausgeglichen)“ (keine fälschliche Fälligkeit).
  - Nicht sichtbare Kampagnentitel (Board-Kampagne oder entfallene Teilnahmeberechtigung) erscheinen als „Geschützte Kampagne“.
  - Altgutschriften ohne historischen Nachweis werden in Detail und Rechnung als „Bestand ohne historischen Nachweis“ gekennzeichnet.
  - Bei ruhenden Rechten fehlen Änderungs-/Stornoaktionen (Hinweis „Mitgliedsrechte ruhen derzeit“), Portalansicht bleibt.
- **Bestellungen Verwaltung:** Bestelldetail enthält „Fehlmenge gutschreiben“ nur in der Abwicklung mit offenen fehlenden Mengen: Felder „Fehlmenge …
  (Einheit)“, „Nachweisreferenz der endgültigen Minderlieferung“ (Hilfe z. B. Lieferschein-, Wareneingangs- oder Übergabereferenz), Checkboxen „Endgültige
  Minderlieferung ausdrücklich bestätigt“ und „Fehlmengen-Gutschrift ausdrücklich bestätigen“, Button „Vorschau und Freigabeplan berechnen“ und anschließend
  „Fehlmengen-Gutschrift speichern“; Hinweis auf zusätzlich benötigte globale Finanzberechtigung „Zahlungen verwalten“ bei vorhandenen Zahlungszuordnungen.
  - Die „Gutschriftvorschau“ zeigt Positionen, Summe, bisherige/neue Forderung, zugeordneten Betrag, ggf. „Freizugebende Zuordnungen“/„Freigabeplan“; ohne Vorschau-Token keine Buchung.
  - Sind alle offenen Mengen gutgeschrieben, erscheint statt „Gesamte offene Menge abholen“ der Button „Fehlmenge ausgleichen“ (Status „Fehlmenge ausgeglichen“, kein Abholbeleg).
  - Korrekturseite bestätigter Bestellungen zeigt Vorschau, Pflichtfeld „Grund der Korrektur“ und Buttons „Vorschau berechnen“/„Korrektur speichern“; bei
    bestätigten Fixpreis-Bestellungen sind auch neue Positionen und Menge 0 (Entfernen) möglich, Original-Snapshots bleiben sichtbar.
  - Kampagnendetail zeigt vor „Endpreise feststellen“ die „Vorschau Endpreise und Forderungen“ (Produkte, zuzuordnende Bestellungen mit Forderung/Fälligkeit,
    Summe) und blockiert gemischte Alt-/Neu-Kampagnen mit klarer Meldung; Altbestand ist in Detail/Export als „Unverbindlicher Altbestand (Preis ausstehend)“
    getrennt.
  - Storno blockiert bei verbindlichen Bestellungen; Altreservierungen benötigen vor dem Kampagnenstorno den Mitglieds-Scope jedes Altmitglieds.
  - Rechnung und Bestelldetail kennzeichnen Altgutschriften ohne historischen Nachweis als „Bestand ohne historischen Nachweis“; Rechnungsstatus,
    Fälligkeitsausschluss nach Storno/Gutschrift und „Geschützte Kampagne“ wie im Mitgliedsbereich.
- **Geräte Mitglied/Verwaltung:** Gerätekatalog/-detail zeigen „Aktuell ausgeliehen an“/„Letzter Ausleiher“ mit Kontaktdaten nur für aktive Mitglieder, sonst
  „Kontaktdaten nicht freigegeben“; bestätigte Reservierungen mit „Kontaktdaten“-Aufklapper; „Öffentlicher Standort“ nur aus dem Inventarfeld „Öffentlicher
  Standort (Mitgliederansicht, optional)“ (`public_location`), niemals private Standort-/Verbleibs- oder Ausgabefreitexte.
  - Mitglieds-Ausleihdetail zeigt für Altausleiher nach bestätigter Weiterverleihung den „Entlastungsnachweis“ ohne spätere Ereignisse des neuen Ausleihers;
    neue Ausleiher sehen keine fremden früheren Transferversuche/Notizen.
  - Ausgabedetails/Zustand/Zubehör/Notiz sind nur für den damaligen Ausleiher sichtbar, sonst Hinweis „Historische Freitexte nur für den damaligen Ausleiher
    sichtbar.“; in der Verwaltung nur mit Mitglieds-Scope des damaligen Ausleihers, sonst „Historische Freitexte nur im Mitglieds-Scope des damaligen Ausleihers
    sichtbar.“; das Rückgabeformular ist ohne diesen Scope nicht mit Fremdtexten vorbelegt.
  - Verknüpfte Reservierung nur mit Reservierungs-Scope und Mitglieds-Scope des Reservierungsmitglieds sichtbar.
  - Verwaltungs-Ausleihdetail: „Offline-Übernahme durch Gerätewart dokumentieren“ (Pflichtfeld „Nachweis der Übernahme (z. B. Telefonat, Rückruf, Zustimmung)“,
    Checkbox „Offline-Übernahme ausdrücklich dokumentieren“, Button „Offline-Übernahme dokumentieren“) getrennt von der weiterhin nötigen „Entscheidung“
    („Entscheidung speichern“); Bestätigung/Entscheidung binden Leih-ID, aktuelle Rückgabefrist und Revision, Friständerungen setzen offene Bestätigungen
    zurück.
  - Offene Weiterverleihungen außerhalb beider Mitglieds-Scopes werden als nicht anzeigbar/entscheidbar behandelt; Historie/Audit redigieren fremde
    Namen/Notizen/Entscheidungsgründe außerhalb des Scopes.
  - Erinnerungen richten sich an den aktuellen Ausleiher.
  - Portal-Aufgaben: „Offene Geräteübernahmen“ (Zielmitglied, Link `/konto/geraete/weiterverleihungen/`) und „Offene Weiterverleihungs-Entlastungen“
    (Gerätewart, gescoped, Link `/verwaltung/geraete/ausleihen/?weiterverleihungen=1`); ohne vollständige Mitglieds-Scopes beider Beteiligter (globaler Scope
    genügt) keine Zählung.
  - Der Filter „Nur entscheidbare Weiterverleihungen“ (`?weiterverleihungen=1`) zeigt nur aktive Ausleihen mit entscheidbarer angenommener Übernahme und beiden
    Mitglieds-Scopes (identisch zur Zählerlogik); wartende Übernahmen erscheinen beim Zielmitglied, im Ausleihdetail und in der Telefonerfassung.
  - Migrationsbedingte Rücksetzungen erscheinen im Änderungsprotokoll als „Automatische Migration“ (nicht als Handlung des früheren Meldekontos).
- **Mitglieder/Jahresmeldungen:** Formulare zeigen Pflichtfelder „Begründung der Ausnahme“ (max. 300 Zeichen), Checkbox „Eintritt nach dem 30.09. als Ausnahme
  bestätigen“ bzw. „Wiedereintritt nach dem 30.09. als Ausnahme bestätigen“.
  - Bei Völkermeldungen ist die 30.09.-Ausnahme für Neuaufnahme/Erhöhung ausschließlich Verwaltungsentscheidung: Das Verwaltungsformular zeigt die Checkbox
    „Späte Neuaufnahme/Erhöhung nach dem 30.09. als Ausnahme bestätigen“ samt Pflicht-Begründung; Mitgliederformulare zeigen kein Ausnahme-Häkchen, und eigene
    Neuaufnahmen/Erhöhungen nach dem 30.09. werden auch innerhalb einer späteren konfigurierten Frist fail-closed abgelehnt (Verweis auf Mitgliederverwaltung
    bzw. im integrierten Abrechnungsflow auf den Änderungsantrag, den die Verwaltung mit Begründung entscheidet).
  - Vor dem 30.09. bleibt die normale eigene Erhöhung möglich; Senkungen, unveränderte Zahlen und reine Versicherungs-/Tarifänderungen benötigen keine
    30.09.-Ausnahme, Feld „Grund / Nachweis“ bleibt für Korrekturen/Verwaltung Pflicht.
  - Nach Ablauf der Meldefrist erscheinen die Hinweise „Meldefrist abgelaufen – eigene Bearbeitung gesperrt“ bzw. mit Abrechnung „Meldefrist abgelaufen –
    Änderungsantrag statt direkter Melderevision möglich“; das Mitglied nutzt „Nachmeldung / Korrektur beantragen“/„Änderungsantrag einreichen“ und die
    Verwaltung entscheidet mit Begründung/Nachweis.
  - Mitgliedsdetail/Profil blenden frühere Zeiträume jeweils bis zehn Jahre nach dem unmittelbar folgenden Wiedereintritt aus (spätere Wiedereintritte
    reaktivieren ältere Zeiträume nicht) und zeigen „Ausgeblendet (10 Jahre nach Wiedereintritt abgelaufen)“; Typwechsel erscheinen als ein Zeitraum mit
    Typfolge, echte Austritte/Wiedereintritte getrennt.
  - Das reguläre Mitgliedsdetail enthält kein eingebettetes Archiv, sondern nur den Link „Vollständige Historie (Archiv)“ auf die geschützte Archivroute (nur `members.manage`).

## Verbindliche visuelle Qualitätsstandards (Auftraggeber 16.12.2026)

Diese Standards gelten dauerhaft für alle Entwickler und Agenten sowie alle neuen oder wesentlich geänderten Oberflächen im Portal und auf der öffentlichen
Website. Das Ziel ist eine professionell gestaltete, aufgeräumte, kompakte und unmittelbar verständliche Vereinsanwendung. Technische Funktionsfähigkeit allein
ist kein Abnahmekriterium. Vor Implementierung vergleichbare gute Ansichten im tatsächlichen Repository und die gemeinsamen Komponenten prüfen; bewährte
Beitragsvorschau, Mitgliederdetail, Dashboard, Filter- und Statusdarstellung sind Referenzen, sofern auf dem Arbeitsbranch vorhanden. Den bestehenden jeweiligen
Designrahmen beibehalten; öffentliche Themes und Portal nicht vermischen.

| ID | Verbindliche Anforderung |
|---|---|
| UI-Q01 | **Informationshierarchie:** Klarer Seitenkopf mit Titel, kurzer Orientierung bei Bedarf und unmittelbar erreichbarer Hauptaktion. Wichtigste echte Kennzahlen, Zustände und anstehende Aufgaben zuerst; technische Referenzen und Nebeninformationen nachrangig, aber vollständig zugänglich. |
| UI-Q02 | **Piktogramme und Farben:** Gemeinsame lokale SVG-Piktogramme gezielt bei Überschriften, Informationsgruppen, Kennzahlen, Aktionen, Status und Leerzuständen einsetzen. Einheitliche Größe, Ausrichtung, Vereinsfarben/Theme-Tokens und semantische Farben für Erfolg, Warnung, Fehler und Handlungsbedarf. Aussagekräftiger Text bleibt erforderlich; keine rein farbliche oder symbolische Bedeutung, keine dekorative Überfrachtung. |
| UI-Q03 | **Platz und Raster:** Verfügbare Breite sinnvoll nutzen. Zusammengehörige Angaben in responsiven, ausgerichteten Informationsgruppen; kompakte Abstände, konsistente Innenränder und gut lesbare Typografie. Keine riesigen, überwiegend leeren Karten mit schmaler linksbündiger Rohdatenliste, unformatierten dl/dt/dd-Blöcken oder rohen Formularausgaben. Zweckmäßig schmale Eingabeformulare bleiben zulässig. Keine Kachelpflicht. |
| UI-Q04 | **Kennzahlen und Geld:** Wichtige Beträge/Zähler mit klarer Bezeichnung und prominenter Zahl, einheitlichem deutschem Format, tabellarischen Ziffern und sinnvoller Ausrichtung. Ursprüngliche, wirksame, offene, bezahlte und korrigierte Beträge fachlich unterscheiden; fehlende Werte nicht als Null ausgeben. Summen und Teilbeträge müssen nachvollziehbar sein, ohne neue Berechnungslogik im Template. |
| UI-Q05 | **Listen und Filter:** Gemeinsame Tabellen, kompakte möglichst einzeilige Filterleiste auf breiten Geräten, passende Icons, visuell erkennbare aktive Filter, Trefferzahl darunter, Zurücksetzen, sinnvolle Sortierung und Pagination. Ungefiltert den fachlich relevanten Bestand zeigen, sofern eine leere Startansicht nicht sachlich erforderlich ist. Namen und wichtige Angaben priorisieren; lange IDs/E-Mails/Begründungen kontrolliert umbrechen oder kürzen, vollständigen Wert zugänglich halten. Keine unbeabsichtigten Seitenüberläufe. |
| UI-Q06 | **Detail- und Historienansichten:** Daten nach Bedeutung gruppieren (z. B. Saldo, Stammdaten, Nachweis, Historie). Verwandte Details bevorzugt direkt unter der betreffenden Tabellenzeile bzw. im Abschnitt aufklappen, wenn dies die Prüfung vereinfacht; eigene Seiten für eigenständige oder umfangreiche Abläufe. Geschützte personenbezogene Details bedarfsweise und begrenzt laden, aktuelle serverseitige Berechtigungen prüfen; zugängliche Zustandsanzeige, Tastaturbedienung und geeigneter No-JS-Fallback. |
| UI-Q07 | **Prüfen und Bestätigen:** Verbindliche Aktionen mit klarer, vollständig prüfbarer Vorschau: betroffene Objekte, tatsächliche Positionen, Mengen/Einzelpreise, Pflicht- und Zusatzbestandteile, Einzel-/Zwischensummen, Gesamtsumme und Folgen. Eindeutige Bestätigungs-/Abbruchaktionen. Keine bloßen Namens-/Summen-Bulletlisten bei komplexen Abrechnungen. Bestehende fachliche Freigaben, Idempotenz und Sicherheitsprüfungen bleiben unverändert. |
| UI-Q08 | **Alle Zustände gestalten:** Aussagekräftige Leerzustände mit passendem Piktogramm und sinnvoller nächster Aktion, soweit vorhanden und erlaubt; konsistente Lade-, Fehler-, Erfolgs-, gesperrte und nicht verfügbare Zustände. Keine erfundenen Daten, keine stummen Leerräume, keine irreführenden Aktionen. |
| UI-Q09 | **Responsive und zugänglich:** Desktop, Tablet, 360px Mobilbreite und Zoom berücksichtigen. Keine abgeschnittenen Inhalte oder überlappenden Bedienelemente; breite Datentabellen dürfen in ihrem vorgesehenen Container horizontal scrollen. Tastatur/Fokus, deutsche zugängliche Namen, ausreichender Kontrast und bestehendes WCAG-2.2-AA-Ziel beachten. |
| UI-Q10 | **Wiederverwendung und Grenzen:** Gemeinsame Styles, Tokens, Icons, Navigation, Status, Tabellen, Formulare und Komponenten vor neuen Varianten verwenden. Nur fachlich begründete modulbezogene Ergänzungen, keine neue Designbibliothek, kein externes CDN, kein globaler Umbau neben dem Auftrag. Optik darf Datenschutz, Autorisierung, Audit, Datenintegrität, Performance und Ressourcenlimits nicht verschlechtern. |
| UI-Q11 | **Interaktive und flüssige Bedienung:** Native Bedienelemente, lokales JavaScript und asynchrone Fetch-/AJAX-Anfragen gezielt einsetzen, wenn sie Klicks, Seitenwechsel, Eingabewiederholungen oder Wartezeit vermeiden. Sinnvolle Interaktionen gehören zur Implementierung und Abnahme, nicht in eine unverbindliche spätere Ausbaustufe. Kein JavaScript-Selbstzweck; siehe nachfolgende Regeln. |

### Progressive Interaktion und AJAX (verbindlich, Auftraggeber 16.12.2026)

Vor jeder neuen oder wesentlich geänderten Oberfläche prüfen, welche Interaktionen den tatsächlichen Arbeitsablauf verbessern. Wo sinnvoll, ist deren Umsetzung verpflichtend. Bevorzugte Muster:

| Anwendungsfall | Erwartetes Verhalten |
|---|---|
| Suche, Filter, abhängige Auswahlfelder | Live-Treffer bzw. kontextabhängige Auswahl mit kurzer Entprellung, aktueller Trefferzahl, Zurücksetzen und gegebenenfalls URL-/Verlaufszustand. Einfache Filter dürfen native GET-Formulare bleiben, wenn dadurch kein relevanter Bediennachteil entsteht. |
| Listen, Drilldowns, Historien | Auf- und zuklappbare Details direkt im Kontext, geschützte Inhalte erst bei Bedarf laden, Pagination im geöffneten Bereich ohne unnötigen Seitenwechsel. |
| Beiträge, Bestellungen, Mengen und Preise | Automatische serverseitige Neuberechnung einer Vorschau bei relevanten Eingabeänderungen; keine doppelten Berechnungsregeln in JavaScript, keine veralteten Beträge als gültige Vorschau. |
| Formulare und Bearbeitung | Bedingte Felder, sinnvolle Vorbelegung, lokale Eingabehilfen, verständliche Validierung und gezielte Aktualisierung betroffener Bereiche. Serverseitige Feldprüfung und fachliche Bestätigung bleiben verbindlich. |
| Aktionen und Rückmeldungen | Bei geeigneten Aktionen aktualisierte Zeile/Status/Summen und betroffene Aufgabenanzeige unmittelbar zeigen; eindeutige Rückmeldung und Schutz vor Doppelklicks. Eigenständige komplexe Abläufe dürfen reguläre Seitenwechsel behalten. |
| Kopieren, Auswahl, Vorschau | Zugängliche lokale Komfortfunktionen, gemeinsame Komponenten und native Alternativen verwenden. |

Technische und fachliche Grenzen:

- Progressive Enhancement: bestehende Django-Templates, HTML-Fragmente und bei Bedarf kleine JSON-Antworten; lokale externe JavaScript-Dateien und vorhandene
  gemeinsame Helfer. Native HTML-Funktionen (z. B. details/summary) bevorzugen, wenn sie ausreichen. Kernabläufe möglichst mit regulären Links und
  GET-/POST-Formularen auch ohne JavaScript nutzbar halten; begründete Ausnahmen dokumentieren. Keine separate SPA, neue JS-Frameworks, externen CDNs oder
  zusätzlichen Dienste ohne den bestehenden ADR-/Freigabeprozess.
- Derselbe serverseitige Fachpfad für reguläre und asynchrone Requests; keine duplizierte Preis-, Berechtigungs- oder Validierungslogik. Jeder Endpoint und
  jedes Fragment prüft aktuelle Rechte, Objektumfang, MFA und Validierung selbst; schreibende Requests zusätzlich CSRF, Audit, Transaktionen und Idempotenz
  gemäß Fachvertrag. GET bleibt lesend. Header, JavaScript und ausgeblendete Elemente sind keine Autorisierung.
- Häufige Eingaben normalerweise 300–400 ms entprellen; überholte Leseanfragen abbrechen und verspätete Antworten sicher verwerfen. Keine unnötigen
  Einzelanfragen je Tabellenzeile, ungebremsten Requests oder Hintergrund-Polling. Inhalte, Datenbankabfragen, Antwortgrößen und DOM begrenzen; geschützte Daten
  weder in gemeinsamem Cache noch dauerhaft im Browserspeicher ablegen.
- Ladezustand, verständlichen Fehler und Wiederholungsmöglichkeit für Lesevorgänge anzeigen. Bei Fehlern oder geänderten Eingaben veraltete Vorschauen nicht als
  aktuell darstellen. Bei Schreibvorgängen Doppelsubmit verhindern, tatsächliches Serverergebnis abwarten, keine automatische Wiederholung nach unklarem
  Ergebnis oder MFA-Weiterleitung. Keine optimistische Erfolgsmeldung bei finanziellen oder anderen verbindlichen Aktionen.
- Nur erwartete Antworten desselben Origins verarbeiten, keine ungeprüften HTML-/Script-Inhalte aus Fremdquellen oder Nutzereingaben einfügen. Bestehende CSP
  und Sicherheitsmaßnahmen erhalten. Abgelaufene Sitzungen, verweigerte Rechte und fehlerhafte Fragmente nicht als normale Inhalte in die Seite einsetzen.
- Tastatur, sichtbarer Fokus, zugängliche Zustands-/Lademeldungen, mobile Bedienung und nachvollziehbare Navigation erhalten. Beim gezielten Aktualisieren
  Eingaben, Auswahl und Filter möglichst erhalten; betroffene Summen, Status und Aufgabenanzeige konsistent aktualisieren. Keine unnötige Bewegung oder
  Fokusverluste.

Abnahme: sinnvolle Interaktionen und begründete Entscheidungen gegen AJAX im Arbeitsumfang benennen. Im lokalen Browser nicht nur das statische Layout, sondern
auch die Interaktion prüfen: schnelle Eingabe, verspätete/fehlerhafte Antwort, wiederholte Aktion, Auf-/Zuklappen, Pagination, Rechteentzug/Sitzungsablauf,
Tastatur, mobile Ansicht und nativer Fallback, soweit jeweils anwendbar. Automatisierte Endpoint-, Autorisierungs-, Idempotenz- und Query-Wachstumstests
ergänzen; Request-Anzahl und Antwortumfang prüfen. Fehlende Browserprüfung ausdrücklich offenlassen. Keine unnötige zusätzliche CI-Stufe; kostenlose
Standard-Runner-CI zur Validierung ist ohne zusätzliche Freigabe zulässig.

### Visuelle Definition of Done

- Vor Implementierung: vergleichbare vorhandene Referenzansichten, gemeinsame Komponenten, wichtige Benutzeraktionen und relevante Zustände benennen.
- Nach Implementierung: tatsächliche Anwendung mit synthetischen Testdaten lokal im Browser prüfen (mindestens breite Desktopansicht und 360px Mobilansicht, bei
  Bedarf Tablet; zusätzlich Zoom und Tastatur). Repräsentative gefüllte Ansichten, lange Werte, leere Listen, relevante Filter/Drilldowns/Pagination,
  Fehler-/Lade-/Erfolgszustände und berechtigungsabhängige Ansichten prüfen, soweit auf die Änderung anwendbar.
- Prüffragen: Erfasst der Nutzer sofort Zweck, wichtigste Information und nächste Aktion? Sind Hierarchie, Piktogramme, Farben, Abstände und Ausrichtung
  konsistent? Wird Platz sinnvoll genutzt? Sind Beträge, Status und Details fachlich richtig und vollständig prüfbar? Funktioniert die Ansicht ohne Überlauf,
  mit Tastatur und auf schmalen Geräten?
- Offensichtliche Mängel im betroffenen Umfang eigenständig beheben und erneut prüfen. Kein Hand-off eines erkennbar unfertigen Layouts mit dem Hinweis, der
  Owner könne später Styling anfordern. Bei systemweiten Mängeln außerhalb des Auftrags gezielte Folgearbeit dokumentieren, keinen unautorisierten Großumbau
  beginnen.
- Abnahmebericht nennt konkrete Route, getestete Ansichtsbreiten, Zustände, Befunde, Korrekturen und verbleibende Punkte. Tatsächlich beobachtete
  Browserergebnisse oder Screenshots aus synthetischen Daten genügen als visuelle Evidenz; Mockups und bloße Template-Inspektion sind keine Browserabnahme.
  Bestehende automatisierte Tests für Verhalten, Berechtigungen, Query-Wachstum und Accessibility bleiben notwendig.
- Ist die lokale Browserumgebung für den Agenten nicht verfügbar, visuelle Abnahme ausdrücklich als offen kennzeichnen und dem Owner genaue
  Testdatenvoraussetzungen, Routen und Prüfschritte mit dem lokalen Aktualisierungs-/Prüfbefehl geben. Bis tatsächlicher Rückmeldung oder ausdrücklicher
  Owner-Abnahme keine visuelle Fertigmeldung. Keine unnötigen zusätzlichen CI-Läufe, Browserbibliotheken oder kostenpflichtigen Dienste allein für diese Regel
  einführen; kostenlose Standard-Runner-CI zur Validierung bleibt ohne zusätzliche Freigabe nutzbar, Push/PR/Merge/Deployment und kostenpflichtige Dienste
  bleiben freigabepflichtig.

Öffentliche Website: konfigurierbare Themes A/B/C, A initial, Vereinsidentität, validierte Farben/Schriften/Medien, öffentliche Menüs und veröffentlichte
Revisionen. Keine beliebige CSS-/JS-Eingabe. Angemeldetes Portal: ein eigenständiges, kompaktes, serifenloses Design; öffentliche Theme-Wechsel dürfen keine
Portalfarben, Typografie, Navigation oder Dichte ändern. Bestehende Theme-Daten erhalten; nicht mehr wirksame Portal-Overrides nicht destruktiv löschen.

Portal-Shell: Dashboard als Standard nach Login mit sicheren next-/MFA-Weiterleitungen, gruppierte einklappbare Navigation (Mitgliederbereich,
Webseitenverwaltung, Vereinsverwaltung, Administration, Mein Konto), öffentliche Website als erster Link direkt unter dem Vereinslogo, Dashboard danach
(Standardziel nach Login), Abmelden dauerhaft unten als CSRF-POST. Leere Gruppen/fehlende Module ausblenden; aktive Route und Tastatur/Fokus/360px/Zoom.
Vereinsidentität, Erscheinungsbild und Rollen/Rechte ausschließlich Administration; Seiten/News/Termine in Webseitenverwaltung; Konto nur persönliche
Einstellungen, Passwort/MFA und Benachrichtigungen.

Gemeinsame Komponenten für Tabellen, Filter/Suche/Pagination, Sortierung, Formfelder, Fehler, Status, Aktionsleisten, Bestätigungen, Leerzustände,
Druckansichten. Keine Kachelpflicht, keine willkürlichen Modul-Shells. Dashboard priorisiert tatsächliche Fälligkeiten, Überfälligkeit, Handlungsbedarf und
berechtigte News; Module liefern geprüfte Adapter, keine Platzhalter mit erfundenen Zahlen. WCAG 2.2 AA Ziel, Browser-/Tastaturtests pro Modul und
Gesamtprüfung. Navigation ist keine Autorisierung. Lokale einheitliche SVG-Icons mit Textlabels für Links, Gruppen und Abmelden; keine externen
Icon-/Font-Ressourcen. Moduladapter nutzen die vorhandene Registry und Icon-Schlüssel.

Vereinsidentität unter Administration (Name, Untertitel, Logo, Favicon, Titelbild) direkt speichern und öffentlich übernehmen; getrennte Seite Erscheinungsbild
für Designvorlage, Schriften, Farben, Layout und öffentliche Navigation mit bisheriger Vorschau-/Entwurfsfreigabe.

Direktübernahme benötigt beide bestehenden Theme-Rechte, keine stillschweigende Veröffentlichung von Designentwürfen.

Kein separater Identitätsentwurf im regulären Ablauf.

Logo, Favicon und Titelbild mit jeweils eigenem Upload, Auswahl und Vorschau; Upload übernimmt nur die betreffende Zuordnung sofort, Auswahl vorhandener Bilder und Text per Speichern.

Titelbild und Bildvorschauen zeigen das gewählte Bild vollständig und unverzerrt innerhalb ihres Rahmens (kein Beschnitt hochformatiger Logos).

Bildbibliothek zeigt aktuelle Verwendung; nur aktuell öffentlich zugeordnete Bilder sind vor Löschung geschützt.

Frühere Theme-Vorschauen und Restore nutzen aktuelle Identität.

Altentwurfsreferenzen auf gelöschte Bilder werden kontrolliert bereinigt, übrige Werte erhalten (ADR-0015/0016).

Automatische begrenzte Browser-Verkleinerung mit Größenhinweis, verständliche Fehler und Rückweg; serverseitige Grenzen bleiben verbindlich.

Erscheinungsbild: Designvorlage, Schriften/Formen/Platzhalter, Startseitenreihenfolge und öffentliche Navigation, Farben zuletzt vor „Entwurf speichern“.
Hex-Eingabe mit sichtbarer effektiver Farbe, kontrastreicher Beschriftung und nativem Farbwähler; leere Werte erben die Vorlage. Keine zusätzlichen
Designbibliotheken.

CMS-Statusanzeigen verwenden gemeinsame farbliche Labels mit eindeutigem Text und dekorativem Symbol. Veröffentlichungszustand und Zielgruppe werden getrennt
angezeigt; bei gleichzeitig wirksamer Veröffentlichung, geplantem Stand und neuerem Entwurf jeweils die zugehörige Zielgruppe. Keine Bedeutungsübermittlung
allein durch Farbe.

Der gemeinsame Rich-Text-Editor verwendet gruppierte lokale SVG-Iconbuttons mit deutschen zugänglichen Namen und Tooltips, sichtbarem aktivem Format,
Tastaturfokus und mindestens 44px großen Bedienflächen. Die Formatierungsleiste grenzt unmittelbar an die Schreibfläche. Bestehende Link-, Tabellen- und
Medienwerkzeuge sowie das Inhalts- und Berechtigungsmodell bleiben erhalten.

Tabellenwerkzeuge befinden sich in einem kompakten, tastaturbedienbaren Dropdown der Formatierungsleiste unmittelbar über der Schreibfläche. Tabellenaktionen
sind nur im passenden Kontext verfügbar; Links und Bilder befinden sich ebenfalls als eigene Icon-Dropdowns in der gemeinsamen Toolbar. Die Einfügeformulare
sind nur bei Bedarf sichtbar; interne Zielsuche mit Typfiltern, externe HTTPS-Links, Titelbildauswahl, Bildtexte und Drag-and-drop bleiben erhalten.

Veröffentlichungsaktionen stehen als verbindlicher Standard für alle Module mit Publikationsworkflow (derzeit Nachrichten, Seiteninhalte und Erscheinungsbild)
in der gemeinsamen Karte „Veröffentlichungsstatus“ neben dem gespeicherten Stand, direkt unter dem Seitenkopf und oberhalb der Bearbeitungsformulare. Keine
zusätzliche Veröffentlichungskarte. Auf Mobilgeräten werden beide Karten untereinander dargestellt; Status und Aktion bleiben zusammen. Keine Übertragung dieses
Publikationsworkflows auf direkt wirksame Einstellungen oder fachlich andersartige Freigaben. Bei veröffentlichungsfähigem Entwurf und vorhandener Berechtigung
erscheint genau ein Veröffentlichungsformular; Sperren, Bestätigung und geplante Veröffentlichung bleiben unverändert. Ohne ausstehenden Entwurf bleibt das
Formular ausgeblendet (Erscheinungsbild behält die deaktivierte Statusanzeige).

Bildauswahl (verbindlich für alle Module): Jede Auswahl konkreter Bilder verwendet die gemeinsame ImageSelect-/Image-Picker-Komponente mit Miniaturen in der
aufklappbaren Liste und eindeutig erkennbarer aktueller Auswahl (Vorschau, Text, Auswahlmarkierung).

Das gilt für News-/Seitenbilder, Vereinslogo/Favicon/Titelbild, vorhandene Bild-Platzhalter und künftige Bildfelder.

Keine neuen rein textbasierten Bild-Dropdowns oder modulspezifischen Varianten.

Native Auswahl als No-JS-Fallback, Tastatur-/Fokusbedienung und mobile Darstellung; ausschließlich autorisierte lokale Bild-URLs, keine neue Freigabe durch die Auswahl.

News verwenden einen gemeinsamen kompakten Artikelkopf (kleines Vorschaubild links, Datum und Überschrift rechts, Text darunter), auch in der geschützten
Vorschau und öffentlichen/internen Detailansicht.

Die zwei neuesten öffentlichen Nachrichten auf der Startseite erscheinen untereinander mit vollständigem formatiertem Inhalt; weitere Nachrichten und Listen nur mit kurzem Textauszug.

Kein zusätzliches großflächiges Titelbild im Artikeltext.

Vereinsidentitätsbilder behalten die direkte Übernahme, Artikelbilder den Revisionsworkflow.

Anhänge: gemeinsame PDF-Auswahl und Upload unter dem Inhaltseditor, Dateibezeichnung und Größe sichtbar, An-/Abwahl gilt nur für den neuen Entwurf.
Veröffentlichung und Vorschau verwenden die gleichen Revisions-/Zielgruppenregeln wie Bilder. Downloadliste unter vollständigem Inhalt (einschließlich der zwei
neuesten Startseitenmeldungen); keine Dateilinks in verkürzten Teasern. Keine eingebettete PDF-Vorschau.

Kontextuelle Bearbeitung (verbindlich für alle öffentlich sichtbaren, direkt pflegbaren Inhalte und künftigen Module): dezenter gemeinsamer Bearbeiten-Link mit
lokalem Stift-Symbol und verständlichem Text am Inhalt/Artikelkopf, ohne Overlay, schwebende Adminleiste oder reservierten Platz für normale Besucher.

Nur bei tatsächlich vorhandenen objektbezogenen Bearbeitungsrechten und gültiger MFA-Sitzung rendern; CMS prüft insbesondere sämtliche geschützten historischen
Zielgruppen, Vereinsidentität beide erforderlichen Theme-Rechte.

Links öffnen den vorhandenen Editor, niemals Änderungen über GET.

Öffentliche und interne Nachrichten, CMS-Seiten, Start-/Kontakt-/Mitglied-werden-Inhalte und Vereinsidentität/Erscheinungsbild nutzen denselben Stil.

Noch nicht implementierte Module (z. B. Termine) erhalten erst mit ihrem echten Editor und dessen Autorisierung einen solchen Link.

Die bestehenden Editor-/Publikations-/Freigaberegeln und serverseitigen Zugriffsprüfungen bleiben unverändert.

Keine zusätzlichen Edit-Links in geschützten Entwurfsvorschauen mit vorhandenem Rücklink.

Responsiver Inhaltsbereich (öffentliche Seiten, interne Nachrichten, Vorschau, Startseitenabschnitte): Inhalte nutzen die verfügbare Breite ihres umgebenden
Containers bzw. ihrer Spalte. Keine zusätzliche feste Zeichenbreitenbegrenzung für Absätze, Listen oder Zitate in bereits breit angelegten Inhaltskarten. Der
Hero-Text nutzt seine Spalte (ohne Illustration die gesamte Inhaltsbreite); der responsive Seitenrahmen bleibt erhalten. Freistehende Artikelbilder auf breiten
Ansichten mittig und proportional ohne erzwungenes Hochskalieren; kompakte Nachrichtenkopf-Miniaturen bleiben links. Tabellen, lange Wörter und Medien dürfen
auf Mobilgeräten nicht über den Inhaltsbereich hinauslaufen. Schmale Anmelde-/Kontokarten und zweckmäßig begrenzte Verwaltungsformulare bleiben unverändert.

Seiteninhalte: Unser Verein über gemeinsamen CMS-Editor mit kontextbezogenem Edit-Link; neue öffentliche Seiten über + Seite anlegen mit stabiler Kurzadresse,
Links unter Unser Verein und optionaler Hauptnavigation. Rücknahme direkt in der oberen Veröffentlichungskarte, mit ausdrücklicher Bestätigung, Erhalt von
Historie und erneuter Veröffentlichung.

Seitenübersicht zeigt nicht archivierte Seiten immer zuerst, danach klar markierte archivierte Seiten; Paginierung nach Sortierung (25 pro Seite), Filter „Nur
archivierte Seiten“, Rückkehr „Alle Seiten anzeigen“. Archivierung/Wiederherstellung in der Veröffentlichungskarte; Wiederherstellung publiziert nicht
automatisch.

Interne CMS-Linkziele: native Auswahl in typisierten Gruppen, jede Option mit sichtbarem Präfix (`Seite:`, `News:`, `Funktion:`), lokale Portal-SVG-Icons in
tastaturbedienbaren Typfiltern (Alle/Seiten/News/Vereinsfunktionen). Identische Darstellung und Filterung nach Suchabruf. Kein Präfixzwang für frei gewählten
Linktext im veröffentlichten Inhalt. Weitere Fachmodule erhalten eigene eindeutige Typen/Icons, nur bei tatsächlich verfügbaren und autorisierten Zielen.

Vereinsverwaltung → Mitgliedschaftstypen: gemeinsames Portal, aktive Typen vor inaktiven, Suche und 25er-Pagination; Stammdaten/Status direkt speichern,
Regelentwurf separat mit Ja/Nein/Ungeklärt, Gültigkeit, lokaler Testfreigabe oben beim Regelstand, Versionshistorie und Änderungsübersicht. Freigabe nur mit
eigenem Recht, keine Produktivwirkung.

#89 Präzisierung: normale Verwaltungsbegriffe (Regelversion freigeben, Freigegeben), keine modulspezifischen Testbetrieb- oder offenen Satzungsfragen-Banner.
Fachflags ausschließlich Ja/Nein, nicht gesetzte historische Werte als Strich, beim neuen Entwurf Nein als änderbarer Vorschlag. Vor Freigabe alle fünf Flags
explizit gespeichert; gültig ab heute vorausgefüllt. Keine Änderung des technischen lokalen Sicherheitsgates.

Vereinsverwaltung → Mitglieder importieren: CSV-Vorlage, Upload, aufklappbare Feldzuordnung, Vorschautabelle mit Summen, Status und Details, explizite Auswahl
bestehender Änderungen und Bestätigung; Konflikte blockieren Übernahme. Zwei getrennte Ansichten: Upload und Zuordnung, anschließend Vorschau und expliziter
Importbutton ohne erneute Dateiauswahl (kein persistiertes Upload-Archiv). Eigene Importhistorie mit Aggregaten; keine Kontoaktivierung oder automatische
E-Mail.

Webseitenverwaltung → Kontakteinstellungen: Aktiv/Deaktiviert, mehrere Empfänger (eine Adresse pro Zeile), Bestätigungstext, direkt speichern, Änderungsverlauf.
Separate Berechtigung; keine SMTP-Secrets in der UI. Nur synthetische Empfänger bis Freigabe.

#38: Öffentliche Seite Mitglied werden → Mitgliedsantrag stellen; validiertes Formular, neutrale Eingangsbestätigung, einmaliger E-Mail-Link → Bestätigungsseite
mit explizitem POST. Vereinsverwaltung → Mitgliedsanträge: Statusübersicht, paginierte Anträge aller Zustände und ausklappbare Kontaktdaten. Noch keine
Aufnahme-Aktion (#39).

Kontoidentität (verbindlich): Jede angemeldete interne Seite zeigt das aktuelle Konto zentral im gemeinsamen Portal- bzw. Konto-Layout, außerhalb einklappbarer
Menüs, mit Anzeigename (falls vorhanden) und eindeutiger Login-E-Mail. Vor abgeschlossener MFA neutrale Kennzeichnung des Kontos für diese Anmeldung; keine
Anzeige von Rechten oder geschützten Mitgliedsdaten, keine Identität für anonyme Besucher. MFA-Aktionen teilen eine responsive Aktionsleiste: Bestätigung grün
mit lokalem Häkchen-Icon, Abmelden rot umrandet mit lokalem Logout-Icon; getrennte CSRF-geschützte POST-Formulare. Keine Änderung der Authentifizierungs- oder
Autorisierungslogik.

#38 Owner-Feedback: Typauswahl entfernt; alle Anträge als Zeilen inklusive separatem Mailstatus; auf Startseite einmaliger direkter Antrag-CTA im
Kontaktbereich, sonst im Über-uns-/Hero-Bereich. Linkgenerator → Vereinsfunktionen → Funktion: Mitgliedsantrag stellen bzw. Kontaktformular. Neue verlinkbare
öffentliche Funktionen in derselben serverseitigen Registry registrieren; private Ziele nur nach explizitem Audience-/Rechtevertrag.

Verbindlicher gemeinsamer UI-Standard (Owner 15.12.2026): Checkbox/Radio links, zugehöriger klickbarer Text rechts; mehrzeilige Texte umbrechen unter dem Text,
nicht unter dem Steuerelement. Fehler und blockierende Status unabhängig vom gewählten Theme rot mit kontrastreichem Hintergrund/Rand bei Meldungsblöcken, auch
bei JS-Editorfehlern; keine alleinige Farbcodierung. Wiederverwendbare lokale SVG-Icons mit verständlichen Textlabels bei Aktionen, Navigation, Überschriften
und Status, wo sie Orientierung schaffen. Keine externen Icon-CDNs, keine dekorativen Icons in jedem Feld, aria-hidden für dekorative SVG. Bestehende gemeinsame
Komponenten wiederverwenden.

## Personenbezogene Rollenverwaltung (#39)
Rollen und Rechte: Vorlagen und Grundrollenkonfiguration zentral, Zuordnungen pro Konto gruppiert und nach Name/E-Mail suchbar. Name und Link auf den
Mitgliedsdatensatz nur bei vorhandener Mitglieds-Leseberechtigung. Im Mitgliedsprofil Rollen und zusätzliche Einzelrechte in einer gemeinsamen Karte direkt
hinzufügen/entziehen (mehrere Rollen in einer Transaktion); identische Ziel-/Scope-/Delegations-/MFA- und Audit-Prüfungen wie zentrale Rechteverwaltung. Konten
ohne sichtbares Mitgliedsprofil behalten einen eigenen konto-bezogenen Verwaltungszugang. Verwaltungsdelegation getrennt, keine neuen Berechtigungen oder
produktiven Freigaben.

#39 Mitgliedsdetail: Das Stammdatenformular nutzt die volle Breite seiner Karte; Felder fließen im verfügbaren Raster (mindestens 15rem breit), Straße und E-Mail erhalten eine eigene volle Zeile.

#39: Fehlende Kontostatus-/Versandrechte in der Mitgliederliste und im Detail ausdrücklich erklären statt leerer Spalten. Grundrollenauswahl erklärt
ausgeschlossene Rollen einschließlich privilegierter Rechte und bietet direkte Bearbeitungslinks; geeignete Rollen erhalten ein grünes Haken-Piktogramm („Als
Grundrolle auswählbar“), ausgeschlossene Rollen ein rotes X-Piktogramm mit Grund. Rollenformulare gruppieren Rechte nach Bereich, beschreiben jedes Recht kurz
und kennzeichnen privilegierte Rechte (MFA/Objekt-Scope und Eignung für die automatische Grundrolle); die Grundrollenauswahl listet die zulässigen nicht
privilegierten Rechte explizit auf. Rechtekarte ohne members.manage nur lesbar.

#39 Tabellenpagination: gemeinsame Portal-Komponente mit abgesetzter Fußzeile, Ergebnisbereich, Seitenanzeige und gleich großen Zurück-/Weiter-Aktionen mit
lokalen Pfeil-Icons; an den Grenzen nicht interaktive deaktivierte Zustände. Suche bleibt beim Blättern erhalten. Fußzeile außerhalb des horizontal scrollbaren
Tabellenbereichs, auf schmalen Geräten umbrechbar. Mitglieder, Anträge und Personen/Rechte verwenden dieselbe Komponente.

#39: Bei nicht aktiver Mitgliedschaft erhält ein weiterhin anmeldbares Konto eine verständliche eigene Statusansicht mit Konto-/Sicherheitsaktionen statt leerem
Vereinsdashboard. Keine nicht freigegebenen Finanz- oder Vereinsfunktionen anzeigen. Unabhängige technische Administration bleibt gesondert berechtigt.

#39 Mitgliedschaftsvorgänge: Auswahl über beschriftete Vorgangslinks (ohne JavaScript), aktuelle Typ-/Statusinformation, nur je Vorgang relevante Eingabefelder,
heutiges Datum vorausgewählt, Datumsgrenze im Browser und serverseitig. Ehrenmitgliedschaft erklärt zuständiges Organ, rein lokale Ehrenmitgliedschaft (HONORARY
mit Bienen bzw. HONORARY_NO_BEES ohne Bienen, kein IVR-/DIB-Ehrenstatus) und den noch gesperrten Portal-Verleihvorgang ohne Schreibaktion. Einstieg im
Mitgliedsprofil direkt an der aktuellen Mitgliedschaft.

#39: Gleiches und rückwirkendes Wirksamkeitsdatum zulassen; Wirksamkeitsdatum und Erfassung getrennt anzeigen. Ersetzte leere Tagesintervalle im Verlauf als
reine Historie markieren, keine künstlichen Daten. Konflikte mit späteren Vorgängen ausdrücklich erklären.

#39 Mitgliedsanträge: In der Spalte Mailversand bei berechtigten unbestätigten Anträgen die sekundäre Aktion „Bestätigung erneut senden“ mit lokalem Mail-Icon,
auch bei abgelaufener Frist. Bei noch anstehendem/laufendem Versand und bestätigten Anträgen keine erneute Aktion. Rückmeldung über die gemeinsame
Meldungskomponente; Annahme des Mailauftrags nicht als Zustellung ausgeben.

#39: Bei ungeklärtem bisherigen Mitgliedschaftstyp im Typwechselformular konkret erklären, dass eine individuelle reguläre Zuordnung möglich ist, ohne den Typ
global umzudefinieren. Hinweis auf den gesperrten Ehrenwechsel nur bei tatsächlichem Ehrenstatus.

#39: Beim bereits erfassten Todesfall dieselbe Vorgangsseite als Korrektur anzeigen, Datum aus Originalereignis lesen, nur Nachweis und Bestätigung verlangen.
Direkter Link in Mitgliedsdetail; Sperrgrund bei späteren Vorgängen/Archivierung. Kontoentsperrung nur als gesonderte optionale Recovery-Aktion, nicht implizit.

#39 Mitgliedsanträge entscheiden: Beschlussdaten und Aufnahmeangaben getrennt, Beschluss- und Eintrittsdatum heute vorausgefüllt (rückwirkend möglich),
Bestätigung links neben dem Text. Aufnahmeangaben nur bei Aufnahme, Organisationsname nur bei juristischen Personen, Zustimmungs-/Vertretungsnachweis nur bei
Minderjährigen bzw. juristischen Personen. Dasselbe bedingte Organisationsfeld im öffentlichen Antrag. Lokales progressives JavaScript blendet nicht relevante
Felder aus und deaktiviert deren Übermittlung; ohne JavaScript bleibt das Formular mit Hinweisen bedienbar. Bekannte Antragsidentität bleibt schreibgeschützt;
keine Änderung von Beschluss-/Nachweispflichten oder Rechten.

#39: Einheitliche lokale SVG-Piktogramme neben lesbaren Texten in Mitgliederliste, Mitgliedsdetail, Anträgen und Rechteübersicht. Statuskomponente unterscheidet
aktiv, verstorben (Totenkopf), ausgetreten, ausgeschlossen, aufgelöst, gesperrt, offen, archiviert und ungeklärt. Korrigierte historische Status bleiben neutral
gekennzeichnet. E-Mail-Adresse mit Brief, fehlende Adresse mit durchgestrichenem Brief, Konto-/Einladungsstatus mit passenden Symbolen. Keine neuen
personenbezogenen Daten oder Berechtigungen; dekorative SVGs aria-hidden und ohne Fokus.

#39 Antragsaufnahme: persönliche Daten (Geburtsdatum optional nur natürliche Personen), vollständige Anschrift, E-Mail beim öffentlichen Antrag Pflicht,
Festnetz/Mobil optional, Bienenhaltungsabsicht und bedingte aktuelle Völkerzahl, optionale Mitteilung, getrennte Satzungs-/Datenschutzhinweise. Vollständige
Antragszusammenfassung nach E-Mail-Verifikation in Liste und Entscheidungsseite; Typ nur Vorstand, keine automatische Auswahl. Manuelle Aufnahme mit
Papierantrags- und Beschlussnachweis, E-Mail optional.

## Mitgliedsdetail als modulare 360°-Ansicht (#39, Owner-Präzisierung)
Mitgliedschaft, Onlinekonto und vorhandene Angaben bei Aufnahme in einem gemeinsamen responsiven Kartenraster (bis zu drei Spalten nach verfügbarer
Inhaltsbreite, mobil eine Spalte). Rollen/Einzelrechte und Stammdaten bleiben breite Arbeitsbereiche; Verlauf und Änderungsprotokoll stehen bei ausreichendem
Platz nebeneinander. Vorhandene Berechtigungen, Formulare, Status und Nachweise unverändert. Kein Platzhalter für nicht verfügbare Module, keine synthetischen
Kennzahlen in der echten Ansicht.

Mit dem jeweiligen Modul ergänzen: EPIC-05 Völkermeldung (Meldejahr, letzte gültige Revision, Datum, Vorjahresvergleich und mehrjähriger Verlauf; Aufnahmedaten
bleiben getrennt, fehlend ist nicht null); EPIC-15/09 Beiträge und Finanzen (Jahresstatus, offene Forderungen, Zahlungen und Abgaben nur aus autorisierten
Finanzprojektionen); EPIC-14 Geräte (laufende Ausleihen, nächste Rückgabe, überfällige Ausleihen, Historie); EPIC-08 Sammelbestellungen (laufende Bestellungen,
Mengen, Zahlungs-/Abholstatus und Jahresübersicht); EPIC-07 Termine (eigene Anmeldungen und anstehende Termine, keine erfundene Anwesenheitsstatistik); EPIC-05
persönliche Dokumente und Profilfreigaben (nur tatsächlich freigegebene, autorisierte Informationen).

Jede Karte kompakt mit lokalen Icons, klaren Stichtagen, Status und Link zur berechtigten Detailfunktion; Historie nur bei echten historischen Daten.

Fachmodule liefern objektbezogen autorisierte Projektionen, Rechte vor Abfrage/Aggregation; keine Daten aus fremden oder nicht freigegebenen Bereichen und keine neuen impliziten Rechte.

Keine Vorabimplementierung fremder Fachmodule oder neue Scope-/Release-Abhängigkeit.

#39 Onlinekonto: Konto sperren/entsperren direkt in der Statuskarte mit Schloss-Piktogramm, aufklappbarer Bestätigung und Pflichtgrund. Fehlende Berechtigung
oder Schutzgrund verständlich anzeigen. Änderungen mit gemeinsamer Rückmeldung und Rückkehr zur Konto-Karte; Audit mit Kontoleserecht. Keine neue Kontoaktion
bei nicht vorhandenem Onlinekonto.

#39 Kontoaktionen: Sperren als rot beschrifteter Button mit Schloss, Entsperren grün mit offenem Schloss; native aufklappbare Bestätigung mit Grund und
explizitem POST, keine Ein-Klick-Mutation. Bei notwendiger frischer MFA Rückkehr zur anfordernden internen GET-Ansicht (Mitgliedsdetail mit Kontoanker), kein
automatisches Wiederholen eines POST. Nach erstem vollständig erfolgreichen Login keine Einladungs-/Versanddetails oder Versandhinweise in der Kontokarte;
Aktivierung und letzte Anmeldung bleiben, Versandhistorie bleibt im Audit erhalten. Rollen/Rechte und Stammdaten als kompakte nebeneinanderliegende
Arbeitskarten bei ausreichender Inhaltsbreite; Stammdatenformular mit responsiven Feldspalten, mobil einspaltig. Keine Rechteänderung.

#39 Responsive Portalnavigation (Owner-Feedback): bis einschließlich 850 CSS-Pixel kompakter Kopf mit Vereinsname, sichtbarer Kontoidentität und beschriftetem
Hamburger-Button. Navigation standardmäßig geschlossen (auch ohne JavaScript); Abmelden nur im geöffneten Menü sichtbar, weiterhin CSRF-POST. Native
Details-Tastaturbedienung, Escape schließt und fokussiert den Menübutton; beim Wechsel auf Desktop wird die bisherige Sidebar automatisch geöffnet, beim Wechsel
zurück auf Mobil geschlossen. Neue Seiten öffnen mobil mit geschlossenem Menü; Gruppenpräferenzen und aktive Route bleiben erhalten. Ohne JavaScript bleibt das
Menü auch am Desktop manuell bedienbar. Keine Änderung von Routen, Rechten oder öffentlicher Navigation. Browserabnahme bei 360px, 850px, Desktop und Tastatur
bleibt erforderlich.

#39 Responsive Mitgliederliste: Desktop behält die bestehende Tabelle; bis 850 CSS-Pixel werden dieselben semantischen Zeilen als kompakte Karten dargestellt,
ohne horizontales Scrollen. Name/Nummer, Typ/Status, E-Mail, Onlinekonto und letzter Login, berechtigte Versand-/Detailaktionen und Sammelauswahl bleiben
nutzbar. Keine duplizierten Formulare oder Checkboxen, keine Änderung der Serverrechte; gemeinsame Suche und Pagination. Druck behält die Tabelle.
Browserabnahme (360px, 850px, Desktop, lange Namen/E-Mails, Auswahl und Tastatur) offen.

#39 Bestandsdaten: bei ungeklärter Personenart berechtigter kontextbezogener Button „Personenart zuordnen“, gesondertes Formular mit Nachweis/Bestätigung, keine
freie Änderung bekannter Identitäten. Vertretung bei gebundenem Onlinekonto bleibt gesperrt bis zur gesonderten Freigabe.

#39 Eigene Login-Adresse unter „Passwort und Sicherheit“ mit separater E-Mail-Änderung; gebundene Adresse im administrativen Stammdatenformular schreibgeschützt
mit Erklärung. Bestätigungslink und Passwort/MFA vor Übernahme, verständliche Rückmeldung (Mailauftrag gespeichert, nicht Zustellung), erneute Anmeldung nach
Übernahme. Keine Bearbeitung fremder Login-Adressen durch Stammdatenrechte.

#39 Bei vorgemerkter korrigierbarer Kündigung Status und Wirksamkeitsdatum im Mitgliedschaftsverlauf sowie berechtigter Button „Kündigungseintrag korrigieren“;
kontextbezogene Bestätigung und Nachweis. Historie kennzeichnet den Originaleintrag als korrigiert. Keine rechtliche Rücknahme oder automatische Reaktivierung
von Zugriffen.

#39 Mitgliedschaftsverlauf zeigt kontextbezogenen Button für den letzten noch nicht korrigierten Vorgang. Korrekturansicht nennt Originaltyp und
Wirksamkeitsdatum, verlangt Grund/Nachweis und Bestätigung; Kennzeichnung korrigierter Originale und Verweis auf Original im Verlauf. Bei
Wiederaufnahme-Korrektur deutlicher Hinweis auf Zugriffsverlust. Kein blindes Zurücksetzen älterer, widersprüchlicher oder nicht belegbarer Ereignisse.

#39 Beendigung deaktiviert den Onlinezugang; Konto-Status berücksichtigt auch bereits wirksame, noch nicht bereinigte Endzustände. Beim Korrigieren wirksamer
Beendigungen optionaler Entsperr-Checkbox nur bei Recovery-Berechtigung; gewöhnliche Entsperrung während Ende/Archivierung blockiert. Wiederaufnahme und
Kontoentsperrung bleiben getrennte dokumentierte Vorgänge.

## Gemeinsame fachliche Historie (alle Module)
Jedes Protokoll zeigt in verständlichem Deutsch Zeitpunkt (inkl. Uhrzeit), handelnde Person bzw. eindeutig gekennzeichnete Automatik, betroffenes Objekt
(Name/stabile Kennung), konkrete Aktion und tatsächlich geänderte Felder mit Vorher/Nachher bzw. hinzugefügt/entzogen. Wirksamkeit, Erfassungszeit,
Grund/Nachweis und Ergebnis bei Bedarf getrennt. Keine rein technischen Codes, Konto-IDs oder pauschale Meldung, soweit autorisierte Klartextidentität verfügbar
ist. Fehlende Altwerte ausdrücklich als nicht erfasst; keine erfundene Rekonstruktion. Responsive gemeinsame Komponente, chronologische Sortierung, paginierte
längere Historie, objekt-/feldbezogene Prüfung vor Ausgabe. Technische Logs bleiben separat und redigiert.

## Kompakte Tabellenwerte (#39)
Status und kurze Aktionsbeschriftungen bleiben vollständig und werden nicht mitten im Wort getrennt.

Desktop-Tabellen erhalten definierte Spaltenbreiten und eine sinnvolle Mindestbreite; bei schmalen Zwischenformaten ist die Tabellenfläche horizontal scrollbar statt unleserlich gestaucht.

Mobile Karten bleiben ohne horizontales Scrollen.

Lange Namen, Typbezeichnungen, Mitgliedsnummern und E-Mail-Adressen werden in der Liste bei Platzmangel visuell gekürzt; der vollständige Wert bleibt im DOM und per Titel bzw. Detailansicht verfügbar.

E-Mail-Adressen haben einen mailto-Link, E-Mail und Mitgliedsnummer eine lokale, tastaturbedienbare Kopieraktion mit Erfolgsmeldung bzw. manuellem Kopierdialog bei fehlendem Clipboard-Zugriff.

Ohne JavaScript bleiben Link und Detailansicht nutzbar.

Druck zeigt vollständige Werte.

Keine Änderung gespeicherter Werte oder Rechte, keine Übermittlung beim Kopieren.

Das Muster gilt auch für spätere Listen; keine wortinternen Umbrüche bei Status oder kurzen Aktionen.

#39 Rollenprotokoll: gemeinsame detaillierte Audit-Einträge in einem nativen, initial geöffneten und einklappbaren Protokollbereich. Pagination bleibt
erreichbar; keine Änderung der Recovery-Leseberechtigung.

#40 Mitgliederliste: kompakte gemeinsame Portal-Aktionsleiste für Aufnahme, Export und Sammelversand.

Icon und kurzer Buttontext statt erklärender Dashboard-Karten; nur berechtigte Aktionen, responsive Umbrüche.

Suche, berechtigte Filter, Filtern und Zurücksetzen möglichst in einer gemeinsamen Zeile; bei begrenzter Inhaltsbreite umbrechbar, mobil einspaltig.

Trefferzahl und bedingter Exporthinweis stehen in einer separaten, kompakten und optisch abgesetzten Ergebniszeile darunter.

Suchfeld und native Auswahlfelder mit zugänglichen Beschriftungen, lokalen funktionsbezogenen Piktogrammen (Suche, Mitgliedschaft, Status, Konto, Einladung,
Versand) sowie Filtern-/Zurücksetzen-Piktogrammen.

Angewendete Filter erhalten einen grünen Rand und dezent getönten Hintergrund; die Auswahl bleibt zusätzlich als Text sichtbar.

Keine zusätzliche große Filterüberschrift, kein JavaScript für Filterdarstellung.

Sammelversand und Hinweise zu eingeschränkten Kontorechten nativ aufklappbar, initial geschlossen; vorhandene Auswahl, CSRF, Bestätigung und serverseitige Berechtigungen bleiben unverändert.

Die Tabelle ist die primäre Arbeitsfläche.

Druckansicht ohne Aktionsleiste und Filter.

#40 Kontostatus- und Einladungsfilter in der kompakten Listenleiste nur bei vorhandener Statusleseberechtigung; bei aktiven Kontofiltern ausdrücklich „Export
ohne Kontofilter“. Einladungsdatum, Ablauf, Versandstatus und bekannte Aktivierung in kleinen sekundären Textzeilen, keine zusätzlichen großen Karten. Filter
und Daten bleiben objektbezogen geschützt.

#40 Konsolidierung: keine eigene Ämterseite oder doppelte Funktionspflege. Für zusätzliche Portalrollen vorhandenen Bereich Rollen und Rechte verwenden; bei
Offline-Mitgliedern Hinweis auf erforderliche Kontoaktivierung. Kompakte Filterleiste, Piktogramme und Hervorhebung angewandter Filter bleiben unverändert.

#42 Persönliche Daten unter Mein Konto: vorhandenes Portal-Detailgrid für Mitgliedschaft, stabile Stammdaten, Kontaktdaten und Konto. Bearbeitbare Kontakte nur
bei eigenem Schreibrecht, E-Mail-Wechsel verlinkt auf vorhandene Sicherheitsseite. Geschützte Daten ohne editierbare Felder; keine zweite Verwaltungsoberfläche.

#42 Änderungswünsche im persönlichen Profil über aufklappbare Aktion und kompakte Historientabelle; Arbeitsliste innerhalb der bestehenden Mitgliederverwaltung,
keine neue Hauptnavigation. Entscheidung mit Begründung; eigene Profiländerungswünsche sind mit passendem members.manage-Scope ebenso entscheidbar. Keine
zusätzliche Kartenwand in der Mitgliederübersicht.

## Handlungsbedarf im gesamten Portal (verbindlich)
Bei jeder neuen Funktion und jedem Statuswechsel prüfen, ob eine konkrete Person mit bestehenden Rechten aktiv werden muss.

Bei Handlungsbedarf einen registrierten Aufgabenadapter mit berechtigungs- und objektbezogenem offenen Zähler, roter Zahlenmarkierung am zugehörigen
Navigationspunkt und direkt erreichbarer lokaler Aktion (z. B. Toolbar) sowie priorisiertem Dashboard-Eintrag „Offene Aufgaben“ vorsehen.

Bei eingeklappten Gruppen bzw. Mobilmenü aggregierten Zähler zeigen.

Null ausblenden; reine Information, erledigte Vorgänge und nicht selbst bearbeitbare Fälle nicht als persönliche Aufgabe zählen.

Dashboard führt direkt zur Arbeitsliste, nicht zu einer bloßen Informationsseite.

Gemeinsame Komponente task_count.html, keine eigenen parallelen Benachrichtigungssysteme.

Zähler bei neuem Seitenaufruf aktuell, keine periodischen Hintergrundabfragen.

Barrierefreier Text und nicht nur Farbe.

Rechteentzug, Objekt-Scope, eigene Profilanträge mit und ohne Entscheidungsrecht, Abschluss und leere Zustände testen.

#42 Eigene offene Änderungswünsche zuerst in der Profilhistorie, kompakter Rücknahmebutton, farblich und textlich erkennbare Status und Entscheidungszeit.
Rücknahme beendet den Handlungsbedarf bei der Verwaltung. Jüngste Genehmigungen/Ablehnungen als informative Dashboard-Rückmeldung, nicht als rote Aufgabe, weil
keine weitere Aktion zwingend nötig ist.

#43 persönliche Völkermeldung von Persönliche Daten aus, roter Aufgabenindikator am Profil/Link bei tatsächlich fälliger eigener Pflichtmeldung; Verwaltung →
Völkermeldungen mit kompakter Filterleiste, Summen, Status, direkter Mitgliedsaktion und Link im Mitgliedsdetail. Fehlend deutlich von gemeldeten 0 getrennt.
Bestehende Tabellen-/Statuskomponenten, keine neuen Bibliotheken.

#43 Eigene fachliche Vereinsfunktionen gehören in den Mitgliederbereich (eigener Menüpunkt Meine Völkermeldungen, roter Aufgabenindikator), persönliche Daten
bleiben Kontoeinstellungen. Dashboard unterscheidet Pflichtaufgabe von neutralem Hinweis bei ungeklärter Pflicht; Meldeseite nennt konkreten Grund für nicht
verfügbare Bearbeitung.

Tabellenkarten mit randloser Tabelle (`portal-table-card`) behalten für direkt enthaltene Überschriften den gemeinsamen Innenabstand (mobil kompakter).
Tabellenkörper und Pagination bleiben bündig; keine modulspezifischen Padding-Korrekturen.

#43 Überfällige Pflichtmeldungen bleiben in eigener Navigation und Dashboard offen. Verwaltungsaufgabe umfasst fehlende überfällige Meldungen im verwaltbaren
Objekt-Scope und führt direkt zur bearbeitbaren Liste. Fristablauf ist Warnstatus, kein Schreibverbot.

#43/#89 Präzisierung Mitgliedschaftstypen (16.12.2026): wirksame Regeln oben in kompakter Status-Tabelle, Grundregel/Stammdaten, Historie und Audit einklappbar.
Regeländerung über kontextuellen Bearbeiten-Link, serverseitige Vorher-/Nachher-Vorschau ohne Schreibaktion, anschließend Entwurf oder atomare Speicherung und
Freigabe nur mit beiden bestehenden Rechten. Freigabefähige aktuelle Entwürfe als berechtigte Aufgabe im Dashboard und Navigationszähler mit gefilterter
Arbeitsliste. Mehrere sofortige Freigaben am selben Tag zulässig; ersetzte Versionen bleiben in der Historie. Aktuelle aktive Mitgliederzahl und Link nur im
vorhandenen Mitglieds-Lese-/Verwaltungsumfang; keine Prognose zukünftiger Zuordnungen.

#43 Präzisierung: heutiges Datum = sofort nach Freigabe; bestehende Zukunftsplanung begrenzt die sofortige Regel, in Vorschau anzeigen. Geplante freigegebene
Regel per Freigaberecht, Bestätigung und Pflichtgrund aufheben; direkt angrenzende vorherige Regel für den aufgehobenen Zeitraum fortführen. Keine physische
Löschung; rückwirkende Typregeln sind nur in freien historischen Zeiträumen ohne Überschneidung bestehender freigegebener Regeln zulässig.

#44: Mitgliederbereich → Geschützte Dokumente (nur freigegebene eigene/gemeinschaftliche Dokumente mit entsprechender ACL), Vereinsverwaltung → Dokumente
verwalten (Entwurf, Freigabe, Rücknahme, Versionen, Audit). Persönliche Anlage direkt im berechtigten Mitgliedsprofil, gemeinschaftliche Anlage in Verwaltung.
Keine öffentliche Vorschau oder CMS-Medienauswahl. Gemeinsame Tabellen, Pagination, Statussymbole und Audit-Darstellung.

#44: getrennte Navigation „Meine Dokumente“ und „Vereinsdokumente“ mit jeweils passender ACL. Persönliche Dateien nach Upload unmittelbar bereitstellen,
gemeinschaftliche Dateien weiterhin als Entwurf speichern und separat freigeben.

#44: Mitgliederdetail ergänzt eine kompakte Karte persönlicher Dokumente mit Status, Version, Änderungsdatum, direktem geschütztem PDF-Download und Link zur
Verwaltung. Nur im berechtigten Dokumentenumfang, separate Pagination (5 pro Seite), keine gemeinschaftlichen oder fremden Dokumente. Anlagebutton nur mit
globalem Dokumentenverwaltungsrecht.

#43/#44: Völkerbestand und Entwicklung im Mitgliederdetail mit letzter Meldung (Stichtag und Meldedatum), aktuellem Meldejahr, Vorjahresdifferenz und
zugänglicher Jahrestabelle. Vereinsstatistik in der Völkerverwaltung sowie im Dashboard aktiver gebundener Mitglieder: getrennte Diagramme gemeldete Völker und
eingegangene Jahresmeldungen; aktuelle Meldesumme und Differenz zum Vorjahr als ggf. vorläufig kennzeichnen. Maximal zehn Kalenderjahre, lokale SVG ohne neue
Bibliothek; fehlende Völkerzahlen bleiben Lücken, gemeldete Nullwerte sind echte Null. Vorstandsauswertung begrenzt auf bestehenden Mitglieder-Scope, Dashboard
ausschließlich Vereinsaggregate ohne Einzelmeldungen. Aufnahmedaten bleiben separat.

#43/#44 Abschluss der Völkerstatistik: Vorjahreswert zusätzlich als Kennzahl, Prozentvergleich nur bei zwei vorhandenen Meldesummen und positivem Vorjahreswert;
bei Null als Vergleichsbasis ausschließlich absolute Differenz. Völkerverwaltung zeigt für das ausgewählte Meldejahr den Fortschritt bestätigter
Pflichtmeldungen mit direktem Link zu fehlenden bzw. bearbeitbaren überfälligen Meldungen. Keine 100-Prozent-Annahme bei ungeklärter Pflicht.

#44: Ersteintritt direkt im Mitgliedsdetail bearbeiten; genaues Datum oder Jahr, bisherige Typ-/Statusbeginne sichtbar, Begründung und Bestätigung. Historische
Beginnkorrektur separat und ausdrücklich, nur mit zusätzlichem Lebenszyklusrecht und einfacher Historie. Änderungen im Audit mit Vorher/Nachher.

#44: Dashboard-Karte „Mitglieder des Vereins“ vor dem Völkerbestand, mit Gesamtzahl aktiver Mitgliedschaften und Aufteilung nach den tatsächlich konfigurierten
Typen. Stichtag heute, Offline-Mitglieder einbezogen; aktive Typen auch mit Null anzeigen. Deaktivierte Typen mit noch aktiven Zuordnungen bleiben sichtbar.
Keine Namen, keine Kontodaten, keine Vermischung mit zusätzlichen Ehrenauszeichnungen oder Rollen. Vorhandenes responsives Kennzahlenraster wiederverwenden.

#44: Mitgliederdetail zeigt Gültigkeitsbeginn von aktuellem Typ und Status. Ersteintrittskorrektur erlaubt bei komplexer Historie die ausdrücklich bestätigte
Ergänzung einer früheren aktiven Mitgliedschaft mit damaligem Typ. Jahresmeldeseite unterscheidet fehlende berechtigende Mitgliedschaft von ungeklärter Regel.

#44: Völkerdiagramme verbinden vorhandene Messpunkte über fehlende Jahre gestrichelt; keine interpolierten Werte oder zusätzlichen Datenpunkte.
Aufeinanderfolgende gemeldete Werte inklusive echter Null bleiben durchgezogen. Gilt für alle gemeinsamen Jahresdiagramme.

#86: Persönliche Daten → Öffentliches Profil; getrennte globale und feldbezogene Freigaben, gespeicherte private Vorschau, jederzeitiger Widerruf, öffentliche
Mitgliederübersicht mit Pagination. Name/Ort/Völkerzahl als ausdrücklich gespeicherter Snapshot, Kontakt/Funktion/Angebot/Text/Website separat. Persönlicher
einzelner Bild-Upload nutzt vorhandene JPEG/PNG-Aufbereitung; keine CMS-Bibliothek mit fremden Bildern. Kein externer Dienst oder automatische Veröffentlichung.
Keine neue Aufgabe, da freiwillig.

#86: Profilbild-Upload akzeptiert JPEG, PNG und statisches WebP, serverseitig unverändert bereinigt und als JPEG/PNG gespeichert.

#86: Profilbilder wie CMS-Bilder automatisch vor Upload verkleinern, mit sichtbarer Statusmeldung, blockiertem Doppelsubmit und erklärtem Fehlerpfad. Gemeinsame
Bildaufbereitung; keine neue Bibliothek.

#86: öffentliche Mitgliederübersicht nutzt das gemeinsame News-Teaser-Bildlayout (Bild links, Text rechts), zeigt sämtliche freigegebenen Profilfelder ungekürzt
im responsiven Kennzahlen-/Text-Raster. Detailansicht bleibt über den Namen direkt erreichbar, kein zusätzlicher Klick zum Lesen nötig. Gemeinsames Feldtemplate
für Übersicht, Detail und Vorschau; keine zusätzlichen Datenbankabfragen oder Bilddaten in der Liste.

#86 Owner-Korrektur: globale Profilaktivierung und ausdrückliche Bestätigung; separate Feldfreigabe-Checkboxen entfallen. Jedes ausgefüllte öffentliche Feld und
ein gespeichertes Profilbild werden bei aktivem Profil angezeigt, leere Felder nicht. Name/Ort sind eigene optionale öffentliche Textfelder, letzte gemeldete
Völkerzahl optional als validierte Auswahl. Bestehende freigegebene Werte bleiben erhalten, verborgene alte Bilder werden nicht automatisch publiziert und bei
nächster Speicherung ohne erneuten Upload entfernt. Form in Sichtbarkeit, Profil, Kontakt/Angebot, Bild gruppieren.

#86: gemeinsame gestaltete Profilkarte für öffentliche Liste, Detailansicht und private Vorschau; größere Bildfläche ohne Beschnitt, lokale SVG-Piktogramme,
beschriftete responsive Felder in Theme-Farben. Profilformular mit gruppierten, bebilderten Legenden. Keine neuen Abhängigkeiten, zusätzlichen Datenbankabfragen
oder Freigaben.

Beitragsverwaltung #93: kompakte Jahresübersicht mit Stichtag, Fälligkeit, Nachmeldefrist, Entwurfs-/Freigabestatus; Quellen/Beschluss und Freigabe-Prüfpunkte
einklappbar. Beitragsmatrix mit Beitragsarten als Zeilen und dynamischen vorhandenen Mitgliedschaftstypen als Spalten; Euro-Felder direkt editierbar, optionale
Beiträge je Typ per Checkbox, leer != null EUR. Pflichtbeträge zuerst, horizontal scrollbare gemeinsame Tabelle, ein Speichervorgang pro begrenzter Matrixseite.
Keine separate Verbandsgruppenverwaltung.

Auftraggeberpräzisierung 16.12.2026 (#89, ergänzt 2026-12-22 um rückwirkende Datumswahl): Kontextlink „Regeln bearbeiten“, vorausgefülltes Gültigkeitsdatum
heute, Speichern/Abbrechen ohne vorgeschaltete Vorschau. Für historische Zeiträume ist auch ein vergangenes Gültigkeitsdatum zulässig, sofern keine bestehende
freigegebene Regel überschnitten wird. Keine Entwurfs-/Freigabe-Schaltflächen, keine Freigabe-Arbeitsliste und keine Dashboard-Aufgabe. Bereits geplante
Versionen werden angezeigt, eine mögliche automatische Zeitbegrenzung sofortiger Änderungen vor dem Speichern erklärt. Historische nicht wirksame Entwürfe nur
in der Historie; Status und deutsche Audit-Deltas bleiben verständlich. Bei gewöhnlichen berechtigten Verwaltungsänderungen künftig Direkt-Speicherung,
zusätzliche Freigabe nur bei belegter fachlicher Anforderung; keine pauschale Entfernung anderer Modul-/Sicherheitsgates.

#93 Beitragsvorschau (Auftraggeber 16.12.2026): automatische Neuberechnung bei Änderungen von Typ, Völkerzahl, Annahme und Zusatzoptionen. Lokales progressives
JavaScript (350 ms Entprellung, alte Requests abbrechen und verspätete Ergebnisse verwerfen), native Berechnen-Schaltfläche und vollständige POST-Ansicht als
Fallback. Ein serverseitiger Berechnungspfad mit unveränderten Rechten/CSRF; Ergebnisfragment ohne Portal-Navigation. Alte Beträge während Eingabe/Fehler nicht
weiter anzeigen. Je-Volk- und kombinierte Tarife mit tatsächlicher Mengen-/Einzelpreisformel, explizite Null von fehlender Völkerzahl unterscheiden. Keine
Datenänderung.

#93 Beitragsrechner (Auftraggeber 16.12.2026): kompakte Eingabezeile, direkt darunter hervorgehobene Jahressumme und nebeneinander feste Pflichtpositionen /
tatsächlich verfügbare freiwillige Versicherungen mit Betrag, Rechenweg bzw. Tarifbasis. Mobil untereinander. Pflichtpositionen ohne Auswahlfeld. Freiwillige
Optionen standardmäßig aus, je Optionsgruppe höchstens eine Auswahl (Browserkomfort, serverseitige Prüfung bleibt). Typwechsel setzt bisherige Auswahl und
Simulationsannahme zurück; nur bei fehlender wirksamer Befreiungsregel wird die ausdrücklich als Simulation bezeichnete Annahme eingeblendet. Keine Annahme bei
bekannter Typregel; kein Überschreiben des Regelstands. Dieselbe serverseitige Berechnung für regulären POST und Live-Fragment; ohne JS neuer POST zur Anzeige
der passenden Optionen. Während Aktualisierung keine veralteten Beträge anzeigen. Keine Datenänderung.

#89: Separate Archivansicht für dauerhaft archivierte Typen über den gemeinsamen kompakten Ansichtsfilter; Suche, Pagination, Trefferzahl, Zurücksetzen und
Live-Listen-Fallback bleiben erhalten. Status-Piktogramme, Leerzustand und gesperrte Aktionen verwenden gemeinsame Komponenten. Archivieren mit Archiv-Icon,
ausdrücklicher Bestätigung und verständlichem Sperrgrund. Archivdetail schreibgeschützt, Historie sichtbar. Gemeinsame Filterfelder mit Piktogramm reservieren
Icon-Abstand auch außerhalb der Mitgliederliste; Kopieraktionen in historischen Tarifdetails verwenden dasselbe Icon wie im aktuellen Tarif.

#46 Benachrichtigungen unter Mein Konto: eigener Navigationspunkt „Benachrichtigungen“ (`/konto/benachrichtigungen/`); Pflichtmitteilungen werden verständlich
als nicht abbestellbar erklärt (einschließlich Rundschreiben nach #48), optionale Kategorien `Termine` und `News` als standardmäßig aktivierte, im Konto
abbestellbare Checkboxen mit zugänglichen Beschreibungen angeboten. Die frühere Option „Rundschreiben“ ist mit #48 entfernt. Aktuelle Einstellungen,
Revisionsstand, Speichern-Fehler/Schließung und die letzten Änderungen sind sichtbar; keine öffentliche Abmelderoute. Mobile/360px, Tastatur und Fehlermeldungen
nutzen die gemeinsamen Portal-Komponenten.

#48 Rundschreiben unter Vereinsverwaltung: eigener Navigationspunkt „Rundschreiben“ (`/verwaltung/rundschreiben/`) nur bei globalem Inhalteleserecht; Liste mit
Suche/Statusfilter (Entwurf/Bestätigt/Mit Versandproblemen)/Pagination, Detail mit aggregiertem Versandstatus, Ausschlussgründen und paginierter Historie;
gespeicherter Snapshot-Inhalt wird im Detail nur nach bestandener Frisch-Integritätsprüfung dargestellt, sonst mit verständlichem Fehlerzustand; die Liste nutzt
persistierte Worker-Prüfergebnisse für Fehlerstatus/Issue-Filter ohne Vollhistorie-Prüfung pro Aufruf und zeigt für bestätigte Dispatches keine Rollennamen (nur
Modus/Anzahl und generischen bzw. Fehlerstatus); bestätigte Rollennamen erscheinen nur im frisch geprüften Detail, Entwürfe zeigen ihre aktuellen Rollennamen.

Entwurf nutzt gemeinsame Formular-, Tabellen-, Status- und Editor-Komponenten; der geteilte Rich-Text-Editor läuft im E-Mail-Modus ohne
Bild-Upload/Bildwerkzeuge (keine Medienpfade, ausgeblendete Bildpanels) und mit öffentlicher Linkzielsuche sowie initialen Linkwarnungen; große Rich-Entwürfe
bleiben bearbeitbar, auch wenn ihre nur anzeigbare Textfassung das Fallback-Limit überschreitet.

Empfängerwahl „Alle aktiven Mitglieder mit E-Mail-Adresse“ oder aktive, nicht archivierte Rollen (ODER, dedupliziert) mit verständlicher Erklärung; Vorschau
zeigt HTML-Inhalt, sichtbare Plain-Text-Alternative, Empfängerzahl je Rolle/Gesamt und aggregierte Ausschlussgründe, aber niemals Namen/Adressen oder offene
Empfängerlisten.

Ausdrückliche Bestätigung mit Hinweis auf unveränderlichen Snapshot/Sofortversand, keine Zustellgarantie und kein Zeitversand; verständliche Rechte-,
Transport-, Restore-, Rollen-, Linkänderungs- und Leerzustände (alte Vorschauen nach Änderung/Restore werden abgelehnt); 360px, Tastatur, eindeutige IDs und
gemeinsame Meldungskomponenten.

#88 Gerätewart-Übersicht `/verwaltung/geraete/`: kompakte Kennzahlen mit lokalen Piktogrammen und Klartext (verfügbar, reserviert, verliehen, überfällig,
Wartung/defekt, ausgemustert), kombinierte Suche-/Statusfilterleiste, paginierte Gerätetabelle mit Wartungsgrund/-zustand und paginierte bevorstehende Rückgaben
mit `mailto:`/`tel:`-Entwurfslinks nur bei Mitglieds-Scope. Alle Aktionen und Links (Exportformulare, Einstellungen, Details) nur bei Berechtigung; Exporte sind
CSRF-geschützte POST-Formulare (GET bleibt lesend) und übernehmen die aktuelle Such-/Statusauswahl. Fehlende Belegungssicht wird als eigener Status „Belegung
nicht sichtbar“ statt „verfügbar“ angezeigt; die Rückgabenliste weist fehlenden Mitglieds-Scope aus. Keine doppelten Formular-IDs; bestehende
Tabellen-/Status-/Leerzustands-/Pagination-Komponenten und mobile Karten-/Scrollmuster wiederverwenden.

## Sammelbestellungen (#53–#55/#57)

Mitgliederbereich: „Sammelbestellungen“ mit offenen Kampagnen, „Meine Bestellungen“ und eigenem Bestelldetail; Teilnahmeberechtigung wird verständlich erklärt,
ohne fremde Bestellungen oder Mitgliederdaten offenzulegen.

Kampagnendetail nutzt den gemeinsamen Warenkorb als Mehrartikelformular mit Produktzeile, Einzelpreis, Mengenhinweis und serverseitiger Live-Vorschau (JSON über
denselben POST-Fachpfad, 350 ms Entprellung, Abbruch veralteter Anfragen, keine Preis-/Mengenberechnung in JavaScript, normaler POST als No-JS-Fallback).

Fixpreis zeigt verbindliche Folgen vor Abschluss; variable Kampagnen erklären die unverbindliche Reservierung und die spätere ausdrückliche Bestätigung mit Endpreisvorschau.

Bei bestehender aktiver Bestellung einer Kampagne zeigt der Mitgliederbereich statt „Ansehen und bestellen“ die bestehende Bestellung mit „Bestellung ändern“
bzw. „Reservierung ändern“ (oder „Bestellung ansehen“, wenn nicht änderbar) und verhindert eine weitere Bestellung über das Kampagnenformular; eigene
unbestätigte Reservierungen können nur in der offenen Bestellphase innerhalb der Frist geändert oder mit Bestätigung storniert werden; eigene bestätigte
Fixpreis-Bestellungen können innerhalb der offenen Frist bis vor Beginn der Abholung ebenfalls geändert werden (Forderung wird über das Ledger angepasst;
bereits zugeordnete Zahlungen blockieren eine Verringerung fail-closed); nach Bestellschluss erfolgt Korrektur/Storno durch die Verwaltung mit Grund/Audit.

Bestätigte Bestellungen zeigen unveränderliche Positionen, Zahlungs-/Fälligkeitsstatus und Abholstatus getrennt; Snapshot-Wortlaut nur bei bestätigten
Bestellungen, Forderungsreferenz nur bei vorhandener Forderung und Preisfeststellung nur bei variablen Kampagnen.

Nicht teilnahmeberechtigte aktive Mitglieder sehen keine Kampagnentitel/-produkte/-preise, aber ihre eigenen Bestell-Snapshots (auch
Board-/Offline-Bestellungen) ohne fremde oder weitere Kampagneninhalte.

Verwaltung: kompakte Übersicht mit Kennzahlen und Handlungsbedarf (Bestellschluss/Preisfeststellung), Katalogpflege, paginierte Kampagnen-/Bestelllisten mit
Suche/Filter/Zurücksetzen, Verlaufsseiten mit gemeinsamer Audit-Komponente, Offline-Erfassung in drei klaren Schritten (Kampagne → Mitglied → Warenkorb) und
Mengenauswertung mit B05-Hinweis sowie formelgeschütztem CSV-POST-Export.

Status/Piktogramme/Farben, Formulare, Tabellen, Pagination, Leer-/Fehlerzustände und Meldungen ausschließlich über gemeinsame Komponenten; keine doppelten
Formular-IDs, semantische Labels, Tastatur-/360px-taugliche Tabellen; Browserabnahme (Desktop/360px/Tastatur/Live-Vorschau/Fehlerzustände) bleibt offen.

## Bestellabwicklung (#64/#65)
Vereinsverwaltung → Bestellabwicklung (`/verwaltung/bestellungen/abwicklung/`) nutzt das gemeinsame Portal-Layout, Tabellen, Filter, Statuskomponenten, Formulare, Pagination und Leerzustände.

Lieferantenbestellungen zeigen Kampagne/Lieferant/Version und Soll/Ist/Offen/Überlieferung je Position mit B05-Hinweis; Wareneingangs-, Korrektur- und
Bestellmengen-Korrekturformulare sind getrennte native CSRF-Formulare mit eindeutigen IDs, deutschen Labels und Bestätigung, keine stillen Snapshot-Edits.

Druckansicht ist schreibgeschützt und ohne Aktionen; Export ist ein CSRF-POST-Button mit Fehlermeldung.

Bestelldetails (Verwaltung und Mitgliederportal) zeigen Abholstatus, abgeholte/offene Teilmengen und Überabholung nachvollziehbar; das Mitgliederportal zeigt
nur eigene Bestelldaten und keine fremden Mitglieder.

Die Abholmitteilungen sind als scopegebundener Portal-Task `fulfillment-notices` in der Aufgabenliste und im Navigationszähler sichtbar (keine Doppelzählung,
keine separate Dashboard-Dopplung); die Abholmitteilungsliste unterscheidet „Mailversand unklar“ von „Mail nicht zugestellt“ und dokumentiert manuelle
Mitteilungen mit Nachweis/Bestätigung.

Bestelldetails zeigen autorisierte Akteursnamen ohne fremde Namensoffenlegung, bei stornierten Bestellungen keine irreführenden offenen/abgeholten Restmengen
und die Abholbeleg-Historie unabhängig von verfügbaren Abholaktionen.

Nach dokumentierter (Teil-)Abholung wird das Stornoformular durch einen klaren Sperrhinweis ersetzt; Legacy-Abholungen vor #65 zeigen „Abholung vor #65
dokumentiert“ samt übernommener Mengen; Mitglieder-Historien blenden interne Bestellwart-Nachweise aus.

Native Details/Formulare, Tastaturbedienung, sichtbarer Fokus, 360-px-Darstellung und gemeinsame Komponenten sind Pflicht; GET bleibt lesend, keine SPA/neuen Designbibliotheken oder externen CDNs.

Browser-/Tastatur-/Zoom-Abnahme bleibt offen (Parent).

## Manuelle Kasse, Kassierer-Dashboard und Finanzexport (#66/#66-cash/#67)

Finanzen erhält drei ergänzende Ansichten im bestehenden Portaldesign: `Kasse / Kassenbuch` (Kontenübersicht, Kontodetail mit laufendem
Saldo/Belegen/Abgleichen/Änderungsprotokoll, Beleg-/Storno-/Korrektur-/Umbuchungs-/Abgleich-/Abschlussformulare, druckbarer Jahresbericht §14),
`Kassierer-Dashboard` (getrennte Kennzahlenkarten und Tabellen für Ledger und Kasse, Verbandsverbindlichkeiten, Dubletten/Quarantäne, Abweichungen; keine
Einzelmitglieds-/Spenderdaten) und `Finanzexport` (kompaktes Filterformular mit CSRF-POST, klare Limit-/Format-/Abgrenzungshinweise).

Gemeinsame Portal-Komponenten (`portal-metrics`, `portal-table-card`, `portal-table`, `portal-form-fields`/`form_fields` inkl. Hidden-Feldern,
`portal_pagination`, `status_inline`, `empty_state`, lokale SVG-Icons), deutsche Beschriftungen, semantisches HTML, Tastaturfokus, 360-px-Umbrüche und keine
doppelten Formular-IDs werden verwendet.

Das Änderungsprotokoll zeigt deutsche Aktionslabels und Feld-Deltas; Geldbeträge erscheinen als Euro statt roher Cent-Werte; unbekannte Summen (z. B. >100
Konten, >100 Verbandsempfänger oder fehlende Verbandsdaten) werden klar als „unbekannt“ statt 0 ausgewiesen.

Der Jahresbericht zeigt Ledger-Zuordnungen in eigenen Spalten/Summen inklusive unterjähriger Eröffnungsbestände.

Abschlussformulare erklären die Bindung an Vorschau-Token/Endbestand, Wiedereröffnungen an das aktuelle Abschlussereignis; stale Bestätigungen zeigen eine frische Vorschau.

Historische, durch rückdatierte Buchungen überholte Abgleiche werden als „überholt“ statt als gültige Differenz dargestellt; Abschlussabweichungen als „Abweichung“.

Quarantänebeträge werden je Währung getrennt gezeigt und bei Mischwährung nicht addiert.

Die Export-UI stellt klar, dass strukturierte PII/Bankdaten ausgeschlossen und UUID-Kennungen durch stabile Pseudonyme ersetzt sind, Freitext aber PII enthalten kann.

GET-Ansichten bleiben lesend; Schreibvorgänge sind native CSRF-Formulare mit verständlichen Fehler-/Erfolgszuständen.

Kein neuer Navigationseintrag oder Task-Adapter (bestehende Finanzen-Navigation deckt Kassenrouten ab; keine Doppelzählung mit Zahlungserinnerungen).

Keine zusätzliche Browser-/Lastabnahme behauptet.
