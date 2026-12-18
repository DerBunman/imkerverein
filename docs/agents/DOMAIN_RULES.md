# Domain and finance rules

Verbindliche Fachregeln aus dem Projekt; Bestandteil der Agentenregeln (`AGENTS.md`). Owner-Entscheidungen sind in [DECISIONS.md](DECISIONS.md) datiert protokolliert.

## Club domain invariants

Membership type (ordinary/passive/honorary), status, office and account permissions are independent. Retain membership, honorary award and colony report revision history. Apply documented statute and owner-confirmed rules during development; do not wait for unresolved B01–B09 remainders to implement synthetic demos. #36/#89 must preserve both possible honorary-membership interpretations (exclusive type or effective-dated additional award); no exclusive schema assumption, no production activation until board decision. Use explicit draft/test policies, never infer fees or voting rights. Only remaining decisions follow the integrated demonstration; revalidate affected migrations, policies and tests before release. See docs/BUSINESS_RULES.md. Configurable roles plus direct grants use a fixed permission catalog; no delegated self-escalation; explicit recovery business self-assignment is allowed per docs/PERMISSION_MODEL.md; no implicit rights from role names. All public member fields require explicit allowlist/opt-in and revocation enforcement. Equipment inventory and loan history are MVP; prevent overlapping reservations and concurrent active loans transactionally. Do not expose borrower identities to ordinary members.

## Annual fees invariants

Tariffs are administrable per year, never hardcoded in calculation logic. Seed drafts are idempotent and never auto-approved. Unset is not zero; missing colony count is not zero. Approved assessment lines snapshot tariff, membership/association group and colony revision; corrections are separate audited deltas. Member collection and association remittance separate. Honorary local club fee exemption is confirmed; never infer association waiver, no double district levy, no live collection without approval.

Membership types are configurable records, seeded with ORDINARY, PASSIVE, HONORARY (Ehrenmitglied mit Bienen) and HONORARY_NO_BEES (Ehrenmitglied ohne Bienen), subject to preserving existing administrator-maintained records. Migration 0031 adds the latter without reassigning members; no colony reporting for the new non-beekeeping type. Do not hardcode type-based behavior; resolve effective-dated approved policy flags. Honorary local_fee_exempt=true; never infer external fee exemptions, technical permissions or public visibility. Voting, equipment and collective-order eligibility across known types is documented in BUSINESS_RULES.md; apply via versioned policy, independently of account authorization and unresolved arrears handling. Unknown flags are not true. No retroactive mutation of approved assessments.

## Requirement consistency per work package

Before implementation and acceptance, trace applicable statute clauses and owner decisions through BUSINESS_RULES, LASTENHEFT/PFLICHTENHEFT, DATA_MODEL, PERMISSION_MODEL, MODULE_CONTRACTS, issue, code and tests. Distinguish confirmed requirements, unresolved rules, synthetic-only implementations and actual acceptance evidence. Reconcile contradictions explicitly; never turn unknown into false or silently overwrite approved/admin-maintained settings. Record residual gaps in the issue and do not close a feature with unverified required acceptance criteria.

## Fachliche Änderungsprotokolle (alle Module)

Bei jeder neuen oder geänderten schreibenden Fachfunktion Audit als Abnahmekriterium prüfen: Wer hat wann bei wem/was genau welche tatsächlichen Änderungen vorgenommen? Verständliche deutsche Darstellung, stabile Identitäten, Vorher/Nachher bzw. Hinzufügen/Entziehen, Wirksamkeit und Nachweis wo erforderlich, Automatik eindeutig kennzeichnen. Atomar, bestehende Objekt- und Feldberechtigungen, keine Secrets oder Rohdaten in technischen Logs, keine erfundenen historischen Werte. Reuse shared audit presentation and add exact-delta and negative authorization tests. See docs/UI_GUIDELINES.md and docs/MODULE_CONTRACTS.md.

## Manual finance first (owner 2026-12-16)

Core member fees, notifications, printable/PDF statements, association reporting, order settlement, audit and export must work with manual transfers/cash and without provider credentials. PayPal/provider reconciliation and bank import are post-go-live v1.2; SEPA v1.3. Never conflate member collections with association remittance. No live transfer, SMTP, external export transmission or provider activation without documented gates.

## Mandatory finance hardening (owner 2026-12-16, #182)

Follow docs/ROADMAP.md and the hardening issue checklists. Every monetary operation must preserve exact-cent conservation, atomicity, historical evidence and fresh authorization under the common member lock; verify replay, races, correction/refund and cross-member denial. Never silently consume donations, create payout orders, infer external waivers or repair inconsistent ledgers on read. Manual banking/cash, association evidence and annual audit must work without providers. No production finance or closure of required hardening packages without documented local/CI/independent review evidence; #182 blocks #68/G3/G4, board integration repeats affected tests. Add a negative and a regression test for every discovered invariant breach; use reproducible generated sequences and separate PostgreSQL connections. Preserve local-first CI permission and pico limits.

## Aus Audit 2026-12-18 abgeleitete Invarianten (Owner-bestätigt 2026-12-18)

Quelle: [docs/audits/2026-12-18-audit-report.md](../audits/2026-12-18-audit-report.md). Diese Regeln sind aus den dort dokumentierten Befunden abgeleitet und am 2026-12-18 durch den Owner bestätigt.

- **Bestätigungs-Bindung (FIN-04, FIN-11):** Jede bestätigende Schreibaktion trägt einen Fingerprint des geprüften Zustands, rechnet unter der gemeinsamen Sperre neu und zeigt bei Abweichung die aktuelle Aufschlüsselung zur erneuten Bestätigung. Pflichttest: zwei Clients, getrennte PostgreSQL-Verbindungen, Stale-POST ohne Forderung/Nachweis/Auditdelta.
- **MFA-Frische zentral (FIN-01):** Das Frischefenster wird an einer zentralen Stelle vor der Mutation durchgesetzt. Pflichttest an der Grenze (vor, an, nach dem Fenster) für jeden Finanz-Einstieg.
- **Unbekannt ≠ Null in Summen und Exporten (FIN-10):** Aggregationen und CSV weisen unbekannte Werte getrennt aus.
- **Seed- und Datenmigrationen (FIN-08):** Befüllte Upgrade-Tests mit dem ursprünglichen Admin-Stand; Migrationen überschreiben keine administrierten Einstellungen.
- **Konsistente Lesesicht für zahlungsleitende Ausgaben (FIN-06):** Keine mehrfachen Einzel-Aggregate unter READ COMMITTED für Beträge, die Zahlungsaufforderungen steuern.
