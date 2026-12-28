# Conceptual data model

**Scope and maintenance:** Conceptual reference for persistent entities, relationships and invariants; binding contracts, authorization and finance rules remain
in [`MODULE_CONTRACTS.md`](MODULE_CONTRACTS.md), [`PERMISSION_MODEL.md`](PERMISSION_MODEL.md) and [`BUSINESS_RULES.md`](BUSINESS_RULES.md). Dated sections are
additive clarifications; historical status and measurement records are kept in the [history appendix](../CHANGELOG.md#historische-nachweise) of `CHANGELOG.md`.
Maintenance: data-model and module ownership; schema changes require migrations and an ADR where applicable.

Provisional, refine via ADR before implementing migrations. #36/#89 implement a reversible model with independent effective-dated membership type and honorary
award history and an explicit unconfirmed policy mode. Owner clarification 2026-12-26: honorary membership is purely local club honorary membership (neither IVR
nor DIB honorary), mapped by the confirmed standard types `HONORARY` (Ehrenmitglied mit Bienen, active) and `HONORARY_NO_BEES` (Ehrenmitglied ohne Bienen,
passive); no automatic award, external fee exemption or production data migration follows. #36 owns membership schema and versioned type invariants, #89 owns
admin policy UI and integration. #61 owns shared provider-neutral finance schema before #94/#54. See MODULE_CONTRACTS.md.

| Entity | Relationships / invariants |
|---|---|
| User, Role, Invitation | custom User from first migration; roles many-to-many; fixed Permission catalog, editable Role/RolePermission, RoleAssignment, DirectPermissionGrant with scope/validity and audit; invitation token hashed, expiring, single-use |
| Member | optional unique User link; stable unique member number; contact data; archive status |
| Membership, Application | member 1:n membership history; configurable MembershipType rows seeded ORDINARY/PASSIVE/HONORARY/HONORARY_NO_BEES (the two honorary records share statutory_class=honorary and represent purely local honorary membership: HONORARY active with bees, HONORARY_NO_BEES passive without bees; no IVR/DIB honorary status), versioned policy plus historical effective-dated HonoraryMembership/Award capability with award date and optional resolution reference; effective date ranges non-overlapping, independent of status; application pending/approved/rejected; unique approved member link |
| ColonyCount | unique annual report per member + reporting year; append-only ColonyCountRevision (count >= 0, reporting date, author, reason); current revision pointer; missing report != zero |
| MembershipFee, Receivable | member, period, amount EUR, due date; source uniquely identifies liability |
| Campaign, Product, CampaignProduct | campaign visibility, ordering/payment windows, price mode, units, quantity limits |
| Order, OrderItem | member/campaign; immutable item name/unit/price/quantity snapshot after confirmation; total calculated server-side |
| Payment, Allocation, Refund | provider and provider IDs unique; amounts/currency; allocate to receivables; refunds reference capture |
| WebhookEvent | provider event ID unique; verification/result, timestamps, retry metadata; minimize retained payload |
| Event, EventRegistration | visibility public/member/board; capacity; unique registration per event/member |
| Page, Article, Media, Document, DocumentVersion | publication and ACL; protected files via authorized endpoint |
| Notification, EmailDelivery | outbox deduplication key; status, retry, template version |
| AuditEvent | actor, action, target, time, reason, minimal redacted changes; append-only access |
| PublicProfilePreference, PublicFieldGrant | member opt-in defaults false, explicit allowlisted fields, revision/withdrawal timestamps; no private address or financial data in public projection |
| Role, RoleAssignment, RoleAuditEvent | existing configurable roles with optional office hint, account-bound validity and audit; no separate office-assignment tables in MVP |
| EquipmentType, EquipmentAsset | category/model (case-insensitive unique name) and individual inventory number (case-insensitive unique), condition, accessories, storage location, availability/maintenance/retirement with status reason, optional max loan days (asset override, else type, else unlimited) |
| Reservation, ReservationExtension, EquipmentAudit, EquipmentNotice | asset + member (PROTECT), half-open `[starts_at, ends_at)` (GiST exclusion on confirmed, TSTZRANGE `[)`), requested/confirmed/rejected/cancelled with paired decision/cancellation fields, member/steward source, extension requests (one open), append-only audit, manual notice tasks (member/steward) with retained terminal mail state |
| Loan, LoanEvent, LoanExtension | asset + member (PROTECT), optional Reservation (PROTECT, unique per loan), active/returned with mandatory due_at > issued_at and paired return fields, issued_by/returned_by, issue/return condition/accessories/note, optional free-text return_location, partial unique one active loan per asset, append-only immutable LoanEvent timeline, extension requests (one open per loan, revision) |

All timestamps UTC, display Europe/Berlin. Money exact Decimal or integer cents, EUR initially. DB constraints, transactional transitions with row locking where
relevant. Member deletion/anonymization cannot destroy required financial records; retention policy governs. Avoid cascading deletion of booked orders/payments.

## Annual membership fees
FeeRecipient; FeeItem (stable key, label, active, purpose); FeeSchedule (year, version, status, reporting date, deadlines, sources, approval); FeeRate (item,
schedule, annual cents and/or cents per colony, applicability/option group); AssociationFeeGroup and effective-dated MemberFeeGroup; MemberFeeOption (year,
choice, evidence); FeeAssessment (member/year, revision, status, due date, unique base assessment); FeeAssessmentLine (immutable tariff, recipient, group,
colony revision/count, unit rate, quantity and amount snapshot); FeeAdjustment (reason, author, linked prior line, signed delta); FeeRemittance (recipient/year,
liability vs paid, evidence). Use Receivable/Payment/Allocation for collection. Historical tariff and assessment versions remain immutable after approval;
missing count distinct from zero; no duplicate base assessment or adjustment.

| Entity | Membership type configuration |
|---|---|
| MembershipType | stable unique key, editable display name, description, active/retired; no deletion if referenced |
| MembershipTypeVersion | type FK, effective date interval, approval, local_fee_exempt, colony_reporting_required, voting_eligible, collective_orders_eligible, equipment_loans_eligible (nullable pending policy), optional default association group; non-overlapping approved intervals |
| Membership | references configurable type; effective-dated membership periods; type version selected at relevant date |

Seed honorary local_fee_exempt=true; ordinary/passive=false (passive 12 EUR still draft pending confirmation). Other flags unresolved unless confirmed.
FeeAssessmentLine records policy version and exemption reason; 0 cents explicit, never missing. Default association group is a proposal, not proof of
eligibility. No permissions or public visibility derived from type name.

## Implemented authorization foundation (#25, ADR-0009)
Role (stable PK, editable case-insensitively unique name, description, active), RolePermission (fixed code), RoleAssignment and DirectPermissionGrant (User FK,
optional exact resource/ID pair, validity interval, revocation timestamp). No implicit role from office, membership type or technical superuser. Catalog lives
in accounts.permissions; explicit read-only accounts.policy checks trusted membership, MFA, object and ownership facts; no HTTP entrypoints or assignment
services in #25. Audited/delegated writes and role templates follow #85, session/MFA #27, membership adapter #39, full negative endpoint tests #29.

MFA #27: User.mfa_epoch, one MFADevice per user (encrypted seed, last accepted timecode), MFARecoveryCode (unique digest, used_at). No default devices or
recovery codes. Session epoch changes invalidate other sessions, and factor replacement invalidates old codes. No plaintext credential retained in permanent
storage.

Invitation #28: normalized email, unique token_digest, created_at/expires_at, revoked_at, accepted_at, protected optional accepted_user. Partial
case-insensitive uniqueness of open invitations; acceptance timestamp/user pair and validity constraints. Accepted invitation records are email-possession
evidence only for their exact address; no Member or Role creation. See ADR-0012.

Role administration #85: Role.office_hint and stable optional template_key; RoleControl singleton lock/one-time initialization; RoleAdministration explicit
recovery/manage/assign and delegable code envelope, revocation; RoleAuditEvent actor/target/role/action/details/time. Six empty editable templates (five office
templates plus MEMBER, no office hint), no initial grants. Local-only guarded writes; see ADR-0013.

Website #31: Document (fixed instance key, independent draft/published pointers), Revision (document, validated JSON payload, author/time, optional
restored_from), Publication (revision, actor/time). Immutable by service; no default grants. Theme and page documents are independent; #33 adds typed
rich-content and approved media adapters. See ADR-0015.

