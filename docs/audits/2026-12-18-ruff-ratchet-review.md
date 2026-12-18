# Ruff-Ratchet #180 – praktische Bewertung

**Stand:** 18.12.2026

**Prüfgegenstand:** `/tmp/opencode/quality-0d7bddc.log`, Ratchet von `ef334a95d35d4c83ba53b4a49cdb892591a804dd` auf `0d7bddc2bc1a7e111fba630f4b457bee5d073588`.
**Ergebnis:** 1.058 zusätzliche Meldungen, 141 entfernte; 1.208 Baseline- und 2.125 Kandidatenmeldungen. Das ist ein erfolgreich ausgeführter Vergleich mit fehlgeschlagenem Ratchet (`make quality-check` Exit 1), keine Aussage über Fehlerfreiheit oder Abnahme. Die geloggte Ruff-Image-ID ist `sha256:be49f4aa1a1eb8876610b4cc82d3d1d3cf6294265455640ebd6eb2d9f8f40c34`.

## Evidenz und Methode

Der Bericht enthält die vollständige Ratchet-Differenz als aggregierte Meldungen, nicht Quellzeilen oder Ruff-JSON. Die Zählungen unten wurden aus sämtlichen `+N path: RULE ...`-Einträgen im Log aufsummiert. Das Log belegt die ausgeführte Vergleichsbasis, Kandidaten-SHA und Image-ID; eine erneute Ruff-Ausführung, vollständige manuelle Prüfung aller 1.058 Quellstellen und Testlauf wurden nicht vorgenommen. Wo keine Quellkontextprüfung dokumentiert ist, lautet die Einstufung ausdrücklich **unklar**.

Gruppen nach Regel, Findings gezählt:

| Gruppe | Gesamt | In `src/`, `deploy/`, `docs/tools/` | In Tests |
|---|---:|---:|---:|
| PLR2004 (Vergleich mit Literal) | 910 | 47 | 863 |
| DJ008 (Modelle ohne `__str__`) | 42 | 42 | 0 |
| PLR0913 (Parameter) | 40 | 37 | 3 |
| C901 (Komplexität) | 20 | 20 | 0 |
| PLR0915 (Anweisungen) | 16 | 5 | 11 |
| PLR0917 (Positionsparameter) | 12 | 12 | 0 |
| PLR0912 (Verzweigungen) | 10 | 10 | 0 |
| PLR0911 (Returns) | 5 | 5 | 0 |
| DJ001 (nullable Textfelder) | 2 | 2 | 0 |
| SIM102 | 1 | 1 | 0 |
| **Summe** | **1.058** | **181** | **877** |

„Produktiv“ ist hier eine Pfadgruppierung, kein Urteil zur Laufzeitrelevanz; insbesondere `deploy/` und `docs/tools/` sind Hilfs-/Betriebswerkzeuge.

## Test-Assertions: eng begrenzte Owner-Ausnahme

Die 863 PLR2004-Testmeldungen sind die einzige große Gruppe, für die die Owner-Ausnahme überhaupt greifen kann. CODE_QUALITY.md § „Ruff und technische Schulden“ warnt davor, explizite HTTP-Status- und Testwerte sinnlos in Konstanten umzuwandeln; der aktuelle Auftrag erlaubt präzise geprüfte explizite HTTP- und monetäre Test-Sollwerte. Das rechtfertigt weder alle PLR2004 pauschal noch andere Testmeldungen.

