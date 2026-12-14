# Technisches Pflichtenheft
Entwurf v0.1; technische Baseline vorbehaltlich Review. Referenz: LASTENHEFT.md.

| Anforderungen | Umsetzung |
|---|---|
| L-01, L-12 | Django Templates, HTMX/Alpine bei Bedarf, Tailwind, responsive Komponenten, CMS mit Entwurf/Vorschau/Publizieren, Medienrechte und Migration |
| L-02, L-03 | getrennte User/Member/Membership/Application; transaktionale Genehmigung, Einladung, CSV-Dry-run, validierter Import, rollenbasierte Exporte |
| L-04, L-05 | Dashboard, Objektberechtigungen, geschützte Dateien, öffentliche/interne/Vorstands-Events, ICS mit Zugriffskontrolle |
| L-06, L-08 | Campaign, CampaignProduct, Order, OrderItem; Fristen serverseitig, Preis-Snapshot, Aggregation, Abholstatus, Finanzexporte |
| L-07 | Provider-Adapter für PayPal Orders v2, Sandbox, Capture-Verifikation, Webhook-Inbox, idempotenter Zahlungsabgleich, manuelle Zahlung und Refund-Audit |
| L-09 | transaktionale Outbox, SMTP, Retry mit Backoff, Zustellhistorie, Vorlagen |
| L-10, L-11 | Django Auth/allauth, MFA, serverseitige Rollen/Objektprüfungen, Audit, deutsches VPS-Hosting, Backup, Security CI |

| L-13 | EquipmentType, EquipmentAsset, Reservation, Loan, LoanEvent; transaktionale Verfügbarkeits- und Doppelbelegungsprüfung, Gerätewart-Dashboard, Rückgabe/Überfälligkeit und Erinnerungen |
| L-14 | PublicProfilePreference und Feldfreigaben, gemeinsame serverseitige Allowlist-Projektion für öffentliche Website und Honigfinder; Cache-Invalidierung bei Widerruf |

Administrierbare Mitgliedschaftstypen mit stabiler ID, initial ordentlich, passiv und Ehrenmitglied, versionierte Flags und zeitliche Historie; Ehrenstatus mit Verleihungsdatum und optionalem Beschlussverweis. Ortsvereinsbeitrag für Ehrenmitglieder befreit; Satzung klärt alternative oder zusätzliche Ehrenmitgliedschaft und weitere Beitrags-/Stimmrechtsregeln; Datenmodell vor Migration entsprechend bestätigen. Dazu jährliche Völkerzählung mit unveränderlichen Revisionen. Rollen werden über eine administrierbare Matrix aus einem festen Permission-Katalog konfiguriert; direkte zusätzliche Rechte und mehrere Rollen möglich. Rechtevergabe nur innerhalb ausdrücklich delegierbarer Berechtigungen; keine Selbstprivilegierung, kein MFA-Bypass. Amt und Berechtigung getrennt; Amtsinhaber und Zuordnungen historisierbar.

## Nichtfunktionale Anforderungen
- UI Deutsch, WCAG 2.2 AA als Ziel, Tastaturbedienung, mobile 360px, verständliche Fehlermeldungen.
- Planungsziel 100 Mitglieder und 20 gleichzeitige Sessions; p95 < 1s für gewöhnliche serverseitige Views unter dieser Testlast (externe Provider ausgenommen).
- PostgreSQL in Integrationstests; UTC-Speicherung, Anzeige Europe/Berlin; EUR, exakte Dezimalarithmetik/Minor Units.
- Keine produktiven Daten in Tests. Secure defaults, minimale privilegierte Rollen, revisionsfähige fachliche Historie.
- RPO 24h / RTO 4h als vorgeschlagene Betriebsziele; Restore vor Go-live testen.
- Konfigurierbare Vereinsidentität, keine Multi-Tenant-Komplexität im MVP.

## Definition of Done
Anforderung und Issue verknüpft; fachliche Akzeptanzkriterien erfüllt; Unit-, Integrations- und negative Zugriffstests; E2E für kritische Pfade; dokumentierte Migrationen, Betrieb und Datenschutz; CI grün; unabhängiges Review bei Auth, Payment, personenbezogenen Daten; keine bekannten unbehandelten kritischen Schwachstellen. Produktivfreigabe separat.

