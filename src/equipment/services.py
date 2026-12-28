"""Equipment services facade (#78/#87).

Every write is serialized under ``RoleControl`` and re-checks authorization,
object scope and revision inside the transaction. Concurrency is additionally
guarded by PostgreSQL exclusion constraints: exactly one of several parallel
confirmations/approvals wins, the others fail cleanly as validation errors.
Transactional operations are split into cohesive modules for inventory,
reservations, loans, member-to-member transfers and manual notices. Shared
locking, authorization, validation and audit helpers live in ``services_common``.
Existing imports from ``equipment.services`` remain available through this module.
"""
from .selectors import confirmation_conflicts as confirmation_conflicts
from .selectors import confirmed_overlaps as confirmed_overlaps
from .selectors import effective_max_loan_days as effective_max_loan_days
from .selectors import has_confirmed_overlap as has_confirmed_overlap
from .services_common import MAX_LOAN_DAYS as MAX_LOAN_DAYS
from .services_common import MAX_NUMBER_LENGTH as MAX_NUMBER_LENGTH
from .services_common import MAX_TEXT_LENGTH as MAX_TEXT_LENGTH
from .services_common import _actor as _actor
from .services_common import _audit as _audit
from .services_common import _check_duration as _check_duration
from .services_common import _check_loan_revision as _check_loan_revision
from .services_common import _check_revision as _check_revision
from .services_common import _clean_loan_text as _clean_loan_text
from .services_common import _load_loan_for_update as _load_loan_for_update
from .services_common import _loan_event as _loan_event
from .services_common import _member_scope as _member_scope
from .services_common import _require_issue as _require_issue
from .services_common import _require_loan_notice_manage as _require_loan_notice_manage
from .services_common import _require_member_eligible as _require_member_eligible
from .services_common import _require_reservation_manage as _require_reservation_manage
from .services_common import _require_return as _require_return
from .services_common import _validated_fields as _validated_fields
from .services_inventory import _checked_name as _checked_name
from .services_inventory import _checked_status as _checked_status
from .services_inventory import _validate_max_loan_days as _validate_max_loan_days
from .services_inventory import create_asset as create_asset
from .services_inventory import create_type as create_type
from .services_inventory import record_inventory_communication as record_inventory_communication
from .services_inventory import set_asset_status as set_asset_status
from .services_inventory import update_asset as update_asset
from .services_inventory import update_type as update_type
from .services_loans import _approve_loan_extension as _approve_loan_extension
from .services_loans import _check_issue_available as _check_issue_available
from .services_loans import _checked_extension_proposal as _checked_extension_proposal
from .services_loans import _clean_loan_texts as _clean_loan_texts
from .services_loans import _issue_asset as _issue_asset
from .services_loans import _issue_conflicts as _issue_conflicts
from .services_loans import _issue_member as _issue_member
from .services_loans import _issue_reservation as _issue_reservation
from .services_loans import _loan_duration_start as _loan_duration_start
from .services_loans import _record_loan_decision as _record_loan_decision
from .services_loans import _reject_loan_extension as _reject_loan_extension
from .services_loans import _require_loan_extension_base as _require_loan_extension_base
from .services_loans import _return_texts as _return_texts
from .services_loans import _save_issue_loan as _save_issue_loan
from .services_loans import _supersede_reservation_extensions as _supersede_reservation_extensions
from .services_loans import _supersede_return_obligations as _supersede_return_obligations
from .services_loans import _update_asset_condition as _update_asset_condition
from .services_loans import _validated_due_at as _validated_due_at
from .services_loans import decide_loan_extension as decide_loan_extension
from .services_loans import issue_loan as issue_loan
from .services_loans import request_loan_extension as request_loan_extension
from .services_loans import return_loan as return_loan
from .services_notices import _authorize_notice_completion as _authorize_notice_completion
from .services_notices import _check_manual_job as _check_manual_job
from .services_notices import _check_notice_current as _check_notice_current
from .services_notices import _load_notice_for_update as _load_notice_for_update
from .services_notices import record_manual_notice as record_manual_notice
from .services_reservations import _approve_extension as _approve_extension
from .services_reservations import _check_extension as _check_extension
from .services_reservations import _reject_extension as _reject_extension
from .services_reservations import _require_eligible as _require_eligible
from .services_reservations import _require_unused_reservation as _require_unused_reservation
from .services_reservations import _supersede_extensions as _supersede_extensions
from .services_reservations import _validate_interval as _validate_interval
from .services_reservations import cancel_own_reservation as cancel_own_reservation
from .services_reservations import cancel_reservation as cancel_reservation
from .services_reservations import confirm_reservation as confirm_reservation
from .services_reservations import create_offline_reservation as create_offline_reservation
from .services_reservations import decide_extension as decide_extension
from .services_reservations import reject_reservation as reject_reservation
from .services_reservations import request_extension as request_extension
from .services_reservations import request_reservation as request_reservation
from .services_transfers import _bump_loan_transfer_revision as _bump_loan_transfer_revision
from .services_transfers import _check_transfer_due as _check_transfer_due
from .services_transfers import _check_transfer_loan_link as _check_transfer_loan_link
from .services_transfers import _check_transfer_revision as _check_transfer_revision
from .services_transfers import _close_open_transfers as _close_open_transfers
from .services_transfers import _ensure_no_open_transfer as _ensure_no_open_transfer
from .services_transfers import (
    _invalidate_open_transfers_for_due_change as _invalidate_open_transfers_for_due_change,
)
from .services_transfers import _load_transfer_for_update as _load_transfer_for_update
from .services_transfers import _require_active_transfer_loan as _require_active_transfer_loan
from .services_transfers import _require_transfer_steward as _require_transfer_steward
from .services_transfers import _save_transfer as _save_transfer
from .services_transfers import _supersede_transfer_obligations as _supersede_transfer_obligations
from .services_transfers import _transfer_details as _transfer_details
from .services_transfers import accept_loan_transfer as accept_loan_transfer
from .services_transfers import cancel_loan_transfer as cancel_loan_transfer
from .services_transfers import confirm_loan_transfer_offline as confirm_loan_transfer_offline
from .services_transfers import decide_loan_transfer as decide_loan_transfer
from .services_transfers import record_phone_loan_transfer as record_phone_loan_transfer
from .services_transfers import reject_loan_transfer_by_target as reject_loan_transfer_by_target
from .services_transfers import report_loan_transfer as report_loan_transfer