#33: Document additionally supports scheduled revision/time and archived_at; Publication action/effective_at preserve history; dynamic news document keys
generated server-side with audience in revision payload. MediaAsset stable UUID owned by one document/audience, generated private-volume path, re-encoded
MIME/dimensions/size, optionaler alt/caption, author/time. Rich content bounded ProseMirror JSON with typed page/news/account references and owned image IDs. No
legacy revision rewrite. See ADR-0016.

#33 Review: Document.publication_version protects publication/archive transitions independently of draft revision.

Existing documents start at zero on non-destructive migration; subsequent transitions increment under lock.

Publication.cancel_schedule records canceled future revisions.

Media copies for an explicitly confirmed audience change have independent UUIDs; historical content references and files are retained.

#166: Theme revisions preserve immutable audit metadata; live identity (name/tagline/logo/favicon/hero) and staged design are physically separated: new theme
Revision.payload contains only preset/overrides; ClubIdentitySnapshot (one-to-one revision PK, name, tagline, media map) carries identity.

Existing combined historical payloads are immutable and receive matching snapshots via migration 0007. The shared revision pointers intentionally remain the transaction/audit boundary.

Identity save/upload creates atomic live and pending revisions as needed; publication_version and draft ID protect both states.

Historical theme previews/restores use live identity.

Inactive identity media may be explicitly deleted after authorization; active references protected, legacy draft repaired in a new revision, file deleted after commit.

Historical theme image IDs need not resolve; current draft/published and all news/page media references remain subject to consistency checks.

#39 owns the explicit configurable default-role assignment rule (stable role ID, not name or membership type), account/member binding, lifecycle provenance and
revocation. Keep independent role/direct grants and history distinct; no synthetic grants or implicit access in production. #34 owns migrations 0010/0011 for
the download permission and MEMBER template.

## Legacy member master data (#36/#37/#40)
Store optional salutation, given names, family name, address including house number, postal code (text), locality/district, landline, mobile, optional contact
email. Preserve leading zeros and original spelling; flag suspicious values instead of silently correcting them. Owner clarification: each online account
requires an individually assigned, verified, case-insensitively unique email under the existing account normalization policy. A shared legacy address must be
flagged for resolution; at most one account may use it, other members remain offline or supply their own email. Any retained shared contact-only address is
explicitly non-authenticating and must not be used for invitations, reset, account binding or personal notifications to the offline member. No shared accounts
or automatic identity merges.
Stable internal ID and unique permanent member number independent of optional source-scoped legacy reference/row ordinal. Unverified list ordinals are never
stable matching keys. Record entry precision (known year, exact date if confirmed, otherwise unknown) and distinguish first entry from later membership
periods/re-entry. Do not invent 1 January or use imprecise dates as authoritative financial/stichtag facts; unresolved date-sensitive decisions require review.
Missing member type/status, colony count, association group, tariff or consent remain unknown; no defaults with productive effect. Preserve private-by-default
and historical constraints.

## Online account lifecycle projection (#39/#40)
Member is the authoritative existing record.

Bind invitations to a stable member ID and normalized individually assigned email; acceptance atomically binds exactly one account to that eligible member,
verifies the email and records activation without creating another member.

Unique account/member association and unique normalized login email; one current usable invitation per member/email.

No email means no new account; shared legacy addresses require explicit resolution, no second account with same email.

Revocation on email change, loss of eligibility, exit or replacement; safe concurrent issue/accept and no implicit rebinding of existing accounts.

Existing accounts with missing/changed contact data go to verified change/recovery review, not destructive reset.

Expose derived status (no eligible email, not invited, queued/sent/failed, expired, activated never logged in, logged in, suspended/revoked), invitation
timestamps/expiry, activation timestamp and nullable last successful completed login, including required MFA.

A password-only partial authentication, link scan or activation is not a successful login.

No browsing/activity tracking; restrict access and retention of login metadata.

No invite/reset token or password in member export.

## #36 Schema-Implementierung
`members.Member` UUID, dauerhafte separat vergebene Mitgliedsnummer, optionale geschützte 1:1-User-Referenz (Bindung erst #39), nicht eindeutige Kontakt-E-Mail,
vollständige Altfelder und optionale Listenreferenz.

Eintritt unbekannt (beide NULL), Jahr (nur Jahr) oder exakt (Datum und konsistentes Jahr).

Unbekannte Typen/Status bleiben ohne bestätigtes Zeitintervall; keine erfundenen Zeitgrenzen.

`Membership`, `MembershipStatusPeriod` und `HonoraryAward` verwenden unabhängige halboffene Datumsintervalle [von,bis); PostgreSQL GiST-Ausschluss verhindert
Überschneidungen auch bei parallelen Schreibzugriffen.

`MembershipTypeVersion` enthält nullable Flags und ungeprüften Entwurf; nur genehmigte, datierte Versionen sind stichtagswirksam, Überschneidung genehmigter Versionen gesperrt.

`MembershipPolicyVersion` bildet B01 als unbestätigt/exklusiv/additiv mit Freigabe und Beschlussreferenz ab, ohne automatisch irgendeine fachliche Regel anzuwenden.

Standard-Verbandsgruppe zunächst optionaler Vorschlagsschlüssel; FK/Validierung in #61/#89 nach Gruppenmodell.

Keine Kontobindungs-, Freigabe-, Rechte- oder Import-Schreibpfade in #36.

Keine Datenübernahme.

Migration 0001 benötigt PostgreSQL-Erweiterung btree_gist (trusted; DB-Berechtigung in Betrieb prüfen), 0002 legt nur fehlende Typen mit unfreigegebenen Startwerten an.

Schema-Rollback nur auf leerer synthetischer DB; Seed-Rollback erhält Typen.

Tests auf PostgreSQL offen.

#89: MembershipTypeAudit (geschützte Typ-/Akteur-FKs, Aktion/Details/Zeit), transaktionale Typ-Stammdatenänderungen, neue Entwürfe und separate lokale
Testfreigabe. Audit-ID als optimistischer Versionsschutz, RoleControl/Typ-Zeilensperre. Freigegebene Flags werden nicht überschrieben; ein neuer Zeitraum ab
heute oder in der Zukunft darf einen früheren offenen Zeitraum am neuen Beginn schließen (auditierter Grenzwechsel). Rückwirkende Zeiträume vor heute sind auf
freie, nicht mit bestehenden freigegebenen Versionen überlappende Intervalle begrenzt und schließen keine bestehende Version automatisch. Keine
Produktivaktivierung, kein Löschen, kein automatisches Umstellen bestehender Mitgliedschaften. Maximal 250 Typen als technisches Schutzlimit; inaktive bleiben
historisch erhalten.

#37: neue Mitgliedsnummern `IV-` plus UUID-Hex, unabhängig von alten Listenreferenzen. CSV mit Nummer darf nur bestehenden Datensatz identifizieren; ohne
stabile Nummer kein Überschreiben, Namen/alte Referenzen nur Konflikt-/Unverändertprüfung. Eintrittsdaten historisch geschützt, Typ-/Statusintervalle nur bei
neuen Datensätzen mit explizitem Datum und bekanntem aktivem Typ; bestehende Historien nicht überschreiben. `MemberImportRun` protokolliert Akteur, Zeitpunkt,
Anzahlen und betroffene stabile IDs/Feldnamen, keine CSV/Kontaktwerte. Keine Konto-/Rechte-/Mailwirkung.

#37 Präzisierung: neue Importe erhalten immer initiale Typ-/Statusperioden mit CSV-Gültigkeitsdatum oder explizit bestätigtem Import-Gültigkeitsdatum (heute
vorbelegt). Eintrittsjahr bzw. Datum bleiben separat. Bereits vorhandene Mitglieder erhalten keine stillen Typ-/Statusänderungen durch Importstandards.