## Abgrenzung
Kein öffentliches Shop-System, keine native App, keine vollwertige Buchhaltungssoftware, keine produktiven Zahlungsdaten vor Freigabe, keine automatischen SEPA-Lastschriften im MVP.

## L-15 – Jahresbeiträge
Versionierter Beitragskatalog, Beitragsjahr und Tarifplan, Verbandsgruppe unabhängig von Ortsvereinsmitgliedschaft, Beitragspositionen aus Pauschale und/oder Völkerzahl, unveränderliche Abrechnungssnapshots und getrennte Korrekturen. Gemeinsame Receivable/Payment/Allocation-Schnittstelle; Forderung und Verbandsabführung getrennt. Siehe MEMBERSHIP_FEES.md und data/fee-defaults-2027.json. Keine automatische produktive Aktivierung.

MembershipType / MembershipTypeVersion statt hartcodiertem Enum: berechtigte Benutzer pflegen Name, Beschreibung, Status, Gültigkeit und fachliche Flags über Admin-UI. Fachliche Flags: local_fee_exempt, colony_reporting_required, voting_eligible, collective_orders_eligible, equipment_loans_eligible, optional default_association_fee_group. Ungeklärte Flags als null/UNCONFIRMED; keine automatische positive Berechtigung oder Beitragsfreigabe. Stabile Codes für Seed-Identität, nicht für hartcodierte Geschäftslogik. Rechte membership_types.manage und membership_types.approve; Änderungen mit Audit, Schutz referenzierter Historie und Wirksamkeitsdatum. Jahresabrechnung nutzt gültige Typversion und Tarif; Befreiung setzt nur LOCAL_CLUB auf null EUR (0 Cent), ohne andere Positionen zu ändern. Keine automatische Zugriffsrechtevergabe, Profilfreigabe oder Änderung bereits freigegebener Forderungen.

## Ressourcen- und Entwicklungsanforderungen
- Produktionsziel: Debian 13 minimal, netcup VPS pico, 1 vCPU / 1 GiB RAM / 30 GB SSD; Django/Gunicorn, PostgreSQL, Caddy mit Compose, ein bis zwei Worker nach Messung, DB-Verbindungen und Speicher begrenzen. Keine dauerhaften Redis-/Celery-/Monitoring-Stacks; DB-Outbox/Inbox per schlankem Scheduler mit Sperren und begrenzten Batches. Keine Builds auf dem VPS.
- Reproduzierbares lokales Setup: Git, Docker Compose und Make (oder dokumentierte Compose-Äquivalente); `make init`, `make up`, `make down`, `make update`, `make test`, `make lint`, `make logs`, `make backup`, `make restore`, `make reset` (destruktiv nur lokal, mit Bestätigung). Lokaler Hot Reload, Mailpit, Provider-Mock, optionale Sandbox, idempotente synthetische Fixtures. Getrennte Dev-/Prod-Konfiguration; echte Secrets außerhalb Git.
- GitHub Actions baut und scannt versionierte OCI-Images, Veröffentlichung in GHCR nach Prüfung; Produktionsdeployment nur nach menschlicher Freigabe mit Backup, Migration, Healthcheck und dokumentiertem Rollback. Private Registry-Zugänge minimal berechtigt. Free-Kontingente beachten.
- Zielbudget VPS+Domain <= 35 EUR/Jahr brutto, weitere Kosten separat genehmigen. Ziel normaler Gesamt-RAM <= 750 MiB (inkl. OS/Runtime, als Messziel); Lasttest mit 1 vCPU/1 GiB inklusive DB/Proxy, kein OOM, kein dauerhaftes Swap-Thrashing, bestehendes p95-Ziel prüfen. 1–2 GiB Swap nur Sicherheitsreserve. Abweichungen vor Go-live dokumentieren und freigeben, nicht durch Abbau von Sicherheitskontrollen kompensieren.
