# Finanzintegrität, Zustandssequenzen, Parallelität und Jahresablauf (#182)

Stand: 2026-12-21 auf Branch `feature/182-finance-integrity-close` (Basis `origin/main` 45a990b,
Commit `a6903ca`).
Dieser Stand ist ein synthetischer Entwicklungs- und Testnachweis. Keine Produktions-,
Zahlungs-, Bank-, PayPal- oder Anbieterfreigabe; G3/G4 und #68 bleiben fachlich
und freigabeseitig offen. B01–B08 sind durch die Auftraggeberfestlegungen vom 26.12.2026
fachlich geklärt; B03/B04/B05/B06/B07 und die B08-Portal-Mitgliederübersicht sind am 26.12.2026 umgesetzt, B08-Löschung #71 und formale Prüfungen bleiben offen; B09 ist derzeit nicht softwarerelevant
(bestehende manuelle Kassen-/Bankfunktionen unverändert). #182 ist nicht allein durch diese Implementierung abgeschlossen.
FIN-11 bleibt als bekannte offene fachliche Grenze bestehen und wird nicht als behoben
behauptet.

## 1. Read-only-Integritätsprüfung

### Umfang und Grenzen

- Neues Modul `src/payments/finance_integrity.py` und Management-Command
  `audit_finance_integrity`. Der bestehende Befehl `audit_payment_ledger` und die zehn
  Ledger-Fehlerklassen in `payments.integrity` bleiben unverändert nutzbar.
- Der Scanner schreibt und repariert nichts. Der Command setzt in einer
  `transaction.atomic(durable=True)`-Transaktion `REPEATABLE READ READ ONLY`, bevor
  gelesen wird. Ausgabe ist deterministisches JSON mit `ok` und `findings`; je Code
  exakte Trefferzahl und höchstens 25 stabile, synthetische Kennungen. Es werden keine
  Namen, Anmerkungen, Referenzen, Freitextfelder oder Bankdaten ausgegeben.
- Exit-Code ungleich null bei jedem Befund; keine automatische Dashboard-Abfrage und
  keine automatische Folgeaktion. Betreiberdiagnose für autorisierte Umgebungen.
- Aufruf im lokalen synthetischen Stack (nur lesend):
  `docker compose exec -T app python src/manage.py audit_finance_integrity`.
- Query-Verhalten: feste Abfragenzahl unabhängig von der Zeilenzahl (Streaming mit
  `iterator(chunk_size=500)` bzw. SQL-Aggregate; keine fachliche Lese-/Schreibschleife
  mit N+1), begrenzte Beispielausgabe. Die Nachweis-/Snapshotschleifen speichern nur
  begrenzte Zähler/Samples sowie Aggregatkarten je Jahr/Empfänger, keine
  Nachweis-ID-Listen aller Zeilen. Die deterministischen Wachstumstests sitzen in
  `test_finance_integrity.py::test_scan_queries_do_not_grow_with_valid_rows` und
  `test_scan_queries_do_not_grow_with_annual_and_association_rows` (auch für
  Jahres-/Verbandszeilen); die 25er-Begrenzung in `test_sample_ids_are_bounded_to_25`
  und `test_annual_and_association_sample_ids_are_bounded`.

### Query-/Ressourcenverhalten und lokale Messung

- Optimierung „multipliziertes Basis-JSON“: `_scan_adjustments` las zuvor für jede
  `AssociationEvidenceAdjustment`-Zeile über den Join die vollständige
  `AssociationEvidence.snapshot`-JSON mit. Jetzt wird jeder Snapshot einmal je Nachweis
  geladen/validiert und nur leichte Metadaten (Jahr, Art, Empfänger,
  Verbindlichkeitsempfänger, Datum, Basisbetrag) für die Streaming-Gruppierung der
  Nachträge gehalten; die Adjustment-Abfrage liest nur `pk`, `evidence_id`,
  `amount_delta_cents`, `occurred_on`. Der unabhängige DB-Ist-Pass liest die
  Abführungen und Nachträge stattdessen per eigenständiger SQL-Aggregation
  (`REMITTED_ROWS_SQL`) mit einer eigenen Window-Fensterprüfung für die
  Nachtrags-Chronologie und -Salden.
- „Wiederholte historische Bereichssummen“: Abschluss- und Abgleichssummen bleiben
  SQL-Seitig korrelierte, indexgestützte Summen über `cashbook_cashentry`
  (`account, booking_date, id` bzw. `account, as_of_date, id`); auf dem gemessenen
  synthetischen Bestand blieben Laufzeit und feste Queryzahl im Budget, daher keine
  spekulative Index-/Schemaänderung und keine neue Migration.
- „Aggregatkarten“: Jahres-/Empfänger-Karten sind auf vorhandene Empfänger/Jahre
  begrenzt; `_annual_adjustment_totals` enthält nur Forderungen mit
  `annual-fee`/`annual-correction`-Anpassungen, nicht alle Forderungen. Die
  Scanner-Allokationen blieben in der lokalen Messung klein (siehe Messwerte unten).
- Lokale Messung mit dem opt-in Benchmark
  `tests/integration/website_cms/test_finance_integrity_benchmark.py`
  (`IMKERVEREIN_BENCHMARK=1`, isolierte PostgreSQL-Testinstanz, Django-Testclient,
  keine Container-Speichergrenze): **1.200 Mitglieder**, 3 Meldejahre, **3.600
  Abrechnungen/Forderungen**, 360 Korrekturen mit Adjustment, 1.200 Zahlungen/
  Zuordnungen, 60 Rückbuchungen/Freigaben, 1.200 Kassenbelege, 12 Abschlüsse,
  20 Abgleiche, 372 Nachweise und 1.440 Nachweis-Nachträge. Gemessen wurden im
  `make benchmark`-Lauf **40 Queries** für `finance_integrity.scan()`, **43 Queries**
  inklusive Transaktions-/Isolations-Setup für `audit_finance_integrity`, median
  **587,74 ms** (drei Läufe: 585,04/596,79/587,74 ms; Command 569,69 ms),
  `tracemalloc`-Peak des Scans **1.879,12 KiB**, Prozess-Peak-RSS des gesamten
  Testprozesses inklusive Django/Fixtures **195.904 KiB**. Die SQL-Ist-Gegenprobe
  wurde nach einer Planprüfung mit materialisierten CTEs und einer gemeinsamen
  gruppierten Nachtragsauswertung versehen, damit die unabhängige Validierung nicht
  quadratisch über viele Nachweise/Nachträge läuft. Diese lokale Entwicklungsmessung
  ist **keine** formale Pico-Abnahme und kein Nachweis für 1 vCPU/1 GiB,
  Host-Overhead, parallele Last, Browser oder Produktionsbetrieb.

### Ledger-Invarianten (alt bewahrt, additiv ergänzt)