- **Kontextgeprüft, syntaktisch gut gruppierbar, gezielt beibehalten:** Assertions mit HTTP-Statuscode als direktem erwarteten Sollwert (z. B. `assert response.status_code == 403`) und Geldbeträge in eindeutigem Cent-/Währungs-Kontext (z. B. erwartete Summe/`amount_minor`). In `test_annual_batch.py`, `test_membership_reports.py`, `test_fee_admin_portal.py`, `test_payment_portal.py`, `test_protected_documents.py` und `test_public_profiles.py` tauchen Statuswerte wie 200/302/400/403/404 gehäuft auf; Geld-Sollwerte sind z. B. 1.200, 6.288 und 7.168 Cent. Diese Kategorien sind plausibel, aber aus der Ratchet-Zeile allein nicht für jede Fundstelle bestätigt.
- **Unklar, vor einer gruppierten Beibehaltung erst AST-/Quellkontextprüfung:** alle PLR2004-Literale außerhalb der genannten Assert-Erwartungen; auch in den genannten Dateien können `200`, `2`, `18` usw. Mengen, Jahre, Versuche, Feldgrenzen oder andere Regeln bedeuten statt HTTP-/Geld-Sollwerte. Für verifizierbare Gruppierung ist die Assertion-Struktur (Vergleichsseite im `assert`, erwarteter Status-/Betragsausdruck und lokaler Bezeichner-/Feldkontext) zu prüfen; bloße Dateiname-/Literal-Allowlist ist nicht hinreichend.
- **Nicht von der Ausnahme umfasst:** PLR091x, C901, DJ001/DJ008 und SIM102, auch wenn sie in Tests auftreten. Keine blanket `noqa`, globale Ruff-Ausnahmen oder weitere Baselineänderung.

Empfehlung: falls explizite Sollwerte im Erweiterungsreport verbleiben sollen, eng begrenzte, überprüfbare Unterdrückungsregel nur nach konkreter Quellprüfung und Owner-Review formulieren; bis dahin die 863 Vorkommen als **noch nicht einzeln klassifiziert** behandeln. Eine zulässige Ausnahme muss pro konkreter Assertion-Form und Semantik nachvollziehbar sein, nicht per Datei oder beliebiger Zahl.

## Produktions-/Werkzeugbefunde: alle 181 Meldungen

Diese Meldungen bleiben **offen**, da keine vollständige Quellstellenprüfung jeder Meldung vorgenommen wurde. Priorisierte Reviewpunkte aus den Logfundstellen:

1. **Fachlich/finanziell große Funktionen – zuerst kohärent prüfen, nicht mechanisch zerlegen:** `src/fees/membership_reports.py` (`legacy_report_review_data` 42, `attest_legacy_report` 19; dazu Branch-/Parameter-/Statement-Meldungen), `src/members/colony_views.py` (`_report_page` 40, `index` 20; bis 143 Statements), `src/members/audit_history.py` (`member_entries` 23), `src/fees/annual.py::record` (Komplexität 16), `src/fees/report_baseline.py::effective_snapshot` (18), `src/fees/corrections.py::apply` (14). Nach CQ-03/CQ-07 und Finanzhärtung #182 zuerst fachliche Zuständigkeit, Validierungsreihenfolge, Sperren/Transaktionen, Autorisierung und Auditdelta abbilden. Tatsächlicher Defekt ist durch Ruff allein nicht belegt.
2. **Lange HTTP-Einstiege:** `src/fees/delivery_views.py::index` (15), `src/fees/batch_views.py::index` (11), `src/fees/reminder_views.py::index` (12), `src/payments/views.py::index` (12), `src/website/media.py::__call__` (12). Empfehlenswert ist gezieltes Trennen von HTTP-Koordination, Auswahl/Lesen und transaktionalem Service gemäß Architektur; keine Semantikverschiebung und kein Refactor allein wegen Score.
3. **Viele Parameter:** Produktionsmeldungen u. a. `src/payments/ledger.py` (bis 11), `src/fees/payment_policy.py` (8), `src/fees/annual.py`, `src/fees/corrections.py`, `src/members/colonies.py`, `src/fees/catalog.py` und Export-/Capture-Funktionen. Erst prüfen, ob Parameter tatsächlich einen stabilen fachlichen Eingabedatensatz bilden; keine spekulativen Kontextobjekte oder API-Änderungen. Öffentliche Schnittstellen und Transaktionskontext besonders vorsichtig behandeln.
4. **DJ008 – 42 Modelle ohne `__str__`:** 20 in `src/fees/models.py`, 12 in `src/members/models.py`, 10 in `src/payments/models.py`. Das kann Admin-/Debug-Darstellung erschweren, beweist aber keinen funktionalen Fehler. Klassen einzeln nach stabiler, nicht-personenbezogener Kurzidentität bewerten; keine Namen/E-Mail/Finanzdetails oder veränderliche/mehrdeutige Daten in Stringdarstellungen ausgeben.
5. **DJ001 – zwei `null=True`-Textfelder in `src/fees/models.py`:** prüfen, ob NULL fachlich einen Zustand distinct von leerer Zeichenkette bezeichnet und ob Formular-/Migration-/Abfragevertrag dies konsistent trägt. Kein pauschales Schema- oder Datenmigrationsrefactor; Bestandserhalt und historische Semantik beachten.
6. **Literale in Produktivcode (47 PLR2004):** `src/fees` enthält beispielsweise Grenzen/Zeiträume (`18`, `64`, `1_000`, `180`), Typ-/Jahreswerte und Darstellungsgrenzen; `src/members` u. a. Jahr-/Längen-/Grenzwerte; `src/website/pdf_validation.py` Parsergrenzen. Diese können fachlich unterschiedlich sein. Nach Fundstelle benennen, wenn Regel wiederholt oder fachlich bedeutsam ist; andernfalls lokale Grenzwerte dürfen explizit bleiben. Kein Literal durch eine neue Konstante ersetzen, bevor Einheit, Herkunft und Gültigkeit geklärt sind.
7. **Weitere kleine Gruppen:** 20 C901 insgesamt, 10 PLR0912, 5 PLR0911, 16 PLR0915, 12 PLR0917 und eine SIM102-Meldung sind im Vergleich belegt, aber ohne Einzelkontextreview keine bestätigten Defekte. `deploy/ci/main_ci_reuse.py`, `deploy/ci/vulnerability_gate.py` und `docs/tools/validate_roadmap.py` ebenfalls nicht als Anwendungsruntime behandeln; Sicherheits-/Gate-Logik dennoch besonders sorgfältig testen, bevor Änderungen vorgenommen werden.