#45: `notifications.ContactSettings` singleton id=1, Aktivierung, Empfängerliste max. zehn, Bestätigungstext, Revision und Akteur/Zeit; Audit speichert
Revision, geänderte Feldnamen, Anzahl Empfänger, Status, Akteur/Zeit. Keine Mailinhalte oder Tokens. Vor erster Konfiguration lokale Defaults, danach Datenbank
maßgeblich; #47 besitzt Outbox.

#47: `notifications.OutboxMessage` UUID, eindeutiger HMAC-Dedup-Key, Inhalts-HMAC, Kind, State, verschlüsselte Nutzdaten, Versuche/Manuellzähler,
Fällig-/Ablaufzeit, Lease-ID/-Zeit, feste Fehlercodes und Zeitstempel. DB-Constraints für Zustände, Lease-Paar, Versuchslimits und terminale Payload-Löschung;
Indizes für Fälligkeit, Lease und Ablauf. Lokale Aufbewahrung 24h Payload/30 Tage Status; produktive Retention/Backup-Freigabe offen.

#38 `members.MembershipApplication`: UUID, Namen, E-Mail (normalisiert), optionale Adresse/Telefon, historisches optionales Typfeld (kein neuer Antrag befüllt
es), Datenschutz-Hinweisversion, Eingangs-/Ablaufzeit, einmaliger Token-Digest bzw. bestätigter Zeitpunkt. Constraints für Namen, E-Mail, Zeitintervall und
Tokenverbrauch. Kein Konto/Member-FK bis #39; Unbestätigte mit Name, E-Mail und Status; weitere Kontaktdaten erst bestätigt. Outbox enthält den Token nur
verschlüsselt und löscht ihn nach terminalem Ergebnis/Frist.

#38 Migration 0006 macht requested_type optional und nicht editierbar, um bestehende lokale Testanträge nicht zu löschen. Neue Anträge setzen keinen Typ; alte
Werte werden nicht angezeigt, nicht als Entscheidung interpretiert. Vorstand entscheidet bei #39.

## Satzungsabgleich (#39, 15.12.2026)
BUSINESS_RULES.md ist maßgeblich: natürliche und juristische Personen abbilden; bei Minderjährigen Zustimmungsnachweis, bei Vertretung geprüfte Identität und
nachvollziehbare Gültigkeit; Aufnahme-/Ausschlussbeschluss des zuständigen Organs mit Referenz, Datum, Akteur.

Endegrund und Wirksamkeitsdatum unabhängig von technischem Kontostatus; geplante Kündigung, Berufung und ruhende Rechte getrennt historisieren, keine automatische Beendigung bei Rückstand.

Bei regulärem Austritt Jahresendfrist, bei anderen Gründen keine automatische Jahresendverschiebung.

Amtsende bei Erlöschen der Mitgliedschaft; keine Grants aus Amt/Typ.

Bestehende Statuswerte und Migrationshistorie erhalten; konkrete Erweiterung kompatibel in #39 bzw. zuständigem Folgeissue, keine ungeprüfte Produktivmigration.

Typflags Stimmrecht, Inventarnutzung, Sammelbestellungen aller drei bekannten Typen fachlich belegt, über wirksame Policy und zusätzliche Objekt-/Kontoprüfung
auflösen; unbekannte Völkermeldepflicht/Verbandsgruppe nicht als Null interpretieren.

Die Ehrenmitgliedschaft ist nach Owner-Präzisierung 2026-12-26 rein lokal und über `HONORARY` (aktiv) bzw. `HONORARY_NO_BEES` (passiv) abgebildet; externe
Verbandstarife und die Portalverleihung bleiben gesondert zu klären.

#39: MembershipType.statutory_class ist stabile explizite Zuordnung unclassified/ordinary/passive/honorary, die vier Standardtypen den drei belegten
Satzungsklassen zuordnen; Custom-Typen ausdrücklich zuordnen, nach Festlegung nicht rückwirkend ändern. Aufnahme-/Typwechselberechtigung folgt Klasse, nicht
Name/Seed-Key. Separate versionierte Flags bleiben unverändert; keine technische Rechteableitung.

#39: Membership und MembershipStatusPeriod erlauben ausdrücklich als superseded markierte leere Tagesintervalle [d,d), wenn ein Vorgang am gleichen
Wirksamkeitstag ersetzt wird. Normale Intervalle bleiben strikt positiv; leere Intervalle sind nie stichtagswirksam, erhalten aber die ursprünglichen IDs,
Typen/Status und Erfassungsdaten. Ereignis und Audit dokumentieren neue Zuordnung und Wirksamkeits-/Erfassungszeit getrennt. Migration 0013; Rückmigration erst
nach Klärung leerer Intervalle möglich.

#39: Auflösung einer ungeklärten Altzuordnung durch ausdrücklichen individuellen Typwechsel; Audit speichert alte/neue Typ-ID, Bezeichnung und Satzungsklasse.
Keine automatische Klassifikation des alten Typs, keine Änderung anderer Zuordnungen oder Ehrenauszeichnungen.

#39 Migration 0014 ergänzt death_correct als einmalige referenzierte Korrektur zu einem ursprünglichen Ereignis. Ursprüngliche Typ-/Statusintervalle werden
wieder geöffnet (bei neuen Beendigungen mit protokolliertem ursprünglichem Ende); fehlerhafter Todesstatus als superseded markiert. Erfassung und Wirksamkeit
getrennt. Bei älteren Ereignissen ohne ursprüngliche Enddaten werden eindeutige Vorgänger ohne spätere Zuordnungen als offen rekonstruiert. Rückmigration mit
Korrekturereignissen nicht ohne Datenklärung möglich.

#39 Migration 0015: Member.birth_date optional, initial_beekeeping/initial_colony_count/initial_reported_on als unverbindliche Aufnahmeangabe.
MembershipApplication ergänzt Anrede, Mobiltelefon, optionales Geburtsdatum, Haltungsabsicht, Völkerzahl, Mitteilung und nullable Satzungsanerkennung. Altdaten
ohne Angaben bleiben leer/NULL; keine erfundenen Daten, keine automatische Jahresmeldung. Manuelle Aufnahme ohne künstlichen Onlineantrag oder
E-Mail-Verifizierung, Nachweise in MemberChange (manual_admission).

#39 members 0016: MemberEmailChange bindet Verifikationsnachweis an Mitglied/User, neue normalisierte Adresse, Einmaltoken-Digest, Credential-/Altadress-HMAC,
Zeitfenster und Abschluss/Widerruf; maximal eine offene Anfrage je Konto. Letzter abgeschlossener Nachweis ersetzt die ursprüngliche Einladung als aktuelle
E-Mail-Verifikation, ursprüngliche Aktivierung bleibt erhalten. Keine alten Adresswerte im Audit; Aufbewahrung/Bereinigung der Nachweise vor Produktivfreigabe
festlegen.

#39 members 0017: MemberLifecycleEvent.kind resign_correct mit verpflichtender Referenz auf den irrtümlichen resign-Vorgang (maximal eine Korrektur je
Original); korrigierter künftiger Endstatus bleibt als superseded Nullintervall erhalten. processed_at des Originals bedeutet in diesem Fall durch verknüpfte
Korrektur erledigt, nicht Zugriffsbereinigung. Keine Bestandsumschreibung.

#39 members 0018: event_correct referenziert den letzten noch nicht korrigierten Originalvorgang; gemeinsamer UniqueConstraint über alle drei Korrekturarten
verhindert Mehrfachkorrekturen. Neue Typwechsel-/Wiederaufnahme-Audits erfassen geöffnete/geschlossene Intervall-IDs, bisherige Endgrenzen und (Wiederaufnahme)
vorherigen Archivzeitpunkt. Keine nachträgliche Erfindung fehlender Altdaten. Fehlzuordnungen als superseded Nullintervalle, Originalereignisse unverändert;
verknüpfter Korrektureintrag dokumentiert Wiederherstellung. Bei Wiederaufnahmekorrektur zusätzlich gesonderter Zugriffs-Widerruf.