Bestehend (`payments.integrity`, unverändert): Überrücknahme einer Zuordnung,
wirksame Fremdzuordnung, negatives Zahlungsguthaben, negative Restspende,
Überrückzahlung einer Zahlung, ungültiger Forderungssaldo (negativ, Überrücknahme,
Delta-Grenzen, Beträge in Cent), Fremd-Rückbuchungsfreigabe, überhöhte
Refund-Freigabe, kaputte Mitgliedskorrektur-Kette, falsches aktuelles Zahlungsmitglied.

Zusätzlich im vollständigen Scanner:

- `payment_balance_out_of_range`: freies Guthaben überschreitet Zahlungsbetrag oder
  Höchstbetrag (Cent-Grenze `10^12`).
- `nonmember_payment_credit`: Zahlung ohne Mitglied darf kein freies Guthaben tragen.
- `invalid_refund_release_source`: beidseitige Quellenprüfung: eine reservierte
  `refund:`-Quelle muss auf die passende Rückbuchung und Zuordnung zeigen
  (`source = refund:<refund_id>`, `reference = <allocation_id>`), und jede Freigabe mit
  gesetzter `refund_id` muss genau diese Quelle/Referenz tragen; fehlende oder
  widersprüchliche Zuordnungen sind ein Befund.
- `invalid_member_correction`: Mitgliedskorrekturen nur für manuelle Zahlungen ohne
  Spendenanteil.

Damit gelten die Erhaltungssätze je Zahlung (`wirksame Zuordnungen + freies Guthaben +
verbleibende Spende + Rückbuchungen = Zahlungsbetrag`) und je Forderung
(`Grundbetrag + Deltas = wirksame Zuordnungen + offen`) ohne negative Restbeträge,
Übermaxima, Doppelzählung oder unzulässige Fremdketten. Alle Beträge werden als
ganzzahlige Cent geführt und geprüft.

### Kassen-Invarianten

- `cashbook_transfer_invalid`: jede Umbuchung hat genau zwei passende Beine
  (Abgang Quellkonto, Zugang Zielkonto, gleicher Betrag/Tag/Kategorie); Stornos sind
  vollständige Gegen-Umbuchungen mit passendem Ursprung.
- `cashbook_transfer_unbalanced`: Summe der Transfer-Eingänge gleich Summe der
  Transfer-Ausgänge (neutral im Gesamtbestand).
- `cashbook_entry_date_invalid`: keine Buchung vor Kontoeröffnung oder in der Zukunft.
- `cashbook_chronology_invalid`: je Konto/Tag kanonische Reihenfolge, Zwischen- und
  Endbestand niemals negativ und nie über `10^12` Cent; bestätigt die Periodenbrücke
  Anfang + Einnahmen − Ausgaben ± Transfers = Ende.
- `cashbook_period_chain_invalid`: chronologische Ereignis-Zustandsmaschine je Konto
  über alle Jahre in der Reihenfolge `(created_at, id)` (Zeit mit deterministischem
  Tie-Break). Unmittelbar vor jedem `close`/`reopen` wird der aktuelle Zustand
  geprüft: Abschluss nur aus offenem Zustand, Wiedereröffnung nur aus geschlossenem
  Zustand mit Verweis auf den aktuellen Abschluss, Jahr nicht vor Kontoeröffnung oder
  in der Zukunft, und keine Wiedereröffnung eines Jahres, solange ein späteres Jahr
  zu diesem Zeitpunkt abgeschlossen ist. Damit ist `close 2025 → reopen 2025 →
  close 2026` gültig, während `close 2025 → close 2026 → reopen 2025` als Fehler
  bestehen bleibt, auch wenn 2026 danach ebenfalls wiedereröffnet wird.
- `cashbook_period_close_invalid`: gespeicherter Abschlussbestand entspricht dem
  Bestand zum Abschlusszeitpunkt (einschließlich Zeitstempel-Snapshot).
- `cashbook_closed_period_late_entry`: keine Buchung in einer zum Buchungszeitpunkt
  aktiven gesperrten Periode (auch nicht in frühere Jahre bei späterem Abschluss).
- `cashbook_reconciliation_invalid`: Soll/Ist-Differenz konsistent, Stichtag gültig und
  gespeicherter Buchbestand entspricht dem Stand bei Erfassung; spätere rückdatierte
  Buchungen bleiben als „überholt“ sichtbar und werden nicht still korrigiert.
- `cashbook_ledger_link_invalid` / `cashbook_ledger_entry_unlinked`:
  `CashLedgerLink` eindeutig (höchstens eine aktive Verknüpfung je Payment/Refund),
  richtungs-, betrags- und bezugskonform; aktive Verknüpfung nicht neben Storno;
  Freigabe nur durch exaktes Storno; jeder Ledger-Beleg genau eine passende Verknüpfung.
  Eine Neuzuordnung darf nicht vor dem Buchungsdatum des früheren Stornos liegen
  (Chronologie gegen zeitlich frühere freigegebene Verknüpfungen je Payment/Refund).
- `cashbook_reversal_invalid`: Storno- und Korrekturbelege verweisen auf passende
  Originale, Beträge/Richtungen/Konten stimmen, Storno nicht vor Original, keine
  Stornos von Transfers/Stornos, Korrekturen nur für sonstige Einnahmen/Ausgaben;
  Ersatzbelege werden paarig gegen das Original geprüft (gleiches Konto, gleicher
  Betrag, entgegengesetzte Richtung, gleiches Buchungsdatum, Kategorie `income`/
  `expense` und gleicher Grund; Storno nicht vor Original).
- `cashbook_invalid_state`: unbekannte Arten/Richtungen/Kategorien, ungültige Beträge,
  Kontoeröffnung in der Zukunft oder Periodenzustände werden fail-closed als Befund
  gemeldet, nicht repariert.

### Jahres-, Korrektur- und Verbandsinvarianten

- `invalid_assessment_snapshot`, `assessment_total_mismatch`,
  `assessment_receivable_mismatch`: `AnnualAssessment.lines` muss eine Liste von
  Objekten mit dem echten Snapshot-Schema sein (Pflichtschlüssel `item`, `label`,
  `recipient`, `basis`, `amount_cents`, `required`, `annual_cents`, `per_colony_cents`,
  `colony_count`; optionale Schlüssel `rate`, `membership_type_id`,
  `membership_type_name`, `district_rebate_cents`; keine unbekannten Schlüssel).
  Typen, Nichtleere, Basiswerte, Hashbarkeit-sichere Prüfung (kein `in`-Test auf
  unhashbaren JSON-Werten), ganzzahlige Cent-Grenzen (`0`–`10^12`, Tarifwerte bis
  `10^9`, Rückvergütung bis `10^9`) und `required` als echtes Boolean werden
  fail-closed geprüft; ein `dict`/`list` als `item` oder fehlende Felder führen zu
  `invalid_assessment_snapshot` statt zu einem Laufzeitfehler. Zusätzlich wird die
  Positionsformel aus den historischen Snapshot-Tarifwerten und der Berechnungsbasis
  geprüft (`annual`: `annual_cents`, kein `per_colony_cents`; `per_colony`:
  `per_colony_cents * colony_count`; `both`: Summe; `per_colony=0`-Sonderfall), sodass
  z. B. `basis="annual", annual_cents=null, amount_cents=100` oder eine numerisch
  falsche Position bei gleicher Gesamtsumme `invalid_assessment_snapshot` erzeugt.
  `amount_cents` muss der Positionssumme entsprechen; 0 EUR hat keine Forderung,
  positive Beträge haben eine Forderung mit passendem Betrag und Mitglied. Die
  Völkerrevision muss Mitglied und Meldejahr der Abrechnung binden (fremde
  Revision/Mitglied/Jahr wird erkannt). Ungültige effektive Snapshots erzeugen
  zusätzlich `association_projection_invalid` und werden von der DB-Soll-Aggregation
  ausgenommen.
