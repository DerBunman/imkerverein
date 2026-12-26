# Anforderungsnachweis

Maschinenlesbarer Plan: [roadmap.json](roadmap.json). Issues sind Fortschrittsnachweis; der Graph definiert Umsetzungsvoraussetzungen, Teilmeilensteine und Release-Scope. Teilmeilensteine (z.B. 31-core, 127-core) sind explizite Abnahmepunkte innerhalb eines bestehenden Issues, keine neuen Tickets. G0/147-choice sind bereits dokumentierte Entscheidungen; B01–B09 wurden am 26.12.2026 durch Auftraggeberfestlegungen weitgehend fachlich geklärt; B03/B04/B05/B06/B07 und die B08-Portal-Mitgliederübersicht sind am 26.12.2026 umgesetzt (B08-Löschung #71, verbleibende Restfragen und formale Gates G1–G5 bleiben offen); bereits belegte Regeln siehe BUSINESS_RULES.md und DECISIONS.md. `board-demo` ist ein synthetischer Vorführmeilenstein, `board-integration` die anschließende Umsetzung/Qualifikation bestätigter Entscheidungen. Historische abgeschlossene Tasks #32, #108, #116, #152, #155 und optionale Experimente sind kein neuer Go-live-Blocker.

| Anforderung | Issues | Mindestnachweis |
|---|---|---|
| L-01 | #30, #31, #33, #34, #49, #166 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-02 | #36, #89, #37, #39, #40, #43 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-03 | #28, #38, #39, #45, #47 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-04 | #34, #41, #42, #44, #57, #95 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-05 | #49, #51 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-06 | #53, #54, #55, #56 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-07 | #61, #62 (MVP); #58, #59, #60, #63 (v1.2) | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-08 | #64, #65, #66, #67 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-09 | #45, #46, #47, #48, #52 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-10 | #25, #27, #85, #29, #34, #39 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-11 | #69, #70, #71, #72, #141, #73 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-12 | #35, #74, #77 (Vorbereitung), #76, #77 (Go-live) | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-13 | #78, #87, #88 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-14 | #86 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| L-15 | #92, #93, #94, #95-base, #95, #96-base, #96, #61 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| ORG-01 | #123, #124, #125 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| ORG-02 | #127-core (MVP); #126 (v1.2), #127 erweitert (v1.1) | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |
| ORG-03 | #39, #71, #77 | Modul-Unit-/PostgreSQL-Integration, negative Rechteprüfung und relevante UAT-Szenarien in #68–72 |

Lokal: `python3 docs/tools/validate_roadmap.py` (stdlib, offline). Prüft Schema, eindeutige IDs/Anforderungen, referenzierte Graphknoten, Zyklen, Releases, MVP-Abhängigkeiten und Pflichtpfad bis Go-live. Prüft nicht live GitHub-Issue-Bodies, tatsächliche Akzeptanz, CI oder Freigaben; bei Änderung Graph und Issues gemeinsam abgleichen. Optional vollständigen Issue-Snapshot prüfen (existierende IDs, nicht erfasste Arbeitspakete, Akzeptanzmarker): `gh issue list --state all --limit 500 --json number,title,body,state > /tmp/imkerverein-issues.json` und `python3 docs/tools/validate_roadmap.py --issues /tmp/imkerverein-issues.json`. Nur der explizite gh-Aufruf benötigt GitHub-Zugang; der Validator bleibt offline. Akzeptanzmarker sind keine inhaltliche Abnahme. Testfälle mit `python3 docs/tools/validate_roadmap.py --self-test`. 

L-01/#31/#33/#166: Die ergänzten Akzeptanzkriterien zu Portal, direkter Vereinsidentität, Medienlöschung, Theme-Entwurf, Editor und Veröffentlichungsstatus sind in UI_GUIDELINES.md, ADR-0015/0016/0018 und TEST_CONCEPT.md nachzuweisen. #31-core → #33 → #166; vollständiger #31-Abschluss nach #33 und #166 (kein Zyklus). #48 übernimmt die gemeinsame Editoroberfläche mit E-Mail-spezifischer Ausgabe. Keine neuen Anforderungen/Release-Knoten oder Freigaben; tatsächliche Test- und Issue-Abnahme bleibt separat.

L-04/L-10: #34 liefert öffentliche Downloads und die Standardrollenvorlage; #39 übernimmt reale Mitgliedschaft und konfigurierbare Zuweisung/Widerruf (explizite Graphabhängigkeit #34). #44 ersetzt die alte interne CMS-Downloadfunktion vollständig und liefert die persönliche/gemeinschaftliche Dokumenten-ACL. Abnahme durch aktuelle Rechte-, Schema-, Browser- und Lebenszyklustests, nicht durch historische #85/#29-Abnahmen.

Technischer Querschnitt #172–#180 (v0.3.0, kein neuer fachlicher L-/ORG-Anforderungscode): L-01/L-04 CMS/Portal/Medien, L-02/L-03 Mitglieder/Konten, L-10 Autorisierung und L-11 Ressourcen-/Security-Abnahme. Nachweis durch TEST_CONCEPT.md, dokumentierte Baseline und Regressionen; #180 ist explizite Graphvoraussetzung von #68 sowie der nächsten fachlichen Arbeitspakete. Bestehende fachliche Mapping- und Release-Gates bleiben unverändert. Keine gemessene Verbesserung oder Abnahme durch Planung.