#39 Owner-Präzisierung: MemberChange.details erhält eine explizite Allowlist tatsächlich geänderter Stammdaten mit JSON-kompatiblen Vorher-/Nachher-Werten. Nur
geschützte fachliche Historie (kein technisches Log); Anzeige historischer Werte ausschließlich mit members.manage am Ziel. Kein Kopieren personenbezogener
Werte in MemberImportRun, keine Rohdateien oder Secrets. Bisherige Feldnamen-Audits bleiben unverändert und werden als unvollständig markiert. Neue Vorgänge
transaktional, #71 produktive Aufbewahrungsmatrix und Datenschutzprüfung bleiben Freigabepunkte. Ausnahme: bestätigter Login-E-Mail-Wechsel behält die
bestehende Regel ohne alte Adresswerte.

#40 MemberInvitation.mail_event (nullable OneToOne auf OutboxMessage, SET_NULL): Zuordnung zum Versandauftrag der Einladung; keine Speicherung des Mailinhalts.
Die Outbox-Retention löscht den Auftrag wie bisher, die fachliche Einladung bleibt erhalten. Historische Zuordnung nur soweit eindeutig aus bestehendem HMAC
möglich (0020).

Auftraggeberentscheidung 16.12.2026: Die bestehende Rollenverwaltung ist die einzige operative Verwaltung zusätzlicher Portalrollen und Vereinsfunktionen
(Role.office_hint). Mitgliedschaft bleibt auch ohne E-Mail/Onlinekonto vollständig abbildbar; ohne Onlinekonto keine zusätzliche technische Rolle oder
Einzelrechte. Für zusätzliche Portalrollen ist zunächst ein aktiviertes, geeignetes Onlinekonto mit eindeutiger verifizierter E-Mail erforderlich; bestehende
Autorisierungs-, MFA-, Delegations- und Objektprüfungen bleiben maßgeblich. Keine fiktiven Konten. Mitgliedschaftstyp und satzungsmäßige Rechte bleiben davon
unberührt. Rollenname/Funktionshinweis ist weder ein Wahlbeschluss noch eine automatische Rechtevergabe. Keine separate Amtsverwaltung im MVP; tatsächliche
satzungsmäßige Amts-/Wahlhistorie ggf. anhand bestätigter Anforderungen später integrieren, nicht aus technischen Grants rekonstruieren.

#43 erster Block konkretisiert ColonyReportingYear (year PK, reference_date, opens_on, closes_on, recorded_by, created_at), ColonyCount (unique
member/reporting_year, current_revision) und ColonyCountRevision (unique report/number, count, reference_date, reported_at, author, reason). Keine Jahresdaten
aus Aufnahmeangaben ableiten. Meldejahreskonfiguration zunächst nur anlegbar; keine Änderung historischer Stichtage.

#43 Migration 0028: MembershipTypeVersion.superseded kennzeichnet freigegebene, am selben Tag ersetzte oder vor Wirksamkeit aufgehobene Versionen mit leerem
Datumsintervall [von,von). GiST-Ausschluss bleibt bestehen; Stichtagsabfragen schließen leere Intervalle bereits über die bestehenden Datumsbedingungen aus.
Flags und Freigabe bleiben gespeichert, ursprüngliche Intervallgrenzen im Audit. Bestehende Daten unverändert; kein Schema-Rollback nach Nutzung ohne gesonderte
Prüfung.

#44: ProtectedDocument (UUID, unveränderliche Zuordnung zu Member oder gemeinschaftlich, Entwurfs-/Freigabezeiger und Generation), ProtectedDocumentRevision
(Nummer, statische PDF-Bytes, Größe, SHA-256, Autor, Datum), ProtectedDocumentEvent (Aktion, Akteur, Vorher/Nachher, Grund). PostgreSQL-Bytea statt
CMS-Medienpfad für transaktionale Konsistenz und geschlossene Sicherung: 4 MiB/Revision, insgesamt 128 MiB und 2.000 Revisionen als vorläufige technische
Kontingente. Metadatenprojektionen laden keine Bytes; nur autorisierte einzelne Downloads. Backupgröße, Ressourcen, Aufbewahrung und spätere produktive Freigabe
gesondert qualifizieren.

#86 PublicProfilePreference: separate öffentliche UUID, Freigabestatus, explizite Feld-Snapshots, aktive Status-/Kontobindung, Generation, maximal ein
bereinigtes Bild (512 KiB, 64 MiB Gesamtkontingent). PublicProfileEvent historisiert Freigabe, Feldliste und Änderungsschlüssel, Akteur/Zeit; keine Kopie
persönlicher Bild-/Textinhalte im Audit. Keine Ableitung öffentlicher Finanz-/Adressdaten. Migration 0030 erstellt nur neue Tabellen, ohne bestehende Mitglieder
automatisch freizugeben.

#61 payments.0001_initial: Receivable, ReceivableAdjustment, Payment, Allocation, AllocationRelease, Refund, CaptureExpectation, CaptureReview. PROTECT auf
Mitglied/Referenzen, EUR, exakte Integer-Cent, stabile Quellidentitäten, positive Mengen außer signierten Korrekturen (Basisforderung darf 0 sein). Kein
gespeicherter Paid-Flag; Salden aus unveränderten Buchungszeilen ableiten. Kein Seed, keine Übernahme bestehender Zahlungen. Aufbewahrung/Anonymisierung und
unabhängige Prüfung vor G3.

#92: separate fees-App mit FeeRecipient, FeeItem, AssociationFeeGroup, FeeSchedule (Jahr/Version/Generation,
Stichtag/Fälligkeit/Nachmeldefrist/Quelle/Beschluss/Freigabe), FeeRate (Tarif- und Empfänger-Snapshot, genau ein Typ- oder Verbandsgruppenscope; nicht
zugeordnete Entwurfsvorlage nur deaktiviert), MemberFeeGroup (halb offene, überschneidungsfreie Intervalle), FeeAudit. Null = unbekannt bei anwendbarer Basis;
unbenutzte Betragsdimension bleibt null. Keine Mitgliedszuordnungen im Seed. Keine Bearbeitung freigegebener Version durch die Entwurfsdienste.

#93 Auftraggeberkorrektur: FeeSchedule.matrix_mode kennzeichnet die Typmatrix; Migration fees.0003 übernimmt Entwürfe ohne Löschung von Altpositionen. Bei
matrix_mode=True ausschließlich FeeRate.membership_type und scope=type operativ. AssociationFeeGroup, MemberFeeGroup sowie default_association_fee_group sind
historische Kompatibilitätsdaten, keine neue Beitragsdimension. FeeAssessmentLine für neue Tarife speichert Mitgliedschaftstyp/-version statt separater
Verbandsgruppe. Historische bereits freigegebene Tarifversionen bleiben unverändert.

#96-base: `AssociationReport` dokumentiert eingereichte Mitgliedermeldungen mit unveränderlichen `AssociationReportRow`-Snapshots. `fees.0022` ergänzt
Meldungsart und Vorgänger, ohne Bestandsmeldungen zu klassifizieren. `fees.0023` ergänzt `original_reviewed` (Prüfer und Erfassungszeit sind `actor` und
`created_at`) und `AssociationReportCoverage` (geprüfte Vollmeldung → einzeln abgedeckter Altbericht unbekannter Art, höchstens einmal pro Altbericht). Der
Schreibdienst prüft gleiches Jahr, exakt gleichen Empfänger und strikt früheres externes Datum des abgedeckten Berichts. Es gibt höchstens eine bekannte Wurzel
pro Jahr und Empfänger und höchstens einen Nachfolger pro Stand; ausreichend belegte weitere Vollmeldungen hängen am aktuellen Kopf.

#89 Auftraggeberpräzisierung 16.12.2026: Die Felder `MembershipTypeVersion.approved_at/approved_by` bleiben aus Bestandsschutzgründen erhalten und kennzeichnen
bei neuen Versionen die atomare wirksame Speicherung mit Zeit/Akteur. Kein Schemawechsel, kein Backfill, keine Aktivierung alter Entwürfe. Der Speicherdienst
validiert vollständige Flags, Zeitraum, aktuelle Revision und Scope/MFA, schließt/ersetzt zulässige Intervalle und schreibt den fachlichen Vorher-/Nachher-Audit
in derselben Transaktion.