- `invalid_correction_snapshot`, `correction_total_mismatch`,
  `correction_chain_mismatch`, `correction_receivable_mismatch`,
  `correction_adjustment_mismatch`: dieselbe positionsgenaue, fail-closed
  Snapshot-/Formelprüfung gilt für `AnnualCorrection.lines`; Korrekturpositionen
  summieren sich zum Korrekturbetrag; `previous_cents` bildet die Kette aus Basis und
  Vorkorrekturen ab; `previous_cents + delta_cents = amount_cents`; positive
  Nachforderung ohne Vorforderung legt eine eigene Forderung mit passendem Empfänger,
  Betrag, Quelle `annual-correction` und Referenz `assessment_id:revision_id` an;
  bestehende Forderungen erhalten ein verknüpftes `ReceivableAdjustment` mit gleichem
  Delta, Empfänger, Referenz, Grund und Akteur; 0-Cent-Prüfnachweise tragen kein
  Adjustment. Forderungen der Quellen `annual-fee`/`annual-correction` müssen eine
  passende Referenz/Basisquelle tragen; verwaiste `annual-fee`-/`annual-correction`-
  Forderungen, verwaiste oder unerwartete Adjustments sowie Adjustments mit fremder
  Quelle/Referenz werden in beiden Richtungen erkannt. Der effektive Forderungsbetrag
  (`Grundbetrag + Adjustments`) wird gegen die letzte Abrechnungs-/Korrekturfassung
  und die Mitgliedsbindung verglichen; Korrekturen und Adjustments mit fremder
  Revision (Mitglied/Jahr) sind ein Befund.
- `association_evidence_invalid`: Nachweisart, Betrag (nur Abführung/Rechnung positiv
  bis `10^12`, Meldung ohne Geldbetrag), nichtleerer Empfänger, Typ des
  Verbindlichkeitsempfängers, Cent-Grenze und `AssociationEvidence.snapshot` werden
  geprüft. Der Snapshot muss exakt die Schlüssel `members`, `colonies`,
  `missing_counts`, `groups` tragen; `groups` ist eine Liste von Gruppen mit exakt
  `recipient`, `cents`, `total`, `items`, positiven/nichtnegativen Cent-Grenzen und
  nichtleeren Texten; jede Gruppe muss eine Liste von Items mit exakt `label`,
  `amount`, `members`, `colonies`, `total` tragen, deren `amount`-Summe `cents`
  entspricht. Das Item-Feld `key` ist optional: sowohl das Alt-Schema ohne
  `items[].key` (durch Migration `fees.0025` unverändert erhalten) als auch das
  Neu-Schema mit `key` sind gültig; alle übrigen Item-Felder sind Pflicht, unbekannte
  Felder bleiben fail-closed. `missing_counts` darf `members` nicht überschreiten,
  `members=0` erlaubt keine Gruppen. Zukunftsdatierte Nachweise sowie fehlende,
  zusätzliche, falsch typisierte oder inkonsistente Snapshot-Inhalte (z. B.
  `{"groups": "broken"}`) sind fail-closed ein Befund. Ein ungültiger Nachweis erzeugt
  nur dieses eine Finding; seine Nachträge werden übersprungen und der Nachweis
  fließt weder in die Ist- noch in die DB-Vergleichssumme ein. `sample_ids` enthalten
  ausschließlich interne Datensatz-IDs bzw. synthetische Hash-/Jahr-Kennungen, nie
  Empfänger- oder Freitextwerte. Sehr lange JSON-Zahlen (z. B. 5000-stellige
  `amount`-Tokens) werden über eine begrenzte Token-Länge im JSON-Parser abgefangen,
  bevor Python eine Ganzzahl daraus erzeugt; sie lösen `association_evidence_invalid`
  statt eines Scan-Abbruchs aus.
- `association_evidence_adjustment_invalid`: Chronologie je Nachweis wird als
  Streaming-Gruppe je Nachweis geprüft (Basisereignis und nach Datum/PK geordnete
  Nachträge chronologisch, keine rückdatierten oder zukunftsdatierte Korrekturen,
  Zwischen-/Endsaldo nicht negativ und nie über `10^12` Cent, keine Korrekturen an
  Meldungen). Ein ungültiger Nachweis erzeugt keinen zusätzlichen Adjustment-Befund;
  ein ungültiger Nachtrag führt zum Adjustment-Befund und nimmt den Nachweis aus der
  DB-Ist-Vergleichssumme.
- `association_liability_invalid` / `association_projection_invalid`: Der Scanner
  berechnet Soll unabhängig aus den effektiven, schema-validierten
  Positionssnapshots (Basis oder letzte Korrektur, ohne `LOCAL_CLUB`) je normalisiertem
  Empfänger und Ist in einem unabhängigen Pass ausschließlich aus gültigen
  Abführungsnachweisen plus chronologisch gültigen Nachträgen. Empfängeridentität
  nutzt dieselbe Normalisierung und Präzedenz wie
  `fees.association_views._recipient_lookup` (zuerst normalisierte Namen, danach
  Schlüssel-Fallback). Verglichen werden Soll, Ist, Offen und Überzahlt je Empfänger
  als getrennte Breakdowns aus Python- und DB-Quelldaten, nicht nur als
  Jahressummen; ein Vertauschen zweier Empfänger bei gleicher Gesamtsumme ist ein
  Befund, Offen/Überzahlt werden nicht tautologisch aus einer gemeinsamen Summe
  abgeleitet und eine Überzahlung verrechnet keine offene Position eines anderen
  Empfängers. Als Gegenprobe aggregiert der Scanner Soll zusätzlich per
  PostgreSQL-SQL direkt aus den effektiven JSON-Snapshots (nicht-lokale Positionen)
  und Ist per eigenständiger SQL-Aggregation (`REMITTED_ROWS_SQL`) über
  Abführungsnachweise und Nachträge. Die SQL-Ist-Gegenprobe prüft die
  Nachtrags-Chronologie/-Salden unabhängig per Window-Funktion und summiert erst
  danach; sie verwendet nicht die gemeinsame Python-Nachtragsberechnung. Beim
  Jahresvergleich ohne Soll-Seite (`skip_billed`) werden nur echte im Ist
  tatsächlich vorhandene Empfänger/Belege verglichen, keine reinen Soll-Empfänger
  mit künstlicher Null-Abführung, sodass ein beschädigter Soll-Snapshot ohne
  Abführung keinen falschen `association_liability_invalid`-Befund erzeugt.
  Negativtests decken die Mutation „gemeinsame Nachtragslogik auslassen“ (100
  Abführung + 25 Nachtrag bleibt einseitig 100) sowie den Empfängertausch mit
  Nachträgen ab; beide erzeugen `association_liability_invalid`. Beim Ausschluss
  eines Nachweises mit ungültigem Nachtrag bleiben gültige Ist-Salden anderer
  Nachweise desselben Empfängers erhalten, auch wenn sie exakt 0 Cent betragen;
  Python- und SQL-Pfad führen dieselbe Ist-Menge und Zero-Saldo-Erhaltung. Ein
  PostgreSQL-Negativtest mit gültiger Abführung 100 − 100 = 0 plus zweitem Nachweis
  desselben Empfängers mit Zukunftsnachtrag erwartet nur den Nachtragsbefund und
  keinen `association_liability_invalid`-Alarm.
