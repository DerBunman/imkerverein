# Verbindliche Performance-Richtlinien

Gilt dauerhaft für alle Module, Agenten, Fehlerkorrekturen und Refactorings. Sicherheit, Datenschutz, fachliche Korrektheit und Datenintegrität haben Vorrang. Erst unnötige Arbeit vermeiden, dann messen, erst danach zusätzliche Infrastruktur erwägen. ARCHITECTURE, PERMISSION_MODEL und OPERATIONS bleiben bindend.

## Datenbank, ORM und gemeinsame Komponenten

| ID | Regel |
|---|---|
| PERF-01 | Keine N+1-Abfragen, auch nicht in Berechtigungen, Templates, Audit-Darstellung, Navigation oder Exportschleifen. |
| PERF-02 | Views koordinieren HTTP; vorhandene Selektoren liefern gebündelte Leseprojektionen; Templates rendern vorbereitete Daten ohne versteckte ORM-Zugriffe pro Zeile. |
| PERF-03 | Relationen gezielt mit select_related, Prefetch, Exists oder Aggregation laden; keine wiederholten Abfragen identischer Sachverhalte innerhalb derselben Operation. |
| PERF-04 | Filterung, geeignete Aggregation und Sortierung in PostgreSQL; deterministische Sortierung inkl. Tie-breaker. Nur benötigte Daten laden; keine unbeschränkte Materialisierung. |
| PERF-05 | Listen, Suche, Medienbibliothek und Historien begrenzen/paginieren; Exporte und Hintergrundaufgaben in begrenzten Batches/Streams, mit Autorisierung vor Datenzugriff und Ausgabe. |
| PERF-06 | Indizes anhand realer Filter, Sortierungen, Constraints und Query-Pläne prüfen; Schreibkosten und Migration berücksichtigen. Keine spekulativen Indizes. |
| PERF-07 | Neue gemeinsame Navigation/Dashboard-Adapter auf Auswirkungen auf ALLE betroffenen Routen prüfen. Keine separaten wiederholten Identitäts-/MFA-Prüfungen pro Menüpunkt, sofern eine explizite gleichwertige Leseprojektion genügt. |
| PERF-08 | Änderungen an Datenzugriffen vor/nach Änderung auf demselben Host und vergleichbarer Fixture messen. Query-Wachstum und absolute Obergrenze getrennt testen. |

## Autorisierung und Caching

| ID | Regel |
|---|---|
| AUTH-01 | Deny by default; zentrale Policy und Moduladapter verwenden. Rechte niemals aus sichtbaren Buttons, Rollennamen oder Client-Angaben ableiten. |
| AUTH-02 | Explizite gebündelte Leseprojektionen nur für GET/HEAD mit übereinstimmender Identität, Sitzung, Objekt/Scope, Zielgruppe, Zeit und MFA-Semantik; Account-/MFA-/Membership-Prüfung innerhalb einer solchen Operation zusammenfassen. |
| AUTH-03 | Kein generischer Cache für Authentifizierung, MFA, Konto-/Mitgliedschaftsstatus, Grants oder direkte Objektfreigaben. Keine requestübergreifenden Berechtigungsentscheidungen. |
| AUTH-04 | Direkte geschützte Objektzugriffe, Schreibaktionen, Locks und Step-up frisch und unabhängig von Menü-/Listenflags prüfen; Rechteentzug, Kontosperrung, Mitgliedschaftsänderung und MFA-Widerruf müssen bei der nächsten Autorisierungsprüfung auch am selben Request wirksam sein. |
| AUTH-05 | Batch-Ergebnis gegen individuelle Policy für globale/scoped/direkte/automatische/fehlende Rechte, historische Zielgruppen, Feldgrenzen, MFA und Widerruf testen. Keine Lockerung bestehender Negativtests. |
| AUTH-06 | Nur nicht sicherheitskritische Daten bzw. ausdrücklich begrenzte Anzeigeprojektionen wiederverwenden. Vor neuer Operation bzw. nach relevanter Mutation neu prüfen. Kein Shared Cache geschützter HTML-/Medienantworten oder Entwürfe. |
| AUTH-07 | Auch bei ETag/304 zunächst aktuelle Publikations-, Objekt-, Zielgruppen- und Referenzberechtigung prüfen; Widerruf darf niemals 304 ergeben. |