#95: ManualNoticeDelivery wird je Abrechnungsfassung/Entscheidung zu einer geschützten 1:n-Historie mit höchstens einem gültigen Nachweis (partieller Unique
Constraint); ursprünglicher Inhalt unverändert, Fehlerkennzeichnung durch revoked_at/revoked_by/revocation_reason. FeePaymentPolicy ist eine append-only,
wirksamkeitsdatierte Version der Vereinsempfangsdaten und optionalen Erinnerungsabstände; keine historisch archivierten Dokumente überschreiben.
FeeReminderEvent speichert je Receivable/Phase ein Versandereignis mit terminalem Outbox-Status und optionaler manueller Nachhaltung; keine neue Forderung,
Gebühr oder Buchung. Migration fees 0016–0018.

#89 Migration members.0033 ergänzt `MembershipType.archived_at` nullable und Constraint: archiviert impliziert inaktiv. Keine Löschung, keine Umschreibung von
Stammdaten, Regelversionen, Tarifen oder Historie. Aktuelle/historische Mitgliedschaften, Antragsreferenzen und vorhandene Beitragspositionen verhindern die
Archivierung.

#87 equipment.0002_equipment_loans: `Loan` (UUID, PROTECT asset/member, optional unique PROTECT reservation, active/returned, issued_at, mandatory due_at >
issued_at, returned_at/by paired, issue/return condition/accessories/note, optional return_location free text, revision; partial UniqueConstraint one active
loan per asset, reservation unique), `LoanEvent` (append-only action/actor nullable for automation/details JSON/time; model/queryset rejects later
save/delete/update), `LoanExtension` (proposed_due_at, requested/approved/rejected/superseded, requester, decider/reason, revision; partial UniqueConstraint one
open per loan), `EquipmentAudit.loan` (optional PROTECT) and `EquipmentNotice` loan/loan_extension bindings (reservation/loan target exactly one; decision null
only for single loan overdue reminder with partial UniqueConstraint per loan; kind widened; existing #78 reservation notices remain valid).

Existing `equipment_reservation_no_overlap` GiST exclusion and `btree_gist` remain; issue/extension check confirmed reservation overlaps under RoleControl,
issue conflict requires explicit confirmation, extension approval fails closed without overlap.

Issue from a reservation requires `reservation.starts_at < due_at <= reservation.ends_at`, supersedes open ReservationExtensions and marks the reservation
consumed: cancellation and reservation-extension request/decision fail closed for any linked loan.

Loan return updates asset.condition only when a non-empty return condition is documented, never status/maintenance/retirement; no partial return or separate
accessory positions; return remains active until actual return.

Conflict display/DB loading/audit payload are bounded (5 entries) with total count/truncated; reverse guard rejects rollback when loan data exists.

Additive migration.

#78 equipment.0001: `EquipmentType` (UUID, case-insensitive eindeutiger Name, optional `max_loan_days` 1..3650, Revision), `EquipmentAsset` (PROTECT-Typ,
case-insensitive eindeutige Inventarnummer, Zustand/Zubehör/Standort, Status available/maintenance/retired mit gepaartem Grund, optionaler
`max_loan_days`-Override, Revision), `Reservation` (PROTECT-Gerät/-Mitglied, `[starts_at, ends_at)` mit `starts < ends`,
Status/Quelle/Entscheidungs-/Stornierungs-Paarungen, Revision; GiST-ExclusionConstraint `TSTZRANGE '[)'` auf `(asset, interval)` bei `status='confirmed'`),
`ReservationExtension` (vorgeschlagenes Ende, Status, höchstens eine offene pro Reservierung), `EquipmentAudit` (append-only, mindestens eines aus
Typ/Gerät/Reservierung, Aktion, JSON-Allowlist, Snapshots für historische Typ-/Inventarnummer/Namen sowie `communicated_change` für Bestandsänderungsnachweise),
`EquipmentNotice` (Reservierung, gebundener Entscheidungs-Audit `decision`, optionale `extension`, `decision_revision`, kind, recipient_kind member/steward,
Status pending/done/superseded, eindeutiges `mail_event`, `mail_state`, gepaarter Abschlussnachweis).

`btree_gist` wird nur gemeinsam genutzt und beim Rückbau nicht entfernt; Reverse-Guards prüfen belegte Gerätedaten und Direkt-/Rollengrants.

`accounts.0025` prüft beim Reverse ebenfalls Direkt- und Rollengrants.

Ausmusterung ist endgültig (Service-Regel); `maintenance -> available` ist zulässig.

Standort/Zustand bleiben administrative Felder; Mitgliederkatalog und Detail projizieren keine freien Standort-/Zustandstexte.

#46 notifications.0005_notification_preferences: `NotificationPreference` (OneToOne je Konto, `events_enabled`/`news_enabled` in 0005 default false, Revision,
`updated_at`), `NotificationPreferenceEvent` (append-only Konto/Akteur, Vorher/Nachher, geänderte Felder, Zeit; Index Konto/Zeit).

`notifications.0010_notification_preference_defaults_active` setzt den Modell-Default für neue Zeilen auf true; fehlende Präferenzzeilen gelten als beide
Kategorien aktiv, bestehende explizite Zeilen (insbesondere Opt-outs) bleiben unverändert; Pflichtmitteilungen (Konto/Sicherheit, Zahlung/Beiträge,
Leihpflichten, gesetzliche/Vereinspflichten, transaktionale Terminantworten) lesen diese Flags nie.

Keine neuen Permission-Codes.

Reverse-Guard verweigert Rückbau bei vorhandenen Präferenz-/Auditdaten.

`notifications.0006_remove_circulars_preference` entfernt die mit #48 gegenstandslose Spalte `circulars_enabled` per `RemoveField` samt ihrer Werte; bestehende
Präferenzzeilen/-ereignisse bleiben erhalten, die Umkehr ergänzt die Spalte wieder mit Default false (bisherige Rundschreiben-Opt-in-Werte werden nicht
rekonstruiert).

`notifications.0007_restore_generation` ergänzt `RestoreQuarantine.generation` (Default 0, monoton bei jedem Restore erhöht);
`notifications.0008_restore_generation_token` ergänzt die zufällige UUID `generation_token` (Default uuid4), die bei jedem Restore – auch bei Neuanlage der
Sperrzeile – neu erzeugt und in Vorschau-Token gebunden wird, sodass alte Tokens über wiederholte Restore-Zyklen ungültig bleiben.

#125 `notifications.0009_inapp_notification` (additiv, Reverse-Guard prüft Benachrichtigungen und Audit): `InAppNotification` (UUID, `user` PROTECT, `kind`
Allowlist, HMAC-`dedup_key`, typisiertes Paar `target_kind`/`target_id`, `created_at`, `read_at` nullable, `hidden_at` nullable für
Anzeige-Retention/Opt-out/Stornierung; Unique `(user, dedup_key)`, CheckConstraints für Katalog/Zielpaar/nichtleeren Dedup-Key, Index `(user, read_at,
-created_at)`; höchstens 200 sichtbare plus höchstens 200 Tombstones je Konto durch Dienst-Pruning, Tombstone-Trim gebündelt per partitionierter Fensterabfrage;
erhaltene Dedup-Identität verhindert Replay innerhalb des Fensters, keine Titel/Texte/URLs/Token/E-Mail-Adressen/PII) und `InAppNotificationAudit` (append-only,
UUID, `user` PROTECT, `notification_id` UUID ohne FK für Retention-/Löschhistorie, Aktion `create`/`read`/`read_all`/`prune`/`opt_out`/`cancel`, `created_at`;
Unique `(notification_id, action)`, Aktions-Check, Index `(user, created_at)`; Modell/QuerySet verweigern `save` bestehender Zeilen, Update/Delete,
`bulk_update` und `bulk_create(update_conflicts=True)` auch positional; keine Inhalte/Suchtexte/PII).

Es gibt keine Schemaänderung oder neuen Suchindex für die PostgreSQL-Suche; Suchadapter nutzen bestehende Tabellen und ACL-Querysets.