- SQL-Schutz und Ausschlussgrenzen: Die JSON-Soll-Aggregation prüft vor jedem Cast
  `jsonb_typeof` (`lines` Array, `line`-Objekt, `item`/`amount_cents` Zahl,
  `recipient` String), Längen-Regexe (`item` 1–18 Ziffern, `amount_cents` 1–13
  Ziffern), `bigint`-Bereich `> 0` und `numeric`-Bereich `<= 10^12` in
  `MATERIALIZED`-CTEs. Beschädigte Zeilen/Positionen (z. B. `item=10^30` oder
  überlange Zahlen) lösen dadurch keinen PostgreSQL-`DataError` aus, sondern werden
  von der SQL-Summe ausgeschlossen und über die Python-Snapshotprüfung als Finding
  gemeldet. Beschädigte Nachweise werden zeilenweise aus der DB-Ist-Summe
  ausgeschlossen; gültige Nachweise desselben Jahres bleiben in der Gegenprobe.
  Nur die Soll-Seite eines Jahres mit ungültigen effektiven Snapshots wird vom
  Jahres-Soll-Vergleich ausgenommen (`skip_billed`), während die Ist-/Paid-Gegenprobe
  für gültige Nachweise dieses Jahres weiterläuft; die SQL-Abfrage selbst bleibt
  durch die Guards vor Cast-Abstürzen geschützt. Mitgliedszahlungen aus dem Ledger
  (`Payment`/`Allocation`/`Refund`) fließen nicht in den Verbands-Ist-Stand ein;
  beschädigte Snapshots/Nachweise sind ein eigener Befund.
- JSON-Lesepfade ohne Decode-Absturz: `AnnualAssessment.lines`,
  `AnnualCorrection.lines` (auch als `current_lines`-Subquery),
  `AssociationEvidence.snapshot` (Python- und DB-Pass) werden als PostgreSQL-Text
  (`CAST(... AS text)`) geladen und mit einer begrenzten `parse_int`/`parse_float`-
  Tokenlänge dekodiert, bevor Python eine beliebig lange JSON-Zahl in einen Integer
  umwandeln könnte. Ein 5000-stelliger Wert in Assessment-, Correction- oder
  Evidence-Snapshot liefert strukturierte Findings (`invalid_assessment_snapshot`,
  `invalid_correction_snapshot`, ggf. `association_projection_invalid`,
  `association_evidence_invalid`) und der Command gibt weiterhin gültiges JSON aus.
  Adjustment-Tabellen enthalten kein JSON-Feld; ihre Beträge sind Datenbankspalten.

## 2. Zustands-/Property-Sequenztests

Neues Modul `tests/integration/website_cms/test_finance_integrity_sequences.py`:

- Schnelle unabhängige Referenzmodell-Schleife mit dokumentierten Seeds
  `182001`, `182002`, `182003`, `182004`, `182005`, je 800 Sequenzen = **4.000
  Buchungssequenzen** mit 10–18 Operationen (gemessen **55.900 Operationen**:
  18.413 zulässig, 37.487 abgewiesen). Die Erwartungen sind als exakte Summen und je
  Operationstyp assertiert (nicht als Untergrenzen); die Erfolgsquoten werden als
  exakte `Fraction`-Werte geprüft:

  | Operation | Operationen | zulässig | abgewiesen |
  |---|---:|---:|---:|
  | `issue` | 6.958 | 4.427 | 2.531 |
  | `adjust` | 6.999 | 2.728 | 4.271 |
  | `payment` | 6.893 | 2.336 | 4.557 |
  | `allocate` | 6.969 | 1.000 | 5.969 |
  | `release` | 7.064 | 230 | 6.834 |
  | `refund` | 7.113 | 835 | 6.278 |
  | `replay` | 6.857 | 6.857 | 0 |
  | `wrong` | 7.047 | 0 | 7.047 |

  Abgedeckt sind Teilzahlung, Vorauszahlung, Guthaben, Spende, Zuordnung/Rücknahme,
  Nachforderung/Minderung, Erstattung, Wiederholung/Idempotenz, falsches Mitglied und
  Grenzbeträge (0/1/`MAX`/`MAX+1`, Bool/Float). Nach jeder Operation werden alle
  Erhaltungssätze, nichtnegative Restbeträge, Spenden-/Rückzahlungsgrenzen und
  Fremdzuordnungsverbote geprüft; abgewiesene Operationen lassen den Zustand
  nachweislich unverändert.
- PostgreSQL-gestützte Service-Sequenzen mit Seeds `182101`–`182105`, je 6 Sequenzen
  = **30 Sequenzen** mit 10–14 Operationen (gemessen **358 Operationen**: **112
  zulässig**, **197 echte Service-Ablehnungen**, **49 Vorab-Guard-Ablehnungen**; die
  echten Service-Ablehnungen sind mit 55,0 % die Mehrheit und werden getrennt von
  den Guards ausgewiesen). Exakte Werte je Seed `(Operationen/zulässig/Service-
  abgewiesen/Guard-abgewiesen)`: `182101` 71/24/34/13, `182102` 71/21/43/7, `182103`
  74/21/43/10, `182104` 68/17/41/10, `182105` 74/29/36/9. Zusätzlich werden
  Operationstyp-Summen und Erfolgsquoten exakt geprüft:

  | Operation | Operationen | zulässig | Service-abgewiesen | Guard-abgewiesen |
  |---|---:|---:|---:|---:|
  | `issue` | 44 | 25 | 19 | 0 |
  | `adjust` | 49 | 27 | 22 | 0 |
  | `payment` | 38 | 13 | 25 | 0 |
  | `allocate` | 45 | 10 | 35 | 0 |
  | `release` | 40 | 3 | 6 | 31 |
  | `refund` | 49 | 12 | 37 | 0 |
  | `replay` | 40 | 22 | 0 | 18 |
  | `wrong` | 53 | 0 | 53 | 0 |

  Guards (fehlende Zuordnung/Wiederholung) werden als `_Precondition` gezählt und
  lösen keinen Service-Aufruf aus; echte Service-Ablehnungen stammen aus
  `ValidationError` der Ledger-Services. Jede Sequenz läuft in einem Savepoint und
  wird danach zurückgerollt; der DB-Ausgangsfingerprint wird vor dem Savepoint und
  nach dem Rollback erneut verglichen, und es bleiben weder synthetische Testkonten
  noch Mitglieder der Sequenz zurück. Nach jeder Operation werden DB-Zustand und
  Formeln (Payment-/Receivable-/Allocation-/Release-/Refund-Identitäten, Salden,
  `member_totals`) gegen ein unabhängig aus den Operations-Eingaben aufgebautes
  `_PgOracle` geprüft; Erfolgsschritte vergleichen die erwarteten Soll-/Delta-Werte
  aus diesem Oracle (nicht aus Produktionsannotationen oder `balances.*`-Formeln).
  Abgewiesene Operationen und Guards prüfen die Unverändertheit gegen dasselbe
  Oracle; je Sequenz zusätzlich der vollständige `finance_integrity.scan() == {}`.