## Web und Medien

Progressive JavaScript-/AJAX-Interaktionen sind gemäß UI-Q11 bei erkennbarem Bediennutzen Teil der Feature-Abnahme. Sie müssen die Gesamtlast berücksichtigen, nicht nur den einzelnen Request: häufige Eingaben entprellen (typisch 300–400 ms), überholte Leseanfragen abbrechen, veraltete Antworten verwerfen, Fragmente/JSON und DOM begrenzen, Details erst bei Bedarf laden, keine Anfrage pro Tabellenzeile und kein standardmäßiges Hintergrund-Polling. Bestehende Request-lokale Projektionen und serverseitige Fachpfade wiederverwenden; keine langlebigen Berechtigungs-/Personendaten-Caches im Browser oder zwischen Benutzern. Lokal Request-Anzahl, Payload, Wasserfall und SQL-Wachstum repräsentativer Interaktionen prüfen; Messwerte von Erwartungen unterscheiden.

Gemeinsame CSS-/UI-Komponenten und lokale SVG-Icons wiederverwenden; umfangreiche Inline-Styles vermeiden. JavaScript nur auf benötigten Seiten, kein neues Framework ohne ADR. Fingerprinted statische Assets komprimiert und immutable ausliefern, benutzergenerierte Inhalte nicht immutable behandeln. Responsive kleinere Bildvarianten (bestehende 320/800px JPEG/PNG-Mechanik) und Lazy Loading außerhalb des initial sichtbaren Bereichs; Hauptbild nicht blind lazy laden. Vorhandene Upload-, Pixel-, MIME-, Quoten- und Verarbeitungsgrenzen durchsetzen, Originale und Historie erhalten; keine Backfills bei lesenden Requests. Neue Formate erst nach Sicherheits-, Ressourcen- und Browserprüfung. HTML/JSON/DOM-Größe und Browser-Wasserfall prüfen. Keine fremden CDNs ohne genehmigten Bedarf.

CMS-Validierungsmetadaten sind keine Autorisierungsnachweise. Bei geänderter Read-Validation die vorhandene VALIDATION_VERSION erhöhen; alte, fehlende oder beschädigte Evidenz korrekt und fail-closed über den exakten Fallback behandeln. Ergebnisse und Zugriffsgrenzen auch auf schnellen Pfaden validieren.

## Referenzmessung und verbindliche Query-Budgets

