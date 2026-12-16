# Payment and collective orders
Sandbox only until human approval. Official references: https://developer.paypal.com/docs/api/orders/v2/ and https://developer.paypal.com/api/rest/webhooks/.

1. Admin drafts campaign, products, price mode, dates and rules; publish only validated data.
2. Member or authorized offline operator submits quantities. Backend checks eligibility, deadline and quantity limits inside transaction.
3. Fixed price: confirm order with immutable price snapshot and create receivable. Variable price: reserve quantities, close campaign, publish final price, request explicit confirmation before receivable and checkout.
4. Backend creates PayPal order with server-computed EUR total, unique internal reference and idempotency key. Browser approval is not payment confirmation.
5. Backend captures after approval; validate authoritative capture ID, amount, currency, merchant/payee and order mapping. Verify webhook signatures using official mechanism, persist unique event ID, process transactionally. Duplicate and out-of-order events must be safe.
6. Reconcile scheduled against provider; manual transfers/cash require authorization, reference and reason. Keep gross, fee, net and refund distinct. Never mark paid from redirect or unverified payload.
7. Close ordering, aggregate confirmed quantities per supplier/product (policy for unpaid orders agreed), track received and handed-over goods, export reconciliation.
8. Refunds/disputes/reversals: separate immutable records and audit, derive outstanding balance; partial refund and multiple attempts supported.

## State machines
Campaign: DRAFT -> OPEN -> CLOSED -> FULFILLING -> COMPLETED; CANCELLED under policy.
Order: RESERVED -> CONFIRMED -> FULFILLED; CANCELLED under policy; fixed-price may start CONFIRMED.
Payment attempt: PENDING -> PROCESSING -> PAID or FAILED/CANCELLED. PAID -> PARTIALLY_REFUNDED / REFUNDED / DISPUTED / REVERSED; authoritative reconciliation handles late events. Receivable balance derived from successful allocations minus reversals/refunds.
Pickup: NOT_READY -> READY -> COLLECTED; exceptions recorded.
Do not conflate states. Idempotency at provider requests, webhook inbox and ledger allocation. Invalid amount/payee/currency quarantined for review.

## Acceptance
Sandbox success/cancel/failure, invalid signature, duplicates, replay, out-of-order, concurrent capture, wrong amount/payee/currency, partial/full refunds, disputes and reconciliation discrepancy tested. No card data, secrets or production payment payloads logged. Verify actual fees and club account terms before activation.

## Annual fees integration
Payment and allocation services accept approved annual fee receivables as well as orders. Stable receivable keys prevent duplicate collection. Do not mutate approved assessments when rates or colony counts change; use separately approved adjustments. Member payments and external association remittances are different transactions; no automatic outbound transfer.

## Edge cases and module sequencing
#61 defines the provider-neutral receivable/ledger/allocation contract in v0.3; #94 and #54 depend on it. #59/#60/#63 qualify provider capture/replay in v1.2 after go-live. Manual receipts and corrections #62 in v0.3 do not depend on these adapters. Distinguish cancellation, short delivery, partial pickup, uncollected goods, partial refund, overpayment/unallocated credit and reversal; an authorized correction creates a separate event/adjustment, never edits confirmed snapshots. Specify technical state transitions, actor, quantities, balance and audit; implement explicit synthetic scenarios for unresolved variants. B05/B09 are decided by the board after integrated demonstration; block binding/live operation, not sandbox implementation. Requalify chosen policy before G3/G4. No automatic payout or forfeiture.

Fachregel B03/B05 (Auftraggeber 15.12.2026): alle Mitgliedschaftstypen sind grundsätzlich zur Sammelbestellung berechtigt; autorisierte Offline-Erfassung gleichwertig. Kein genereller Ausschluss aufgrund des Typs; Status, Objektberechtigung, Kampagnenfristen und noch zu klärende Auswirkungen ruhender Rechte separat prüfen. §2 der Satzung setzt Zweckbindung/Selbstlosigkeit und keinen wirtschaftlichen Geschäftsbetrieb voraus; konkrete steuerliche Einordnung und Bestell-/Zahlungskonditionen bleiben offene Fragen. Keine Live-Zahlungsfreigabe.

#61 Implementierungsgrenze: payments.captures nimmt ausschließlich zuvor autoritativ geprüfte Capture-Evidenz an und vergleicht sie mit einer serverseitig gespeicherten Erwartung. Keine Signaturverifikation, kein HTTP-Callback, keine Providerverbindung in diesem Modul. Unbekannte Zuordnung/abweichender Betrag, Währung oder Empfänger sowie kollidierende Referenzen werden quarantänisiert; ein später korrekt zugeordnetes Ereignis kann erneut verarbeitet werden. Keine automatische Auflösung der Prüfdatensätze; autorisierte Prüfung und Provider-Inbox sind spätere Arbeitspakete. Rückbuchung dokumentiert nur bereits nachgewiesenen Geldabfluss, niemals einen Auszahlungsauftrag. Der fachlich autorisierte Aufrufer entscheidet explizit, welche Forderungen wieder offen werden.

## Manuelle Erfassung – Fachservice
Der Zahlungseingang erhält eine technische eindeutige Referenz sowie das tatsächliche Zahlungsdatum (unabhängig vom Erfassungszeitpunkt), optionale Belegreferenz und bei Nichtmitgliedern optionalen Spendernamen. Historische Belege ohne bekanntes Datum behalten NULL; kein erfundenes Zahlungsdatum. Die atomare Ersterfassung akzeptiert explizite Zuordnungen zu maximal 100 Forderungen desselben Mitglieds; unzugeordnete Beträge bleiben Guthaben, Spendenanteile sind davon getrennt. Wiederholung derselben technischen Referenz und desselben Buchungsplans liefert denselben Beleg, abweichende Wiederholung schlägt fehl. Externe Belegreferenzen sind nicht generell eindeutig; keine automatische Zusammenführung. Keine Buchungsfreigabe im normalen Erfassungsvorgang, aber frische fachliche Berechtigungsprüfung durch den Portal-Aufrufer und lokale Testfreigabe erforderlich.

## Portal-Erfassung
Vereinsverwaltung → Finanzen: Liste und Belegansicht erfordern globales payments.read oder payments.manage, Erfassung ausschließlich globales payments.manage mit frischer MFA-/Accountprüfung und Transaktionssperre. Objektbezogene Einzelgrants werden nicht zu globalen Finanzrechten erweitert. Mitgliedersuche auf Name/Nummer beschränkt, Listen paginiert; keine Offenlegung von Adressen, Kontaktdaten oder Bankverbindungen. Forderungszuordnungen explizit mit Teilbeträgen; kein automatisch als bezahlt gesetzter Status. Nichtmitglieds-/anonyme Spende direkt erfassbar. Kein Handlungsbedarf allein durch freiwillig unzugeordnetes Guthaben; offene Beitragsforderungen und Rückbuchungs-/Korrekturoberflächen benötigen eigene geprüfte Aufgabenadapter. Vor Freigabe müssen lokale PostgreSQL-, Negativ-, Query-Wachstums- und manuelle UI-Tests bestanden sein.

Auftraggeber 16.12.2026: allgemeine Sammelbestellungen und Beitragszahlungen verwenden im MVP Überweisung/Barzahlung und manuelle Zuordnung. PayPal-Schritte gelten nur für das spätere optionale Provider-Modul; kein Bankimport für den Kassenabgleich vorausgesetzt. Vor Freigabe manuellen Ablauf vollständig testen.