- Expliziter Grenzwert-/Jahreswechseltest mit 0/1/`MAX`/`MAX+1`, Achtung auf
  Ganzzahligkeit (kein Float/Boolean/Decimal), Datumsgrenzen über den Jahreswechsel,
  Fremdmitglied-Ablehnung, Überrücknahme und Rückbuchungsdatum; die Salden werden aus
  rohen ORM-Summen statt über `balances.*` verifiziert. Ergänzender
  Kassen-/Jahreswechselpfad `test_postgres_cashbook_float_cent_boundaries_and_year_rollover`
  prüft Float/Bool/Decimal-Ablehnung ohne Zustandsänderung, exakte Kassenbestände,
  Abschluss 2026, gesperrte Vorjahresbuchung, Umbuchung/Abgleich, Abschluss 2027,
  abgelehnten Zukunftsabschluss, gesperrte vorzeitige Wiedereröffnung, erfolgreiche
  Wiedereröffnung in umgekehrter Jahresreihenfolge, Höchstbetrag `MAX` mit
  Overflow-Ablehnung und abschließend `scan() == {}`.
- Keine stillen Erwartungsanpassungen: Grenzwerte, Seeds, Summen, Ablehnungen,
  Service-/Guard-Trennung und Erfolgsquoten sind explizit Assertions; die Seeds und
  gemessenen Zahlen sind hier dokumentiert.

## 3. Echte parallele PostgreSQL-Transaktionen

Neues Modul `tests/integration/website_cms/test_finance_integrity_concurrency.py` mit
`transaction=True`, unabhängigen Verbindungen, Barrieren/Events, `close_old_connections()`
und selbst angelegten synthetischen Stammdaten (keine Abhängigkeit von
Migrations-Seeds nach Flushes):

| Lücke | Test | Nachweis |
|---|---|---|
| Zahlung vs. Jahresabrechnung | `test_parallel_payment_and_assessment_issue_conserve_credit` | beide Richtungen konservieren exakt 2.200 Cent; genau eine Zuordnung; `scan()=={}` |
| Zahlung/Zuordnung vs. Minderung | `test_parallel_payment_allocation_and_negative_correction_serialize` | genau eine Operation gewinnt; keine Teilbuchung; `scan()=={}` |
| Guthaben/Auto-Credit vs. Erstattung | `test_parallel_auto_credit_and_refund_never_overspend_credit` | entweder 700/300-Ergebnis oder Ablehnung der Erstattung nach voller Zuordnung; kein Überverbrauch |
| Guthaben vs. Zuordnungsrücknahme | `test_parallel_auto_credit_and_release_keep_exact_cents` | exakte Cent-Erhaltung; `scan()=={}` |
| Sammellauf vs. Sammellauf vs. Einzelabrechnung | `test_parallel_batch_batch_and_batch_single_create_once` | je Mitglied genau eine Abrechnung/Forderung; deterministische Zähler |
| Veraltete Kassen-Abschlussvorschau vs. Buchung | `test_parallel_stale_cashbook_close_preview_is_rejected_or_wins` | genau eine gewinnt; Abschluss oder Buchung; keine stillen Teilbuchungen |
| Veraltete Jahresabrechnungsvorschau vs. Meldung | `test_parallel_stale_annual_preview_under_concurrent_report` | entweder Abrechnung mit altem gültigen Stand oder Ablehnung der veralteten Vorschau; keine Doppelabrechnung |
| Rechteentzug vs. Finanzschreibpfad | `test_permission_revocation_races_finance_write_in_both_orders[write_first|revoke_first]` | echter `DirectPermissionGrant`-Widerruf (`kind="permission"`) unter `RoleControl` (kein Rollenwiderruf); Schreibvorgang pausiert nach dem Audit innerhalb der echten Sperre, Widerruf pausiert in der Widerrufs-Transaktion; beide Commit-Reihenfolgen; die jeweils blockierte Verbindung wird über ihre Backend-PID in `pg_stat_activity`/`pg_locks` als echte Sperr-Wartezeit (`wait_event_type='Lock'`, nicht gewährte Sperre) beobachtet, bevor freigegeben wird; `write_first` vollständig mit Audit, `revoke_first` ausdrücklich `PermissionDenied` ohne Konto/Cash-Audit; `scan()=={}` |
| Session-/Passwort-Widerruf vs. Finanzschreibpfad | `test_session_and_password_revocation_race_finance_write_in_both_orders[revocation|order]` | vier Fälle: `mfa.revoke_other_sessions` (Epoch-Rotation) bzw. Passwortwechsel (`set_password`) jeweils in beiden Freigabereihenfolgen an echten Sperren; festes eingefrorenes synthetisches Datum 2027-01-02/Eröffnung 2027-01-01, gültiger Schreibvorgang vorbereitet; die blockierte Verbindung wird über Backend-PID und `pg_stat_activity`/`pg_locks` als echte Sperr-Wartezeit beobachtet, bevor freigegeben wird; `write_first` vollständig mit Audit, `revoke_first` ausdrücklich `PermissionDenied`, kein Konto/Cash-Audit; kein modulweites `fast_fixture_passwords`, echte Argon2-Hashes geprüft und gültige synthetische Passwörter verwendet; `scan()=={}` |

Dabei wurde ein echter Sperrreihenfolge-Deadlock zwischen der `FOR UPDATE`-Sperre
des handelnden Kontos (Finanz-Administration) und gleichzeitigen Fremdschlüssel-
`KEY SHARE`-Einfügungen eines parallelen Ledger-Schreibvorgangs reproduziert.
Minimalfix in `src/accounts/mfa.py`: `current_account(lock=True)` verwendet
`FOR NO KEY UPDATE` (weiterhin exklusiv gegen Passwort-/MFA-/Rechteänderungen, aber
ohne Blockade von FK-`KEY SHARE`). Der Race-Test oben ist die Regression.