## Schlussfolgerung / nächster sinnvoller Schritt

Der Ratchet-Zuwachs ist überwiegend Testliteralrauschen (863 PLR2004-Testmeldungen plausibel, aber nicht pauschal autorisiert); 181 Produktions-/Werkzeugmeldungen erfordern sachbezogene Bewertung. Keine blanket suppression und keine automatische Übernahme der neuen Meldungen als akzeptierte Schulden. Für die nächste Qualitätsrunde erst alle PLR2004-Teststellen anhand konkreter Assertion-/Betragssemantik klassifizieren und die Owner-Ausnahme ausschließlich für nachgewiesene HTTP-/Geld-Sollwerte beantragen; separat die oben priorisierten komplexen Finanz-/Mitgliederpfade und Modellrepräsentationen reviewen. Bestehende Baseline, Ruff-Konfiguration und Produktivcode blieben in diesem Auftrag unverändert.

**Nicht ausgeführt:** vollständige Testsuite, neuer Ruff-Lauf, `make quality-report`, vollständiger aktueller-vs-Base-Quellreview, Browser-/Performance-/Security-Qualifikation. Der Bericht ist eine Evidenzbewertung des bereitgestellten Logs, keine lokale Abnahme.

## Owner-Entscheidung für den Entwicklungs-PR (18.12.2026)

Der Auftraggeber hat den konkreten Entwicklungs-PR trotz des dokumentiert roten Qualitätsvergleichs ausnahmsweise für CI und Merge freigegeben. Die 181 Produktions-/Werkzeugmeldungen und nicht einzeln geprüften Teststellen bleiben offene Qualitätsarbeit; der Vergleich ist dadurch nicht grün und es erfolgt keine Regelunterdrückung oder Produktionsfreigabe.

Für #96 dürfen die noch nicht im Browser belegten Prüfungen zu echtem 200-%-Zoom, Doppel-Submit und Rechteentzug während laufender Sitzung im Entwicklungs-PR offen bleiben. Sie bleiben für die vollständige fachliche beziehungsweise Release-Abnahme verpflichtend; die vorhandenen Desktop-, 360-px-, Berechtigungs- und Fehlerprüfungen ersetzen sie nicht.