Referenzmessung (nicht „letzter Lauf“): d436b8e, 15.12.2026, 5/25/100 Mitglieder und 50/250/1.000 Nachrichten, sieben Requests je Route; gleiche Query-Anzahl in allen Größen. Ein späterer lokaler Lauf vom 16.12.2026 auf 46c0ff5/7e9bb23 ist im Historienanhang [`CHANGELOG.md#historische-nachweise`](../CHANGELOG.md#historische-nachweise) dokumentiert und führt dieselben Query-Zahlen; die folgende Tabelle bleibt historische Orientierung. p95 bei sieben Samples entspricht dem Maximum und ist nur eine lokale Orientierung, kein Produktions-SLO.

| Route | Ursprünglich | Gemessen | Testlimit | Lokaler p95 (100 Mitglieder) |
|---|---:|---:|---:|---:|
| Öffentliche Startseite | 13 | 13 | 20 | 37,66 ms |
| Öffentliche Nachrichten | 7 | 7 | 12 | 37,76 ms |
| Dashboard | 208 | 60 | 75 | 60,71 ms |
| Nachrichtenredaktion | 211 | 60 | 75 | 64,22 ms |
| Mitgliederliste | 301 | 68 | 90 | 89,25 ms |
| Mitgliederdetail | 342 | 98 | 120 | 84,50 ms |

Interne Summe 1.062 → 286 Queries (−73,1 %). Keine weitere Optimierung allein um einen Zahlenwert willen. Die ausführbaren Obergrenzen in tests/integration/website_cms/test_performance_queries.py sind maßgeblich; Tabelle synchron halten. Die Messung belegt nicht automatisch sämtliche funktionalen Tests oder eine Releasefreigabe.

Neue oder geänderte Module brauchen deterministische PostgreSQL-Query-Tests für repräsentative erfolgreiche HTTP-Routen inklusive Rendering, Session, Navigation, realistischer Rechte und Daten; keine Messung nur eines isolierten ORM-Aufrufs als Routennachweis. Wachstum mit mehreren Fixture-Größen (typisch 5/25/100, ggf. 1.000+) und festem Seitenlimit prüfen; bei wachsenden tatsächlichen Seitengrößen darf keine per-Objekt-Abfrage entstehen. Auch Treffer, leere Ergebnisse und eingeschränkte Rollen testen. Absolute Budgets mit begrenzter begründeter Reserve festlegen und in normaler Testsuite ausführen. Kein Erhöhen von Budgets, Ändern der Fixture oder Abschalten von Rendering/Guards, um Tests grün zu machen; notwendige Abweichungen nur mit Vorher/Nachher-Nachweis und Owner-Freigabe.

## Ressourcen und Messverfahren

Zielsystem netcup VPS pico: 1 vCPU, 1 GiB RAM, 30 GB SSD; Normalbetrieb inkl. Host-Overhead angestrebt ≤ 750 MiB, p95 unter 1 s bei 100 Mitgliedern und 20 parallelen repräsentativen Sessions. Kein OOM, keine anhaltende Swap-Überlastung. Begrenze DB-Verbindungen, Worker, Jobs, Logs, Medien, Disk und Backups; keine weiteren Dienste (Redis, Celery, Kubernetes, SPA, Monitoring-Stack) ohne nachgewiesenen Bedarf und freigegebenen ADR. Sync-Gunicorn bleibt die bisherige einfache Vergleichsbasis, kein Wechsel ohne Lastnachweis.

- make benchmark: isolierter Django/PostgreSQL-Testclient, Query-Anzahl, p50/p95, SQL-Zeit, HTML-Bytes, Testprozess-RSS; Query-Ursprünge separat und ohne SQL/Parameter. Kein Browser- oder Kapazitätsnachweis.
- make benchmark-runtime: isolierte HTTP-Smoke-Messung mit Produktionsprofil, kein vollständiger authentifizierter Lasttest; RAM-Snapshot ist kein Peak.
- Vor G4/Release repräsentative authentifizierte Last einschließlich Writes/Uploads/Worker, Host und kompletter Stack mit Limits, Peak-RAM/CPU, Swap/OOM, Fehlerquote, Disk, Latenz und Browser-Wasserfall prüfen. Keine vertraulichen Daten in Messartefakten.
- Schwere Profile, Browser-/Lasttests lokal oder im bereits genehmigten Qualifikationspfad; normale CI behält deterministische Budgets. Keine neue bezahlte Infrastruktur oder regelmäßigen CI-Benchmarks.

Nachweise mit Base/Head-SHA, Fixture, Rollen, Host/Limit, Messmethode, Rohwerten und verbleibenden Risiken dokumentieren. Freigabe und lokale Befehle siehe CODE_QUALITY, LOCAL_DEVELOPMENT und RELEASE_GATES.


### Test-Performance als verbindliches Qualitätsmerkmal

TEST-01–TEST-07 in [TEST_CONCEPT.md](TEST_CONCEPT.md) ergänzen die Anwendungs-Performance-Regeln. Die Laufzeit neuer/geänderter Tests und ihrer Fixtures wird im Review und lokalen Slow-Report bewertet; unnötige Setup-Kosten vermeiden, aber tatsächliche fachliche, Sicherheits-, PostgreSQL-, Query-, Ressourcen- und Parallelitätsnachweise unverändert erhalten. Keine verschlechterten Query-Budgets, reduzierte Fixtures in Skalierungsnachweisen oder abgeschwächte Assertions allein zur Beschleunigung. Unterschiede auf vergleichbarer Hardware und mit identischen Prüfbedingungen messen; kein globaler schneller Passwort-Hasher, keine ungeprüfte Parallelisierung oder stale Security-Caches.
