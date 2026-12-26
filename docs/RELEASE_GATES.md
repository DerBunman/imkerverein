# Freigaben und Produktivsetzung

Jede Freigabe mit Entscheider, Datum, Umfang, exaktem Release/SHA bzw. fachlicher Dokumentversion, Nachweisen, offenen Risiken und Widerruf dokumentieren. Keine automatische Freigabe durch geschlossene Issues oder CI.

| Gate | Voraussetzung / Nachweis | Erlaubt danach |
|---|---|---|
| G0 | technische Baseline; am 14.12.2026 nur synthetisch bestätigt | lokale Entwicklung |
| G1 | Inhalte, Rechte, Rechtstexte geprüft (#35/#74) | freigegebene Inhalte im später autorisierten Betrieb |
| G2 | Satzung, Mitgliedsdaten/Exporte, Datenschutz und Datenmigration geprüft (#39/#40/#71) | autorisierte Datenübernahme erst nach G5a |
| G3 | Bestell-/Beitrags-/Zahlungsregeln, Vereinskonto, Gebühren, Kassenabgleich geprüft | Live-Zahlungen nur mit ausdrücklich dokumentiertem Live-Payment-Umfang nach G5a, ansonsten Sandbox |
| G4 | vollständiger MVP-Release-Kandidat, #68–72/#141, abgeschlossener technischer Qualitätsmeilenstein #180, unabhängiger Review, Lasttest/Restore/UAT | Kandidat für Pilotfreigabe |
| G5a | G1–G4, Vorstand/Owner genehmigen Kosten, Hosting, kontrollierten Pilot, Datenumfang, Rollback/Support | Bestellung/Bereitstellung #73, kontrollierter Import #75, begrenzter Pilot #76 |
| G5b | erfolgreicher Pilot #76 und vorbereitete Schulung/Betriebsbereitschaft #77-prep, Abweichungen behoben/akzeptiert | explizit freigegebener öffentlicher Go-live #77 |

G5 ist der Oberbegriff für G5a und G5b, nicht Voraussetzung für eigene Vorbereitungsaufgaben. #74 Rechtstexte vor G1; #73 Planung und Angebote schon synthetisch, Kauf erst G5a; #75 synthetischer Dry-run vorher, echte Übernahme nach G2/G5a; #76 benötigt G5a, nicht G5b; #77-prep Schulung/Übergabe vorbereiten und vor Pilot nachweisen, tatsächliche öffentliche Umschaltung danach. Keine echte Zahlung ohne G3 und ausdrücklich genehmigten Pilot-/Live-Umfang. Separates Automatisierungsgate nach Pilot, #138/#141, nachgewiesener Restore-/Rollback und Owner-Freigabe; kein Automerge oder automatisches Deployment allein durch diese Planung.

**Owner-Freigabe technischer Pilot-VPS (23.12.2026, #76):** Der Owner hat den technischen Pilot auf `iv-brohltal.bunnybase.de` (Caddy/HTTPS, Mailpit-only unter `/mail/`, getrennter `deploy`-Benutzer) und den Workflow `deploy-pilot.yml` als ausdrückliche, eng begrenzte Ausnahme freigegeben. Dies ist **keine** Freigabe von G1–G5a/G5b, keinen Live-Zahlungen, keinem Live-SMTP, keinen echten Mitgliederimporten, keinem Produktionsbetrieb und keiner Offsite-Backup-Automatik; der unabhängige Review sowie die formalen Gates bleiben offen. Details: [`adr/0024-pilot-vps-deployment.md`](adr/0024-pilot-vps-deployment.md), [`INSTALLATION.md`](INSTALLATION.md#5-pilot-deployment-auf-eigenem-vps-owner-freigabe-2026-12-23).

## Vorstandsentscheidungen anhand des Demonstrationsstands
`board-demo` nach weitgehend vollständiger synthetischer Integration (#68), noch ohne formale G-Freigabe. Die Auftraggeberfestlegungen vom 26.12.2026 zu B01–B09 sind gemäß BUSINESS_RULES.md/DECISIONS.md als Zielregeln berücksichtigt; noch nicht umgesetzte Zielregeln und verbleibende Teilfragen werden vor den betroffenen Freigaben geklärt und dokumentiert. Belegte Satzungsregeln und Auftraggeberfestlegungen gemäß BUSINESS_RULES.md bereits in der Entwicklung berücksichtigen; Gültigkeit der Satzungsfassung und erforderliche Beschlussnachweise vor Produktivfreigabe prüfen. `board-integration`: beschlossene Regeln aktivierbar konfigurieren, gegebenenfalls Migrationen und fachliche Anpassungen reviewen, betroffene Modul-, Negativ-, E2E-, Datenschutz-/Security- und Restore-Tests wiederholen. G1–G4 setzen diesen Nachweis voraus. Vorher darf #68 als synthetischer Integrations-/Demo-Nachweis durchgeführt werden, nicht als abschließende fachliche Abnahme. G5a/G5b, Datenschutz und Live-Zahlungsgrenzen bleiben unverändert.


## Lokale Entwicklungsabnahme vor GitHub-CI und Merge

Für sämtliche menschlich/agentisch entwickelten Features, Fixes und Integrationspakete gilt dauerhaft: zuerst passende lokale Checks gemäß LOCAL_DEVELOPMENT, PERFORMANCE_GUIDELINES und CODE_QUALITY. Ohne eigenes lokales Testsystem Ergebnisse vom Owner abwarten. Push, PR-Erstellung und Merge bleiben nach den Freigaberegeln zustimmungsbedürftig; die PR-Eröffnung startet die normale PR-CI. CI-Läufe, Reruns, Dispatch, Fehleranalyse und Fehlerbehebung auf den kostenlosen Standard-Runnern des öffentlichen Repositories dürfen ohne zusätzliche Benutzerfreigabe durchgeführt werden; unnötige doppelte Läufe vermeiden und bestehende Pflicht- und Security-Checks niemals umgehen. Lokales Grün, Commit und allgemeines Weiterarbeiten autorisieren für sich allein keinen Push, PR oder Merge. Abweichungen von lokaler Vorprüfung nur ausdrücklich begründet und genehmigt, nie als bestandene Prüfung ausgeben. Pflicht-CI, automatisierte freigegebene Security-Checks, aktuelle Base/Head-Prüfung und alle Release-Gates bleiben unverändert; keine Umgehung mit Skip-Direktiven. Owner-Entscheidung 18.12.2026: `[skip ci]` ist ausschließlich auf Zwischen-Commits ohne PR erlaubt, nie auf dem Head-Commit eines PR, nie auf `main`. Merge erst nach erforderlichen aktuellen Checks und Review. Main-Pushes dürfen PR-CI nur nach exakt fail-closed Gleichheitsnachweis gemäß ADR-0019 wiederverwenden; sonst läuft die Main-CI regulär. Keine Produktivfreigabe allein aus lokaler Abnahme oder CI. Kostenpflichtige Runner oder Dienste benötigen weiterhin eine Freigabe.

Auftraggeber 16.12.2026: G3/G4/G5 verlangen einen vollständigen und geprüften manuellen Beitrags-/Bestell-/Zahlungs-/Abgabenprozess einschließlich Kassenabgleich, Kassenprüfung und Export. PayPal, automatisierter Provider-Abgleich und Bankumsatzimport sind erst v1.2 und keine Go-live-Voraussetzung; ihre spätere Aktivierung erfordert separate fachliche, Sicherheits-, Datenschutz-, E2E- und Live-Freigaben. Keine bestehende Freigabe wird dadurch erteilt.

## Verbindliche Finanzabnahme #182 (16.12.2026)
G3 und G4 setzen #182 sowie erneuten Nachweis betroffener Tests nach board-integration voraus. Ohne vollständige manuelle Zahlungs-, Abrechnungs-, Zustell-, Verbands-, Kassen- und Prüfprozesse einschließlich offener P0-Fälle, Integritätsreport, Jahresablauf-E2E, PostgreSQL-Paralleltests, unabhängigen Review und Restore keine produktive Finanzfreigabe. Ungeklärte fachliche Regeln müssen dokumentiert und vor betroffener echter Verarbeitung freigegeben sein. Die zwei Rechnungsprüfer gemäß §14, Bank-/Barkassenabgleich, Abschluss und unveränderliche Nachweise sind Teil des Umfangs. PayPal/Bankimport/SEPA bleiben spätere eigenständige Freigaben. #182 ersetzt keine anderen Gates und darf vor board-demo nur synthetisch abgenommen werden.

## Runtime-CVE-Qualifikation (Ownerentscheidung 18.12.2026)

Gültige Runtime-Image-CVE-Befunde warnen nur während der Entwicklung und werden vor Release gebündelt geprüft; Scanner- und Berichtsfehler bleiben immer blockierend. Release bleibt strikt: alle bestehenden Gates sowie unabhängige aktuelle AMD64- und ARM64-Evidenz für App, PostgreSQL und Caddy sind erforderlich. Die CI-Architektur ist auf native AMD64-/ARM64-Builds, -Tests, -Scans und -Manifeste umgestellt; die tatsächliche Release-Qualifikation, ein vollständiger CI-Lauf auf beiden Architekturen und die erforderlichen unabhängigen Reviews stehen noch aus. Solange diese Nachweise fehlen, bleiben Release und Publikation blockiert; ein bloßer Workflow-Entwurf ist keine Qualifikation. Release remains strict, requires release_ready=true and all CI checks. Nur der Owner entscheidet ausdrücklich pro CVE und Frist über Restrisiko; vollständige Nicht-Erreichbarkeit ist dafür nicht erforderlich. Keine autonome Risikoakzeptanz, automatische Verlängerung oder Produktivfreigabe.

**Operative Sperre historischer Workflows:** Keine Release-Tags, Releases oder Wiederholungsläufe historischer Commits/Workflows, bis ein unabhängig durchgesetztes Repository-Gate oder ein vom Owner qualifizierter Schutz alte Workflow-Versionen zuverlässig an der Umgehung der aktuellen Qualifikation hindert. Änderungen im aktuellen Checkout wirken nicht rückwirkend auf alte Tags oder Reruns. Ein solcher Schutz ist nicht nachgewiesen; keine Repository-Berechtigungen eigenmächtig ändern.

## Temporäre Statusaussagen aus den Agentenregeln (Stand 18.12.2026)

- #141 is a mandatory blocker before G4 and automerge stays disabled until #138/#141 qualify it.
- reassess before automerge/G4 (#138/#141).

<a id="R6"></a>
## Menschliche Freigabegates und sichere Alternativen

Keine autonome Produktion, echte Zahlungen, Mitgliederimporte, Datenlöschung, öffentliche Repo-Sichtbarkeits-/Lizenzänderungen oder destruktive Migrationen. Der bestehende Softwarecode bleibt unter AGPL-3.0-or-later gemäß `LICENSE`; die Abgrenzung vereinseigener Inhalte steht in `ASSET-LICENSES.md` und ändert diese Softwarelizenz nicht. PayPal nur Sandbox bis ausdrückliche Freigabe; keine Repo-Rechte ohne Autorisierung. Bei fehlenden Zugangsdaten oder Entscheidungen sichere lokale/test-Alternativen implementieren und den Blocker dokumentieren.

<a id="R7"></a>
## Automatisierungsgate und Release-Klassen

Nach freigegebenem Automatisierungsgate dürfen nur vorab genehmigte Dependency-/Security-Release-Klassen unter dokumentierten fail-closed Safeguards automatisch deployen; Code/Feature, inkompatible Schemas, Major- und destruktive Änderungen bleiben menschlich kontrolliert.