#48 Rundschreiben: `accounts.0026_circulars_send_permission` ergänzt den festen Katalog um das globale privilegierte Recht `members.circulars.send`
(Katalogregel `members`, privilegiert, kein Objekt-Scope; Reverse-Guard schützt vergebene Einzel-/Rollenrechte). Eigene App `circulars`, Migration
`circulars.0001_initial` additiv mit Reverse-Guard gegen vorhandene Rundschreibendaten und Abhängigkeiten zu accounts/notifications/members, plus additive
`circulars.0002_dispatch_seal` (Versiegelungsfelder und Konsistenz-Constraint), `circulars.0003_dispatch_scope_and_validation` (`recipient_scope_digest`,
`validation_checked_at`; Upgrade erhält Altzeilen fail-closed) und `circulars.0004_dispatch_validation_state` (`validation_error`, `scope_checked_at` für
persistierte faire Worker-Prüfergebnisse; Reverse-Guards gegen Verlust versiegelter Daten):
- `Circular` (UUID, Betreff max. 160, optionales validiertes Rich-Text-JSON `rich`, Textfassung `body`, Empfängermodus `all_active`/`roles`, M2M `roles`,
  Revision, Ersteller, Zeit; keine Empfängerlisten; Listenprojektion lädt `rich`/`body` nicht).
- `CircularDispatch` (UUID, OneToOne unveränderlich zum Rundschreiben, Bestätiger/Zeit, unveränderlicher Betreff-/Rich-Text-/HTML-/Plain-Snapshot, kombinierter
  Content-/Output-Digest über Betreff, Dokument und gerenderte HTML-/Plain-Ausgabe, Preview-Token, Modus-/Rollen-Snapshot mit Empfängerzahlen, Empfängerzahl,
  versiegelte Empfängermenge `recipient_digest`/`sealed_at` inklusive Modus/Rollen-Snapshot, separater `recipient_scope_digest` über Modus/Rollen-Snapshot,
  fairer Prüfzeitstempel `validation_checked_at`, persistierter Fehlerstatus `validation_error` und Listen-Prüfzeitstempel `scope_checked_at`, aggregierte
  Ausschlussgründe; `save`/`update`/`delete`/`bulk_update`/`bulk_create(update_conflicts)` fail-closed; HTML-/Plain-Grenzen `MAX_HTML_LENGTH`/`MAX_TEXT_LENGTH`
  sowie Output-Digest werden vor Snapshot, Detailanzeige, Materialisierung und Zustellung fail-closed geprüft).
- `CircularRecipient` (unveränderlicher Empfängersnapshot je Versand: eindeutige Event-ID, Mitglieds-FK PROTECT, nur HMAC-E-Mail-Digest statt Klartextadresse,
  Position; eindeutige Kombinationen Dispatch/Mitglied, Dispatch/Digest, Dispatch/Position; Felder/Attnamen `dispatch`/`dispatch_id`, `member`/`member_id`,
  `event_id`, `email_digest`, `position` sind gegen `save`/`delete`/`update`/`bulk_update`/`bulk_create(update_conflicts)` geschützt;
  Anlage/Speichern/Bulk-Create auf versiegelten Dispatches wird abgewiesen; veränderbar nur Outbox-Verknüpfung/Status/Skip-Grund; `mail_event` SET_NULL,
  `mail_state`/`mail_error` für terminale Historie nach Outbox-Purge inkl. `invalid_snapshot`/`materialization_error`/`role_unavailable`, `skipped_reason` für
  fehlgeschlagene Revalidierung; partielle Index für offene Zeilen; versiegelte Menge wird über Modus/Rollen-Scope, Anzahl, Positionsfolge und Digest geprüft;
  manipulierte Modus-/Rollenfelder scheitern fail-closed).
- `CircularAudit` (append-only Akteur/Aktion/JSON-Details/Zeit; keine Empfängernamen/-adressen; unveränderlich gegen `save`/`delete`/`update`/`bulk_update`/`bulk_create(update_conflicts)`).
Keine echten Mails außerhalb der bestehenden Test-/Local-Gates; E-Mail-Kind `circular` nutzt verschlüsselte Outbox-Nutzlast mit kleinem Dispatch-/Empfängerbezug
und lädt den unveränderlichen Snapshot zur Zustellung; historische #46-Ereignisse zur entfernten Rundschreiben-Kategorie bleiben gespeichert, werden aber in der
aktuellen Präferenzhistorie ohne leere Änderungseinträge ausgeblendet.

#88 equipment.0003_reminder_settings_and_intervals: `EquipmentNotice` erhält nullable `reminder_due_at`/`reminder_scheduled_for` (nur für
`loan_due_soon`/`loan_overdue` gesetzt und durch CheckConstraint gepaart), Kind `loan_due_soon` und `legacy_reminder` (nur für die aus #87 übernommenen
Meldungen gesetzt); die frühere Unique-Regel „eine Überfälligkeitsmeldung je Ausleihe“ wird durch partielle Unique-Constraints je Zyklus/Intervall ersetzt
(`(loan, reminder_due_at)` für `loan_due_soon`, `(loan, reminder_due_at, reminder_scheduled_for)` für `loan_overdue`); bestehende #87-Überfälligkeitsmeldungen
werden aus historischer `LoanEvent`-Evidenz (Überfälligkeitsereignis bzw. Fälligkeitsverlauf zum Erinnerungszeitpunkt; Fallback `Loan.due_at`) backfilled, nicht
aus einer späteren verlängerten Fälligkeit.

Nur explizit als `legacy_reminder` markierte gültige wartende #87-Alt-Aufträge bleiben ohne neue Payload-Zeitfelder zustellbar; neue #88-Slots benötigen die
Zeitfelder immer, überholte/terminale Aufträge werden nicht wiederbelebt.

`LoanEvent.action` ergänzt `due_soon_reminder`.

`EquipmentReminderSettings` ist Singleton id=1 mit `due_soon_hours` (Default 24, Constraint 1–168), `overdue_repeat_days` (Default 7, Constraint 1–30),
Revision, `updated_by`, `updated_at`; `EquipmentReminderSettingsAudit` speichert Akteur, Revision (unique), Vorher/Nachher, geänderte Felder und Zeit.

`EquipmentExportRun` auditiert erfolgreiche CSV-POST-Exporte ohne Suchtext/PII (Akteur, Art `inventory`/`loans`, Zeilenzahl, Spalten-Allowlist, gefiltert/Status).

Additive Migration; Reverse-Guard verweigert Rückbau bei Einstellungen/Audit/Export-Audit/Fälligkeitserinnerungen/`due_soon_reminder`-Leihhistorie, nicht als
Legacy markierten #88-Überfälligkeitserinnerungen oder mehreren/abweichenden Überfälligkeitserinnerungen; eine einzelne bestehende #87-Meldung bleibt erhalten
und behält ihre Legacy-Herkunft beim erneuten Upgrade.

Die Übersichtsstatus `unclear`/„Belegung nicht sichtbar“ sind abgeleitete Anzeigezustände, kein neuer Gerätestatus.

#88 Export/Audit: `EquipmentExportRun` ist die einzige minimierte Export-Audittabelle (in `equipment.0003`, keine weitere Migration); die bestehenden
`EquipmentAudit`-Sichten mit Typ-/Asset-/Reservierungs-/Leih-Scope bleiben unverändert maßgeblich. Exporte sind CSRF-geschützte POST-Formulare/Endpunkte (GET
bleibt lesend), ohne neue Permission-Codes; Suchtext und personenbezogene Werte werden nicht im Export-Audit gespeichert. Für `EquipmentExportRun` existiert in
diesem Batch bewusst kein UI-/HTTP-Lesepfad; eine spätere berechtigte Audit-Sicht muss eigenen Scope/MFA erhalten.

