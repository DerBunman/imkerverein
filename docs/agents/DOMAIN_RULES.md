# Fach- und Finanzregeln

Verbindliche Fachregeln aus dem Projekt; Bestandteil der Agentenregeln (`AGENTS.md`). Owner-Entscheidungen und zeitgebundene Verweise sind in [DECISIONS.md](DECISIONS.md) datiert protokolliert.

<a id="R17"></a>
<a id="R3"></a>
## Vereinsdomänen-Invarianten

Mitgliedschaftstyp (ordentlich/passiv/Ehren), Status, Amt und Kontorechte sind unabhängig. Mitgliedschafts-, Ehrenauszeichnungs- und Völkerberichts-Historie erhalten. Dokumentierte Satzung und owner-bestätigte Regeln bei der Entwicklung anwenden; nicht auf ungelöste B01–B09-Restfragen warten, um synthetische Demos umzusetzen. Die bestätigte Ehrenmitgliedschaft ist rein lokal (kein IVR-/DIB-Ehrenstatus) und über `HONORARY` (aktiv mit Bienen) bzw. `HONORARY_NO_BEES` (passiv ohne Bienen) abgebildet (Owner-Beschluss in [DECISIONS.md](DECISIONS.md)); bestehende Ehrenauszeichnungs-Historie bleibt erhalten, keine automatische Verleihung/Umstellung oder Produktivaktivierung des gesperrten Portal-Verleihvorgangs. Explizite Entwurfs-/Testrichtlinien nutzen, Gebühren oder Stimmrechte nie ableiten. Verbleibende Entscheidungen folgen der integrierten Demonstration; betroffene Migrationen, Policies und Tests vor Release neu validieren. Siehe docs/BUSINESS_RULES.md. Konfigurierbare Rollen plus direkte Grants nutzen einen festen Permission-Katalog; keine delegierte Selbsterhöhung; ausdrückliche Recovery-Selbstzuweisung ist gemäß docs/PERMISSION_MODEL.md erlaubt; keine impliziten Rechte aus Rollennamen. Alle öffentlichen Mitgliedsfelder benötigen explizite Allowlist/Opt-in und Widerrufserzwingung. Geräteinventar und Leihhistorie sind MVP; überlappende Reservierungen und gleichzeitige aktive Ausleihen transaktional verhindern. Kreditnehmer-Identitäten nicht für gewöhnliche Mitglieder offenlegen.

## Jahresbeitrags-Invarianten

Tarife sind pro Jahr administrierbar und nie in der Berechnungslogik hartkodiert. Seed-Entwürfe sind idempotent und nie automatisch freigegeben. Unset ist nicht Null; fehlende Völkerzahl ist nicht Null. Freigegebene Bewertungszeilen snapshoten Tarif, Mitgliedschafts-/Verbandsgruppe und Völkerrevision; Korrekturen sind separat auditierte Deltas. Mitgliedereinzug und Verbandsabführung sind getrennt. Ehrenamtliche lokale Vereinsgebührenbefreiung ist bestätigt; nie Verbandsbefreiung ableiten, keine doppelte Bezirksabgabe, kein Live-Einzug ohne Freigabe.

Mitgliedschaftstypen sind konfigurierbare Datensätze, geseedet mit ORDINARY, PASSIVE, HONORARY (Ehrenmitglied mit Bienen, aktiv) und HONORARY_NO_BEES (Ehrenmitglied ohne Bienen, passiv), wobei bestehende administrierte Datensätze erhalten bleiben. Die Ehrenmitgliedschaft ist rein lokal und weder IVR- noch DIB-Ehrenstatus. Migration 0031 ergänzt den letzteren ohne Neuzuweisung von Mitgliedern; keine Völkermeldung für den neuen nicht-imkerlichen Typ. Kein hartkodiertes typbasiertes Verhalten; wirksamkeitsdatierte freigegebene Policy-Flags auflösen. Honorary `local_fee_exempt=true`; nie externe Gebührenbefreiung, technische Rechte oder öffentliche Sichtbarkeit ableiten. Stimm-, Geräte- und Sammelbestell-Berechtigung über bekannte Typen ist in docs/BUSINESS_RULES.md dokumentiert; per versionierter Policy anzuwenden, unabhängig von Kontoautorisierung und ungelösten Rückständen. Unbekannte Flags sind nicht wahr. Keine rückwirkende Änderung freigegebener Bewertungen.

## Anforderungskonsistenz pro Arbeitspaket

Vor Implementierung und Abnahme anwendbare Satzungsartikel und Owner-Entscheidungen durch BUSINESS_RULES, LASTENHEFT/PFLICHTENHEFT, DATA_MODEL, PERMISSION_MODEL, MODULE_CONTRACTS, Issue, Code und Tests verfolgen. Bestätigte Anforderungen, ungelöste Regeln, nur synthetische Umsetzungen und tatsächliche Abnahmenachweise unterscheiden. Widersprüche ausdrücklich klären; Unbekanntes nie in Falsch umwandeln und genehmigte bzw. administrierte Einstellungen nie still überschreiben. Restlücken im Issue dokumentieren und kein Feature mit ungeprüften erforderlichen Akzeptanzkriterien schließen.

## Fachliche Änderungsprotokolle (alle Module)