Bestehende Parallelitätstests (u. a. `test_payment_integrity.py`,
`test_payment_ledger.py`, `test_cashbook.py`, `test_annual_batch.py`,
`test_annual_confirmation_and_balance.py`) bleiben unverändert erhalten.

## 4. Synthetischer Jahresablauf-E2E

Neues Modul `tests/integration/website_cms/test_finance_integrity_e2e.py`:

1. Tarifwechsel: Kopie einer neuen freizugebenden Jahrestarifversion mit geändertem
   Ortsbeitrag und Freigabe; danach Typwechsel eines Mitglieds (ordentlich → passiv)
   über den Lebenszykluspfad.
2. Erstmeldungen und Sammelabrechnung für beide Mitglieder; getrennte Beträge und
   Typversionen (6.588 bzw. 3.750 Cent), archivierte PDF-Fassungen.
3. Zustellung auch offline: Mitglied ohne Onlinekonto/`@example.invalid`-Adresse,
   blockierter Mailversand, dokumentierte Briefübergabe (`ManualNoticeDelivery`) und
   abrufbare archivierte PDF.
4. Personenbezogene Verbandsmeldung mit dokumentiertem Meldestand: Vollmeldung am
   2027-01-01 für zwei Mitglieder (10 bzw. 0 Völker) mit verifiziertem Snapshot und
   Digest; nach der späteren Völkerkorrektur Teilmeldung am 2027-01-02 mit der
   Vollmeldung als Vorgänger, ausdrücklich ausgewähltem geändertem Mitglied,
   verifiziertem Snapshot (15 Völker) und unveränderter Vollmeldung (10 Völker).
5. Zahlung mit Spendenanteil und automatischer Guthabenverrechnung, Teilrücknahme,
   belegte Rückbuchung/Erstattung mit Spendenrücknahme sowie spätere Zahlung mit
   Restguthaben; exakte Cent-Erhaltung.
6. Jährliche Nachmeldung/Korrektur: späte Völkermeldung des ordentlichen Mitglieds
   (10 → 15 Völker), `AnnualCorrection` mit vorherigen 6.588 Cent, Delta 880 Cent und
   neuem Beitrag 7.468 Cent; verknüpftes `ReceivableAdjustment` über 880 Cent auf der
   bestehenden Forderung, automatische Guthabenverrechnung mit exakt 668 Cent offen,
   unveränderte Originalforderung, Korrekturhistorie in Verwaltungs- und
   Mitgliedsansicht sowie zweite archivierte PDF-Fassung. Das Nachmeldepaket wird
   getrennt vom Gesamtbrutto gemessen: Basisabrechnungen werden auf 2027-01-01 und die
   Korrektur auf 2027-01-02 gebucht; `package_rows(since=2027-01-02)` liefert exakt
   den Korrektur-Delta 880 Cent (keine `new_positions`, DIB-Werbebeitrag mit
   Korrekturposition, 5 Völker-Delta und 130 Cent) und die DIB-Werbebeitrag-Zeile der
   Paket-CSV trägt `Nachmeldung_seit=2027-01-02`, `Neue_Positionen=0`,
   `Korrekturpositionen=1`, `Voelker_Delta=5`, `Betrag_Delta_Cent=130` bei
   PII-freiem Inhalt; die Summe der Delta-Spalte ist 880 Cent.
7. Manuelle Kasse mit Bank-/Barkonto, Ledger-Verknüpfungen, Umbuchung, Abgleich ohne
   automatische Korrektur und Jahresabschluss mit Vorschau-Bindung.
8. Verband: finanzielle Meldung (ohne Geldbetrag), Abführung, Nachtrag und getrennte
   Soll/Ist-/Offen-/Überzahlt-Auswertung ohne Verrechnung zwischen Empfängern;
   Verbands-Soll/Ist (Brutto 8.518 Cent, Ist 4.000 Cent, Offen 4.520 Cent, DIB-
   Überzahlung 2 Cent) und Finanzexport-Summen (Forderungskorrektur 880,
   Zuordnungen 7.300, freies Guthaben 0) werden erneut geprüft.
9. Jahresablauf-Jahresversion anlegen/aktivieren; Indikatoren für Meldung/Abführung
   und Kassenabschluss werden geprüft, ohne eine fachliche Erledigung oder Prüfungs-
   bestätigung abzuleiten.
10. Zwei getrennt autorisierte, befristete `FINANCE_AUDITOR`-Konten (Rolle mit
    ausschließlich `payments.read`, getrennt von `payments.export`): lesender Zugriff
    auf Kassenprüfung und Jahresbericht, negative Schreib-/Exportzugriffe.
11. Separater Exportberechtigter: Verbands-Soll/Ist-CSV, Nachmeldepaket-CSV und
    vollständiger Finanzexport (CSV-Roundtrip, deterministisch, 20 Spalten,
    Abschnitts- und Summenkonsistenz, Audit `FinanceExportRun`/
    `AssociationExportRun`).
12. PII-Sentinels werden am tatsächlichen Fixture geprüft, bevor negative
    Exportprüfungen laufen: `Demo e2e-main`, `Demo e2e-passive`, `IV-e2e-main`,
    `IV-e2e-passive`, beide synthetischen E-Mail-Adressen, `Alte Straße 1` und beide
    Member-UUIDs. Breakdown-CSV, Paket-CSV und Finanzexport-CSV werden gegen diese
    Sentinels geprüft; die vorherige Platzhalterprüfung mit einem nicht existierenden
    Namen wurde dadurch ersetzt.
13. Abschließend `finance_integrity.scan() == {}`.

Zusätzlich im selben E2E-Modul:

- `test_synthetic_new_admission_and_insurance_switch_end_to_end`: dokumentierte
  manuelle Neuaufnahme über den Portalpfad (Berechtigung
  `members.applications` + `members.manage`, Offline-Mitglied ohne Onlinekonto,
  Mitgliedschaft/Status ab 2027-01-01), Erstmeldung mit 3 Völkern und
  Versicherungswahl Option 1, Versicherungswechsel vor Abrechnung auf Option 2
  (append-only `AnnualSelection`-Historie, Abrechnung 5.506 Cent inklusive 450-Cent-
  Optionsposition), danach Änderungsantrag zurück auf Option 1 nach Abrechnung:
  offener Antrag mit Freigabeblocker für Versicherungsänderungen, Freigabeversuch
  bleibt `pending` ohne Korrektur/Auswahländerung, Ablehnung setzt `rejected`;
  abschließend `scan() == {}`.