#89/#76 `accounts.0029_remove_membership_types_approve`: entfernt den früheren inaktiven Altcode `membership_types.approve` vor Go-live aus Permission-Katalog,
Rollenverwaltung sowie den Check-Constraints `accounts_role_permission_known`/`accounts_direct_permission_known` und bereinigt synthetische Rollen-/Direktrechte
und Delegationslisten mit diesem Code; `RoleAuditEvent` und übrige Rollendaten bleiben unverändert. `annualcycle.0004_remove_membership_types_approve` entfernt
den Code aus `AnnualCycleStep.responsible_code` samt Constraint; Entwürfe mit bestehender verantwortlicher Rolle werden auf leeren Code bereinigt,
aktive/abgelöste Altpläne oder Entwürfe ohne Rolle brechen fail-closed ab. Beide Migrationen stellen beim Rückbau nur die vorherigen Schema-Constraints her und
holen keine Daten zurück.

## Rundschreiben (`circulars`, #48)

Siehe Abschnitt „#48 Rundschreiben“ oben (Migration `accounts.0026`, `notifications.0006`, `circulars.0001_initial`). Alle Migrationen sind additiv bzw. reverse-sicher; bestehende Präferenzzeilen/-ereignisse, Rollen-/Einzelrechte und Mitgliedsdaten werden nicht gelöscht oder still überschrieben. Bestätigte
Rundschreiben/Snapshots sind unveränderlich; ein Rückbau der App-Migration wird bei vorhandenen Rundschreibendaten verweigert.

## EPIC-08 Sammelbestellungen (`orders`, #53–#57)

- `orders.0001_initial` (additive, eigene App, keine Änderung bestehender Migrationen; Stand des vorherigen Kandidaten bleibt unverändert) und
  `orders.0002_submission_digest_constraints` (additive Upgrade-Migration: nullable `Order.submission_digest` für Altbestellungen NULL, Remove/Add der drei
  CheckConstraints mit expliziten `__isnull=False`-Bedingungen; Reverse-Guard gegen Datenverlust, stellt alte Constraints wieder her): `ProductCategory`,
  `Unit`, `Supplier` und `Product` (frei pflegbar, case-insensitive eindeutige Namen, Aktivstatus, Revision, Audit); `Campaign` (Titel, Beschreibung,
  Sichtbarkeit `members`/`board`, Status `draft`/`open`/`closed`/`fulfilling`/`completed`/`cancelled`, Preismodell `fixed`/`variable`, halboffenes
  Bestellfenster `[order_opens_at, order_closes_at)`, Zahlungsfälligkeit `fixed_date` mit `payment_due_on` oder `days_after_confirmation` mit `payment_due_days`
  1–3650, `prices_finalized_at`, Stornogrund, Revision); `CampaignProduct` (Fixpreis für `fixed` oder Staffeln für `variable`, Mindest-/Höchstmenge je
  Bestellung, Sortierposition, unveränderlicher Endpreis `final_unit_price_cents` und Endmenge `final_total_quantity` nach Preisfeststellung) mit
  `CampaignProductTier` (eindeutige Mindestmengen ab 1, positive Cent-Preise, höchste erfüllte Staffel zählt); `Order` (UUID, eindeutige `order_number`,
  Mitglied/Kampagne PROTECT, Status `reserved`/`confirmed`/`fulfilled`/`cancelled`, getrennter Abholstatus `not_ready`/`ready`/`collected`, Quelle
  `member`/`offline`, eindeutige optionale `submission_id` und unveränderlicher, für Altbestellungen NULL-basierter `submission_digest` des ursprünglichen
  Submission-Payloads für idempotente Abschlüsse, nullable Gesamtbetrag/Fälligkeit/Forderungsbindung bis zur Verbindlichkeit, getrennte
  Bestätigungs-/Stornierungs-/Abholpaare, Revision); `OrderItem` (unveränderlicher Produkt-/Kategorie-/Lieferanten-/Einheiten-Snapshot, positive Menge, nullable
  Preis/Summe bis zur Verbindlichkeit, DB-CheckConstraint nur vollständig beide NULL oder beide gesetzt; bestätigte Order-/OrderItem-Snapshots und finalisierte
  CampaignProduct-Endpreise/-mengen sind über Modell-/QuerySet- (`save`/`delete`/`update`/`bulk_update`, kein neues Item an gesperrter Bestellung) und
  Servicepfad unveränderlich; DB-CheckConstraints erzwingen vollständige NULL/Nicht-NULL-Paare für `payment_due_days`, Endpreis/-menge und
  Positionspreis/-summe; Aggregationsgruppierung/CSV verwenden historische OrderItem-Snapshot-Dimensionen); append-only `OrderAudit` (Akteur, Kampagne/Order,
  Aktion, JSON-Details, unveränderlich gegen Update/Delete) und minimiertes `OrderExportRun` (nur Aggregations-CSV, Zeilenzahl/Spalten/Kampagnenfilter/Akteur,
  keine PII/Suchtexte).
  - Mitglieder/Kampagnen/Forderungen werden nicht gelöscht (PROTECT).
  - Bestätigte Bestellungen speichern Preis/Menge unveränderlich; eine Forderung wird ausschließlich über `payments.ledger` mit stabiler Quelle
    `orders:order`/Referenz `order_number` erzeugt; Storno einer verbindlichen Bestellung ergänzt atomar eine unveränderliche `ReceivableAdjustment`
    (`orders:cancel`/`order_number`), keine automatische Erstattung/Auszahlung.
  - Der Reverse-Guard verweigert den Rückbau, solange Bestell-, Kampagnen-, Katalog-, Audit- oder Exportdaten existieren.

## EPIC-10 Lieferantenbestellung, Wareneingang und Abholung (`fulfillment`, #64/#65)

- Additive App `fulfillment` mit Migration `0001_initial` (Abhängigkeit `orders.0002_submission_digest_constraints`, Auth-User; keine Änderung bestehender
  Migrationen), additiver `0002_goodsreceiptline_kind_constraints` (Backfill der Positionsbelegart aus `GoodsReceipt.kind`, Prüfung auf unvereinbare Altdaten,
  DB-CheckConstraints `fulfillment_receipt_line_kind_quantity` und `fulfillment_so_version_reason`) sowie additiver
  `0003_orderpickuplegacy_ordernotice_close_reason_and_more` (`OrderPickupLegacy`-Tabelle und Backfill für vollständig abgeholte Bestellungen ohne Abholbelege,
  `OrderNotice.close_reason` mit Backfill aus Abschluss-Audits, Neubewertung bestehender `lines_digest` ohne Zahlungsanteil, Bereinigung inkonsistenter
  `SupplierOrder.supplier`-FKs, DB-Insert-Trigger für Belegart-/Bestellzuordnung und aggregierte Nichtnegativität). Reverse-Guards verweigern den Rückbau bei
  vorhandenen Fulfillment-Daten.
- `SupplierOrder` (UUID, PROTECT auf `orders.Campaign`/optional `orders.Supplier`, `supplier_name`-Snapshot, eindeutige `order_number`, `version` mit
  eindeutiger Kombination Kampagne/Lieferant/Version, `version_reason`, eindeutige `submission_id`, `submission_digest`/`lines_digest`,
  `confirmed_by`/`confirmed_at`) und `SupplierOrderLine` (PROTECT auf `SupplierOrder`/`CampaignProduct`, historische
  Produkt-/Kategorie-/Lieferant-/Einheiten-Snapshots, `ordered_quantity`, `paid_quantity`, `unpaid_quantity` mit DB-Check `paid+unpaid=ordered` und
  Positivgrenzen). Bestätigte Bestellungen/Positionen sind auf Modell-/QuerySet-Pfad unveränderlich.
- `SupplierOrderCorrection`/`SupplierOrderCorrectionLine` (unveränderliche Korrekturen mit Pflichtgrund, Akteur, Zeit, eindeutiger `submission_id`/Digest,
  signierter nichtnull `quantity_delta`; Originalposition bleibt unverändert) und `GoodsReceipt`/`GoodsReceiptLine` (unveränderliche Wareneingangs- und
  Korrekturbelege, `kind=receipt/correction`, Positionszeile mit derselben Belegart für die DB-Prüfung, Pflichtgrund nur bei Korrektur, eindeutige
  `submission_id`/Digest, `quantity_delta` in Grenzen; DB-CheckConstraint: normale Wareneingangszeilen nicht negativ, Korrekturzeilen ungleich 0; Korrekturen
  können die aggregierte Menge nicht negativ machen). `SupplierOrder.version > 1` erfordert per DB-CheckConstraint einen nichtleeren `version_reason`.