Bei jeder neuen oder geänderten schreibenden Fachfunktion Audit als Abnahmekriterium prüfen: Wer hat wann bei wem/was genau welche tatsächlichen Änderungen vorgenommen? Verständliche deutsche Darstellung, stabile Identitäten, Vorher/Nachher bzw. Hinzufügen/Entziehen, Wirksamkeit und Nachweis wo erforderlich, Automatik eindeutig kennzeichnen. Atomar, bestehende Objekt- und Feldberechtigungen, keine Secrets oder Rohdaten in technischen Logs, keine erfundenen historischen Werte. Gemeinsame Audit-Darstellung wiederverwenden und Tests für exakte Deltas sowie negative Autorisierung ergänzen. Siehe docs/UI_GUIDELINES.md und docs/MODULE_CONTRACTS.md.

<a id="manual-finance-first-owner-2026-12-16"></a>
## Manual finance first

Grundlegende Mitgliedsbeiträge, Benachrichtigungen, druckbare/PDF-Abrechnungen, Verbandsmeldungen, Bestellabwicklung, Audit und Export müssen mit manuellen Überweisungen/Bargeld und ohne Provider-Zugangsdaten funktionieren. PayPal/Provider-Abgleich und Bankimport folgen erst nach Go-live als späte Ausbaustufen, SEPA danach; die datierten Beschlüsse und Stufen stehen in [DECISIONS.md](DECISIONS.md). Mitgliedereinzug und Verbandsabführung nie vermischen. Kein Live-Transfer, SMTP-Versand, externe Exportübermittlung oder Provider-Aktivierung ohne dokumentierte Gates.

<a id="mandatory-finance-hardening-owner-2026-12-16-182"></a>
## Finanzhärtung

Der Roadmap und den Härtungs-Issue-Checklisten folgen; die datierten Härtungs- und Gate-Blockaden stehen in [DECISIONS.md](DECISIONS.md) und sind bindend. Jede geldliche Operation muss exakte Cent-Erhaltung, Atomarität, historische Evidenz und frische Autorisierung unter der gemeinsamen Mitgliedersperre wahren; Replay, Races, Korrektur/Rückerstattung und Cross-Member-Denial prüfen. Donations nie still verbrauchen, keine Payout-Orders erzeugen, externe Verzichtserklärungen nicht ableiten und inkonsistente Ledger nicht beim Lesen reparieren. Manuelles Banking/Bargeld, Verbandsnachweise und Jahresabschlussprüfung müssen ohne Provider funktionieren. Keine Produktionsfinanzfreigabe oder Schließung erforderlicher Härtungspakete ohne dokumentierte lokale/CI/unabhängige Review-Nachweise; die Gate-Blockade gemäß [DECISIONS.md](DECISIONS.md) gilt, und die Board-Integration wiederholt betroffene Tests. Für jeden entdeckten Invariantenbruch einen Negativ- und Regressionstest ergänzen; reproduzierbare generierte Sequenzen und getrennte PostgreSQL-Verbindungen nutzen. Lokale-first-CI-Berechtigung und Pico-Limits erhalten.

<a id="R12"></a>
## Sicherheit und Autorisierung

Deny by default; serverseitige Rollen- und Objekt-Autorisierung für Exporte, Medien, APIs und Feeds. Framework-Sicherheit nutzen; CSRF, TLS, Webhook-Verifikation, Tests und Scanner nie deaktivieren oder umgehen.

<a id="R13"></a>
## Geld- und Zahlungsintegrität

Geld in ganzzahligen Cent oder exaktem Decimal mit positiven Mengen, Transaktionsgrenzen, eindeutigen Provider-IDs, unveränderlichen Preis-Snapshots und idempotenter Verarbeitung. Browser-Werte für Preis, Zahlungserfolg oder Rolle nie vertrauen; PayPal-Webhook-Signaturen und autoritative Capture-Details prüfen.

<a id="aus-audit-2026-12-18-abgeleitete-invarianten-owner-bestätigt-2026-12-18"></a>
## Aus Audit abgeleitete Invarianten

Quelle: [docs/audits/2026-12-18-audit-report.md](../audits/2026-12-18-audit-report.md). Diese Regeln sind aus den dort dokumentierten Befunden abgeleitet und durch den Owner bestätigt (siehe [DECISIONS.md](DECISIONS.md)).

- **Bestätigungs-Bindung (FIN-04, FIN-11):** Jede bestätigende Schreibaktion trägt einen Fingerprint des geprüften Zustands, rechnet unter der gemeinsamen Sperre neu und zeigt bei Abweichung die aktuelle Aufschlüsselung zur erneuten Bestätigung. Pflichttest: zwei Clients, getrennte PostgreSQL-Verbindungen, Stale-POST ohne Forderung/Nachweis/Auditdelta.
- **MFA-Frische zentral (FIN-01):** Das Frischefenster wird an einer zentralen Stelle vor der Mutation durchgesetzt. Pflichttest an der Grenze (vor, an, nach dem Fenster) für jeden Finanz-Einstieg.
- **Unbekannt ≠ Null in Summen und Exporten (FIN-10):** Aggregationen und CSV weisen unbekannte Werte getrennt aus.
- **Seed- und Datenmigrationen (FIN-08):** Befüllte Upgrade-Tests mit dem ursprünglichen Admin-Stand; Migrationen überschreiben keine administrierten Einstellungen.
- **Konsistente Lesesicht für zahlungsleitende Ausgaben (FIN-06):** Keine mehrfachen Einzel-Aggregate unter READ COMMITTED für Beträge, die Zahlungsaufforderungen steuern.