- Datumsunabhängigkeit: Das E2E-Modul verwendet eine eigene Fixture mit
  `freeze_business_clock` aus `helpers.py`, die `timezone.now`, `timezone.localdate`
  und `timezone.localtime` gemeinsam je Test und ohne globale Seiteneffekte auf andere
  Tests auf ein synthetisches UTC-konsistentes Geschäftsdatum einfriert. Explizite
  historische Timestamp-Argumente werden an die Originalfunktionen durchgereicht
  (nur `now()`/`localdate()`/`localtime()` ohne Argument frieren ein), sodass z. B.
  `localdate(timestamp vom 02.01.)` unter Freeze 05.01. weiterhin den 02.01. liefert
  und die Rückbuchungs-Datumsprüfung nicht verändert. Ein Regressionstest prüft
  explizite historische Zeitstempel und eine Rückbuchung mit historischem
  Zuordnungsdatum. Der Hauptablauf ist über `2027-01-02`, `2027-01-03` und
  `2027-01-05` parametrisiert; Erfassungszeitpunkte und Zustell-/Exportdaten bleiben
  mit dem Geschäftsdatum konsistent, der Exportfilter nutzt das jeweilige
  Geschäftsdatum als `to_date`.
- `test_fin11_stale_evidence_post_still_binds_current_finance_snapshot`: pinnt die
  bekannte offene Grenze FIN-11 ausdrücklich. Nach Prüfung eines Stands mit 10 Völkern
  (6.288 Cent) wird die Finanzlage auf 15 Völker (7.168 Cent) korrigiert; ein danach
  abgesendeter alter Nachweis-POST speichert ohne Preview-/Digest-Bindung den
  aktuellen Snapshot (15 Völker/7.168 Cent) statt des geprüften Stands. Der Test
  dokumentiert dieses Verhalten als offene fachliche Grenze und behauptet keine
  Behebung; bei einer späteren FIN-11-Bindung muss der alte POST abgelehnt und der
  Test durch den neuen Bindungsnachweis ersetzt werden.

Nicht behauptet: formale Prüfungsbestätigung/Signatur durch zwei Rechnungsprüfer
(B09 ist nicht softwarerelevant, bestehende manuelle Kassen-/Bankfunktionen unverändert), FIN-11-Behebung, produktive Zustellung oder Zahlung,
Restore-Freigabe. Ein manueller Restore-Nachweis über `make backup`/`make restore` ist
nicht Teil dieses pytest-Laufs und bleibt als offener Nachweis dokumentiert; es wird
keine Restore-Freigabe behauptet.

## 5. Abgrenzung B01–B09, G3/G4 und #68

- **B01–B08:** Durch die Auftraggeberfestlegungen vom 26.12.2026 fachlich geklärt (u. a. B03 Ruhen-Flag, B05 verbindliche variable Bestellungen/Preisspanne, B06 Weiterverleihung/Transparenz, B07 Wiedereintritts-Anzeige, B08 Aufbewahrung/Fotos/Mitgliederübersicht); B03/B04/B05/B06/B07 und die B08-Portal-Mitgliederübersicht sind am 26.12.2026 umgesetzt, die technische B08-Löschung #71 und formale Prüfungen bleiben offen. Diese Arbeit trifft keine neuen fachlichen Vorstandsentscheidungen und ändert keine Ehren-, Völker-, Versicherungs-, Kassen-, Erlass- oder Vier-Augen-Regeln.
- **B09:** Durch die Auftraggeberfestlegung vom 26.12.2026 derzeit nicht softwarerelevant; bestehende manuelle Kassen-/Bankfunktionen bleiben unverändert. Formale Jahresrechnung, Prüfung und Signatur durch zwei Rechnungsprüfer sowie die praktische Kassenführung bleiben außerhalb der Software in Verantwortung von Kassenwart/Kassenprüfern. Die technische Nur-Lese-Rolle und getrennte Konten ersetzen keine Prüferbestätigung.
- **FIN-11:** bleibt als offene P2-Grenze bestehen (Abführungsnachweis bindet den
  geprüften Finanzstand nicht; `record_evidence` berechnet `snapshot=summarize(year)`
  erst beim POST). Der E2E-Test pinnt diesen Grenzpfad ausdrücklich; es wird keine
  Behebung behauptet.
- **G3/G4 und #68:** werden nicht geschlossen und nicht vorweggenommen. #182 bleibt
  von unabhängiger Review-, Restore-, Last-/Ressourcen- und Board-Integration-
  Nachweisen abhängig; betroffene Tests sind nach Board-Integration zu wiederholen.
- Keine neuen Permission-Codes, keine Provider/Bank/PayPal-Anbindung, keine
  Migrationen, keine Produktivfreigabe und keine Schließung von Roadmap/Gates/Issues.

## 6. Offene Punkte

- Unabhängige Code-/Security-/Fachprüfung gemäß R24/R28 sowie formale
  Zwei-Rechnungsprüfer-Abnahme (B09) stehen aus; diese Doku und die Tests sind keine
  Unabhängigkeits- oder Freigabebehauptung.
- FIN-11 (Bindung des Abführungsnachweises an den geprüften Finanzstand) ist weiterhin
  offen; der Grenzpfad ist getestet und dokumentiert, nicht behoben.
- Restore-Qualifikation (`make backup`/`make restore`) wurde hier nicht ausgeführt
  und bleibt als manueller Nachweis offen; keine Restore-Freigabe.
- Formale Pico-/Last-/Ressourcenabnahme (1 vCPU, 1 GiB, Host-Overhead, repräsentative
  authentifizierte Mischlast, 20 parallele Sessions, Browser-Wasserfall) sowie
  vollständige Browser-/Tastatur-/Zoom-Abnahme des Jahresablaufs bleiben offen; die
  lokale synthetische Benchmarkmessung ersetzt sie nicht.
- Produktive Konfiguration, echte Zahlungen, Verbandskommunikation und
  Board-Integration bleiben gesperrt/offen.

## 7. Lokale Prüfungen dieses Kandidaten (2026-12-21)

- Gezielte Module auf isolierter PostgreSQL-Testinstanz: `test_finance_integrity.py`
  **42 passed**, `test_finance_integrity_sequences.py` **4 passed**,
  `test_finance_integrity_concurrency.py` **13 passed**,
  `test_finance_integrity_e2e.py` **6 passed** (zusammen **65 passed**; darin die
  E2E-Hauptläufe für 2027-01-02/03/05 sowie die neuen Chronologie-, 5000-Ziffern-
  JSON-, Soll-/Ist-Oracle-, Sperr-Warte-, Zero-Saldo- und Testuhr-Regressionstests);
  der gezielte
  Alt-Snapshot-Upgrade-Test `test_old_association_snapshot_without_item_key_survives_upgrade_and_scans_clean`
  in `test_finance_close_migration.py` **1 passed** (im vollständigen Lauf enthalten).
- Sperr-Warte-Verifikation der Widerrufs-Races: Mit temporär deaktivierten
  Pause-/Haltewaits (also ohne echte Sperr-Konkurrenz) schlug
  `test_permission_revocation_races_finance_write_in_both_orders[write_first]`
  erwartungsgemäß mit `Keine echte Sperr-Wartezeit ... beobachtet` fehl; die
  unveränderte Testdatei wurde danach wiederhergestellt und lief grün.