- `OrderPickup`/`OrderPickupLine` (unveränderliche Abhol- und Korrekturbelege je Bestellung/OrderItem, `kind=handover/correction`, Pflichtgrund bei Korrektur,
  eindeutige `submission_id`/Digest, `quantity_delta`; normale Übergabe begrenzt auf bestellte Menge, ausdrückliche Korrektur kann berichtigen/Überabholung
  dokumentieren/wieder öffnen; `OrderItem`-Snapshots bleiben unverändert).
- `OrderNotice` (maximal eine `pickup_ready`-Benachrichtigung je Bestellung, `recipient_kind=member/manager`, `state=pending/done`, Revision, eindeutige
  `mail_event`-UUID, terminale `mail_state`/`mail_error`, `close_reason=manual/order_cancelled/pickup_completed` für konsistente Wiederöffnungsanzeige,
  Abschlussnachweis/Akteur/Zeit; manueller Bestellwart-Fallback ohne Mailauftrag). `OrderPickupLegacy` (explizite unveränderliche Kennzeichnung vor #65
  vollständig abgeholter Bestellungen ohne erfundene Einzelbelege; Projektion „Abholung vor #65 dokumentiert“, Korrekturen rechnen gegen die übernommene
  Bestellmenge). `FulfillmentAudit` append-only (Akteur, Kampagne, optional SupplierOrder, Aktion, JSON-Details, Zeit). `FulfillmentExportRun` minimiertes
  Export-Audit (Art, SupplierOrder, Zeilenzahl, Spalten, Akteur, Zeit; keine PII/Suchtexte).
- Outbox-Integration: Mail-Kind `order_pickup_ready` nutzt die bestehende verschlüsselte Outbox, `delivery_allowed`-Revalidierung
  (Notice/Bestellung/Mitglied/Adresse/Kontext), Restore-Fence/Transportgate/Retry/Terminalstatus und `retain_terminal_history` in `OrderNotice`; keine neuen
  Provider oder echten Mails.

## Manuelle Kasse, Kassierer-Dashboard und Finanzexport (#66/#66-cash/#67)

- `accounts.0027_payments_export_permission`: neues globales privilegiertes Collection-Recht `payments.export` (keine Objekt-Scopes, keine automatische Vergabe;
  Reverse-Guard schützt vergebene Direkt-/Rollenrechte).
- `cashbook.0001_initial` (additiv, abhängig von `accounts.0027` und `payments.0006`, Reverse-Guard gegen vorhandene Kassen-/Exportdaten),
  `cashbook.0002_cashbook_hardening` (additiv, Reverse-Guard; `opening_reference`, `CashPeriodEvent.reopens`, `CashLedgerLink` mit aktiven partiellen
  Unique-Constraints je Payment/Refund, Backfill, deferred Trigger für vollständige Transfer-Beinpaare) und `cashbook.0003_cashbook_referential_hardening`
  (additiv, Reverse-Guard; Upgrade-Validierung bestehender Transfer-/Ledger-Konsistenz fail-closed, verstärkte deferred Trigger mit altem/neuem Transferbezug
  bei UPDATE/DELETE sowie Ledger-Link-Konsistenztrigger für Payment-/Refund-Belege) sowie `cashbook.0004_cashbook_ledger_link_immutability` (additiv,
  Reverse-Guard; validiert bestehende Freigaben fail-closed und ergänzt BEFORE-Trigger für vollständig unveränderliche `CashLedgerLink`-Zeilen mit
  ausschließlich zulässiger einmaliger Freigabe NULL → exaktes Storno des verknüpften Belegs):
  - `CashAccount` (UUID, eindeutiger Name case-insensitive, `kind=bank/cash`, unveränderlicher Belegnachweis `opening_reference` und
    `opening_on`/`opening_cents` auch auf `bulk_update`-/`update_conflicts`-Pfad, Beschreibung, Aktivstatus, Revision, `submission_id`, Ersteller/Zeitstempel;
    nicht löschbar, sondern deaktivierbar).
  - `CashEntry` (unveränderlicher Beleg: Konto PROTECT, Buchungsdatum, positiver Centbetrag bis 10^12, Richtung `in/out`, Kategorie
    `income/expense/transfer/ledger_payment/ledger_refund/reversal`, eindeutige Belegnummer `KB-<Jahr>-<6-stellig>`, Referenz, Zweck, optionaler
    Zahler/Empfänger, Transfer-/Payment-/Refund-Bezug nullable PROTECT, `reversal_of`/`corrects` OneToOne self PROTECT, Grund, `submission_id` unique, Akteur,
    Zeitstempel; DB-CheckConstraints für Kategorie/Richtung/Belegpaare/Werte; Modell-/QuerySet-Unveränderlichkeit; `bulk_create` legt Ledger-Links atomar mit an
    und kann aktive Payment-/Refund-Duplikate nicht umgehen).
    - Aktive Ledger-Zuordnungen werden in `CashLedgerLink` geführt (OneToOne zum Beleg, Payment ODER Refund, `released_by` bei Storno; partielle
      Unique-Constraints für höchstens eine aktive Zuordnung je Payment/Refund; historische Originale bleiben erhalten, Neuzuordnung nach Storno möglich, aber
      nicht vor dem Storno-Buchungsdatum; Modell `save`/`delete` sowie QuerySet `update`/`bulk_update`/`bulk_create(update_conflicts)` vollständig blockiert,
      einmalige Freigabe nur über Storno-Dienst; deferred DB-Trigger erzwingen Beleg/Link-Übereinstimmung, BEFORE-Trigger schützt alle Felder inklusive
      `released_by` und akzeptiert nur das exakte Storno des verknüpften Belegs).
  - `CashTransfer` (unveränderliche Umbuchung zwischen zwei verschiedenen Konten mit Datum, Betrag, Referenz, Zweck, optionalem Storno-Bezug/Grund,
    `submission_id`, Akteur; erzeugt zwei verknüpfte `CashEntry`-Zeilen; deferred DB-Constraint-Trigger prüfen alten und neuen Bezug bei UPDATE/DELETE und
    verhindern einzelne/orphaned Transferbeine; Upgrade 0003 lehnt bestehende 0-/1-Bein-Fälle fail-closed ab).
  - `CashPeriodEvent` (append-only `close` mit Endbestand oder `reopen` mit Pflichtgrund und `reopens`-Bezug auf konkretes Abschlussereignis je Konto/Jahr;
    DB-CheckConstraints für Paarung/Reopen-Link; einheitlicher Sperrzustand = jüngstes Ereignis; Jahreskette sperrt Buchungen in abgeschlossenen und früheren
    Jahren).
  - `CashReconciliation` (unveränderlicher Kassenabgleich je Konto/Stichtag: Buchbestand Soll, tatsächlicher Bestand Ist, Differenz `Ist − Soll` als DB-Check, Pflichtgrund, `submission_id`, Akteur).
  - `CashAudit` (append-only Akteur/Konto/Beleg/Transfer/Aktion/Grund/JSON-Details/Zeit; keine Secrets/Rohdaten).
  - `FinanceExportRun` (minimiertes Export-Audit: Akteur, Format `csv/xlsx`, Jahr/Zeitraum/Konto, Zeilenzahl, Abschnittsnamen/-zahlen, gefiltert, Zeit; kein
    Dateiinhalt/PII; unveränderlich; Entstehung atomar mit dem Export im selben PostgreSQL-`REPEATABLE READ`-Snapshot).
- Fachliche Grenze: Ledger (`payments`) bleibt Quelle für Forderungen/Zahlungen/Zuordnungen/Guthaben/Spenden/Refund; Kasse führt tatsächliche
  Bestände/Bewegungen und dokumentiert Ledger-Bezüge nur eindeutig/getrennt, ohne automatische Buchung oder Doppelzählung. Details:
  `docs/FINANCE_CASHBOOK_IMPLEMENTATION.md`.
