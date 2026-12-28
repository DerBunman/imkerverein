"""Bounded read projections for equipment inventory, reservations and loans (#78/#87).

B06 transparency: active bound members see confirmed reservations and the
current/last borrower including address, locality and contact data in the
member catalog and asset detail. Otherwise scoped administrative views keep
their member object scopes; no birth dates, member numbers, bank data or login
metadata are projected. Cohesive selector modules are re-exported here for
compatible imports.
"""
from .selectors_admin import LOAN_COUNT_KEYS as LOAN_COUNT_KEYS
from .selectors_admin import LOAN_TRANSFER_COUNT_KEY as LOAN_TRANSFER_COUNT_KEY
from .selectors_admin import OLD_COUNT_KEYS as OLD_COUNT_KEYS
from .selectors_admin import _admin_loan_queryset as _admin_loan_queryset
from .selectors_admin import _admin_reservation_queryset as _admin_reservation_queryset
from .selectors_admin import _inventory_audit_filter as _inventory_audit_filter
from .selectors_admin import _notice_scope_parts as _notice_scope_parts
from .selectors_admin import _pending_equipment_counts as _pending_equipment_counts
from .selectors_admin import _pending_inventory_queryset as _pending_inventory_queryset
from .selectors_admin import active_loan_summary as active_loan_summary
from .selectors_admin import admin_loan_context as admin_loan_context
from .selectors_admin import admin_loans_export as admin_loans_export
from .selectors_admin import admin_loans_for_list as admin_loans_for_list
from .selectors_admin import admin_reservation as admin_reservation
from .selectors_admin import admin_reservations as admin_reservations
from .selectors_admin import audit_queryset as audit_queryset
from .selectors_admin import documented_notices as documented_notices
from .selectors_admin import equipment_pending_counts as equipment_pending_counts
from .selectors_admin import inventory_assets as inventory_assets
from .selectors_admin import inventory_changes as inventory_changes
from .selectors_admin import inventory_types as inventory_types
from .selectors_admin import issue_reservations as issue_reservations
from .selectors_admin import pending_counts as pending_counts
from .selectors_admin import pending_inventory_changes as pending_inventory_changes
from .selectors_admin import pending_loan_counts as pending_loan_counts
from .selectors_admin import published_changes as published_changes
from .selectors_admin import scoped_issue_assets as scoped_issue_assets
from .selectors_admin import visible_notices as visible_notices
from .selectors_catalog import _catalog_reservations as _catalog_reservations
from .selectors_catalog import _loan_transparency as _loan_transparency
from .selectors_catalog import _member_active as _member_active
from .selectors_catalog import _public_contact as _public_contact
from .selectors_catalog import _reservations_by_asset as _reservations_by_asset
from .selectors_catalog import _transparency_members as _transparency_members
from .selectors_catalog import asset_confirmed_reservations as asset_confirmed_reservations
from .selectors_catalog import asset_transparency as asset_transparency
from .selectors_catalog import catalog_access as catalog_access
from .selectors_catalog import catalog_assets as catalog_assets
from .selectors_catalog import catalog_projection as catalog_projection
from .selectors_common import CONFLICT_LIMIT as CONFLICT_LIMIT
from .selectors_common import INTERVAL_LIMIT as INTERVAL_LIMIT
from .selectors_common import PAGE_SIZE as PAGE_SIZE
from .selectors_common import _actionable_transfer_exists as _actionable_transfer_exists
from .selectors_common import _active_loans_batch as _active_loans_batch
from .selectors_common import _confirmed_reservation_ids_batch as _confirmed_reservation_ids_batch
from .selectors_common import _contact_for as _contact_for
from .selectors_common import _eligible_member_filter as _eligible_member_filter
from .selectors_common import _last_returned_loans_batch as _last_returned_loans_batch
from .selectors_common import _loan_asset_filter as _loan_asset_filter
from .selectors_common import _loan_manage_scope as _loan_manage_scope
from .selectors_common import _mail_href as _mail_href
from .selectors_common import _member_key as _member_key
from .selectors_common import _member_scope as _member_scope
from .selectors_common import _merged_blocked as _merged_blocked
from .selectors_common import _reservation_manage_scope as _reservation_manage_scope
from .selectors_common import _reservation_scope_filter as _reservation_scope_filter
from .selectors_common import _scope_uuids as _scope_uuids
from .selectors_common import _tel_href as _tel_href
from .selectors_common import _transfer_member_scope_filter as _transfer_member_scope_filter
from .selectors_common import asset_blocked_intervals as asset_blocked_intervals
from .selectors_common import asset_scope_filter as asset_scope_filter
from .selectors_common import blocked_intervals as blocked_intervals
from .selectors_common import confirmation_conflicts as confirmation_conflicts
from .selectors_common import confirmed_overlaps as confirmed_overlaps
from .selectors_common import effective_max_loan_days as effective_max_loan_days
from .selectors_common import has_confirmed_overlap as has_confirmed_overlap
from .selectors_common import inventory_types_for_scope as inventory_types_for_scope
from .selectors_common import member_scope_filter_from_scopes as member_scope_filter_from_scopes
from .selectors_common import scope_available as scope_available
from .selectors_common import scoped_assets as scoped_assets
from .selectors_common import scoped_assets_qs as scoped_assets_qs
from .selectors_common import type_scope_filter as type_scope_filter
from .selectors_member import eligible_transfer_targets as eligible_transfer_targets
from .selectors_member import loan_extension_approvable as loan_extension_approvable
from .selectors_member import member_can_cancel as member_can_cancel
from .selectors_member import member_can_extend as member_can_extend
from .selectors_member import member_can_extend_loan as member_can_extend_loan
from .selectors_member import own_loan as own_loan
from .selectors_member import own_loans as own_loans
from .selectors_member import own_reservation as own_reservation
from .selectors_member import own_reservations as own_reservations
from .selectors_member import reservation_linked_loan as reservation_linked_loan
from .selectors_overview import OCCUPANCY_STATUS_LABELS as OCCUPANCY_STATUS_LABELS
from .selectors_overview import OVERVIEW_FILTER_STATUSES as OVERVIEW_FILTER_STATUSES
from .selectors_overview import OVERVIEW_STATUS_LABELS as OVERVIEW_STATUS_LABELS
from .selectors_overview import OVERVIEW_STATUSES as OVERVIEW_STATUSES
from .selectors_overview import OVERVIEW_UNKNOWN_STATUS as OVERVIEW_UNKNOWN_STATUS
from .selectors_overview import RETURNS_PAGE_SIZE as RETURNS_PAGE_SIZE
from .selectors_overview import _loan_asset_coverage_filter as _loan_asset_coverage_filter
from .selectors_overview import _overview_annotated_assets as _overview_annotated_assets
from .selectors_overview import _overview_base_assets as _overview_base_assets
from .selectors_overview import _overview_metric_counts as _overview_metric_counts
from .selectors_overview import _overview_returns as _overview_returns
from .selectors_overview import (
    _reservation_asset_coverage_filter as _reservation_asset_coverage_filter,
)
from .selectors_overview import (
    _reservation_scope_filter_for_assets as _reservation_scope_filter_for_assets,
)
from .selectors_overview import _union_asset_scope as _union_asset_scope
from .selectors_overview import admin_inventory_export_assets as admin_inventory_export_assets
from .selectors_overview import admin_overview as admin_overview
from .selectors_overview import annotate_search_assets as annotate_search_assets
from .selectors_overview import overview_occupancy_status as overview_occupancy_status
from .selectors_overview import overview_search_filter as overview_search_filter
from .selectors_overview import overview_status_counts as overview_status_counts
from .selectors_transfers import (
    _actionable_member_transfer_queryset as _actionable_member_transfer_queryset,
)
from .selectors_transfers import _member_loan_filter as _member_loan_filter
from .selectors_transfers import _open_transfer_exists as _open_transfer_exists
from .selectors_transfers import incoming_transfers as incoming_transfers
from .selectors_transfers import loan_approved_transfers as loan_approved_transfers
from .selectors_transfers import loan_events as loan_events
from .selectors_transfers import loan_events_for_member as loan_events_for_member
from .selectors_transfers import loan_original_borrower_id as loan_original_borrower_id
from .selectors_transfers import loan_transfers as loan_transfers
from .selectors_transfers import member_loan_extensions as member_loan_extensions
from .selectors_transfers import member_loan_role as member_loan_role
from .selectors_transfers import member_responsibility_intervals as member_responsibility_intervals
from .selectors_transfers import open_loan_transfer as open_loan_transfer
from .selectors_transfers import (
    pending_member_transfer_count_for_user as pending_member_transfer_count_for_user,
)