- `PYTEST_XDIST_AUTO_NUM_WORKERS=10 make check` auf dem finalen Arbeitsstand
  (Exit-Code 0): Agentenregel-/Modellprüfung (globale OpenCode-Konfigabweichungen
  außerhalb des Repos wie zuvor nur gemeldet), Roadmap-Selbsttest (144 Knoten),
  `deploy/ci`-Tests (83 Tests OK), Ruff (`All checks passed!`),
  `uv lock --check --offline`, `makemigrations --check --dry-run`
  („No changes detected“), `migrate`, `migrate --check`, `manage.py check`
  („System check identified no issues“) und vollständige Suite:
  **1495 passed, 4 skipped** (524,28 s, 10 Worker). Keine neuen oder geänderten
  Migrationen. Die vier Skips sind die drei opt-in Performance-Baseline-Fälle und
  der neue opt-in Finance-Benchmark.
- `make benchmark` (Exit-Code 0): `test_performance_baseline.py` **3 passed**
  (88,72 s) und `test_finance_integrity_benchmark.py` **1 passed** (48,14 s); Werte
  siehe oben im Abschnitt „Query-/Ressourcenverhalten und lokale Messung“.
- `bandit -q -r src`: keine Befunde (Exit-Code 0; nur Bandit-Hinweise auf Kommentare
  ohne Test-IDs).
- `ruff check --no-cache .`: alle Prüfungen bestanden.
- Erweiterter Ruff-Vergleich (`C90,PLR,SIM,B,PERF,DJ,PIE`) gegen Basis
  `45a990b` mit identischer Konfiguration/gepinntem Ruff-Image auf Git-Snapshots
  (Basis-Snapshot `45a990b`, Kandidat `a6903ca` plus aktuelle geänderte/neue
  Dateien): **2365 Basis → 2365 Kandidat, 0 hinzugefügt, 0 entfernt**.
  `make quality-check` selbst verlangt einen sauberen, committeten Arbeitsbaum und
  wurde daher unter der Vorgabe „keine Commits“ nicht als Kommando ausgeführt; der
  Snapshot-Vergleich ist die inhaltsgleiche Prüfung.
- `git diff --check`: keine Format-/Whitespace-Fehler.
- `make backup`/`make restore`: **nicht ausgeführt**; bleibt offener manueller
  Restore-Nachweis. Keine Restore- oder Produktionsfreigabe abgeleitet.
- Formale Pico-/Last-/Ressourcenabnahme sowie unabhängige Review-/Sicherheits-/
  Fachabnahme gemäß R24/R28 und B09 bleiben ausdrücklich offen; diese lokalen
  Nachweise sind keine Freigabe.

## 8. Modulaufteilung der Finanzintegritätsdiagnose (AUD-11, 2026-12-28)

Die rein lesende Diagnose aus #182 ist fachlich in eine öffentliche Fassade und fokussierte
Prüfmodule unter `src/payments/` gegliedert; Verhalten, Grenzen, Ausgabe und Read-only-Charakter
sind unverändert. Es gibt weiterhin keine Reparaturfunktion und keine Schreiboperation.

- `finance_integrity.py`: öffentliche Fassade, Reexports der bisherigen Modulnamen,
  Assoziations-Orchestrierung und `scan()`.
- `finance_integrity_core.py`: gemeinsame Konstanten, JSON-/Wertprüfungen und begrenzte Sammlung
  (`_Accumulator`, `_Findings`, höchstens 25 Stichproben je Code).
- `finance_integrity_ledger.py`: Ledger-Prüfgruppe mit den bestehenden zehn Fehlerklassen und den
  zusätzlichen Erhaltungsprüfungen.
- `finance_integrity_cashbook.py`: Kassen-SQL und Kassen-Prüfgruppe.
- `finance_integrity_annual.py`: Jahresabrechnungs-/Korrektur-Snapshot- und Forderungsprüfungen.
- `finance_integrity_association.py`: Verbandsnachweis-/Verbindlichkeitshelfer und SQL-Gegenproben.

Alle nach AUD-11/AUD-15 verbliebenen öffentlichen/Seam-Top-Level-Namen aus `finance_integrity` (Funktionen, Konstanten,
SQL-Konstanten und interne Helfer) bleiben aus `payments.finance_integrity` importierbar; `_synthetic_liability_id` wurde unter AUD-15 entfernt. Die
bestehenden Patch-/Test-Seams `_association_billed`, `_scan_evidence_bases`, `_db_billed_rows`,
`_db_remitted_rows` und `_apply_adjustment_row` bleiben Funktionen der Fassade und werden von der
Assoziations-Orchestrierung dort aufgelöst; bestehende Tests bleiben unverändert. Es wurden keine
Prüfregeln, Stichprobengrößen, Schwellen, Ausgaben, Queries, Transaktionsgrenzen oder Schreibpfade
geändert.

Vorher/Nachher-Metrik (alle 64 nach AUD-15 verbliebenen Top-Level-Funktionen/-Klassen AST-identisch, größte Funktion
unverändert 56 Zeilen `_correction_findings`; die eine entfernte Definition `_synthetic_liability_id` wurde unter AUD-15 entfernt; Ruff-Projektprofil und ergänzende
Komplexitätsprüfung `C901`/`PLR0911`/`PLR0912`/`PLR0913`/`PLR0915` ohne Befund):

| Stand | Datei | Zeilen | Bytes |
|---|---|---:|---:|
| vorher | `finance_integrity.py` | 1.469 | 54.206 |
| nachher | `finance_integrity.py` (Fassade) | 332 | 16.694 |
| nachher | `finance_integrity_core.py` | 136 | 4.357 |
| nachher | `finance_integrity_ledger.py` | 37 | 1.533 |
| nachher | `finance_integrity_cashbook.py` | 375 | 13.396 |
| nachher | `finance_integrity_annual.py` | 380 | 14.648 |
| nachher | `finance_integrity_association.py` | 334 | 11.689 |

Die Fassade schrumpft um 1.137 Zeilen (−77,4 %); die größte Einzeldatei sinkt von 1.469 auf 380
Zeilen (−74,0 %). Die Gesamtzeilen steigen durch Modul-Rahmen und explizite Reexports von 1.469 auf
1.594; das ist kein fachlicher Zugewinn an Logik. Die neue API-/Import-Regression
`tests/unit/test_finance_integrity_api.py` prüft Reexports, Seam-Auflösung und die 25er-Stichprobe
ohne Datenbankzugriff.

Lokale Prüfungen dieses Arbeitsstands: `python3 -m py_compile` auf alle sechs Module, Ruff auf die
geänderten/neuen Module und die neue Testdatei (inkl. `C901`/`PLR*`), `git diff --check`, ein
reiner Import-/Reexport- und Hilfsfunktionen-Check ohne DB sowie
`pytest -q tests/unit/test_finance_integrity_api.py` (**2 passed**, 0,07 s). Die
PostgreSQL-Finanzintegritäts-/Parallelitäts-/E2E-Suite und Benchmarks wurden wegen der Vorgabe
„keine parallelen DB-Tests“ nicht in diesem Arbeitspaket ausgeführt und bleiben nach Integration
nachzuweisen. Unabhängiger OpenAI-Review nach R28 steht aus.
