"""Transactional domain services for supplier orders, receipts and pickup (#64/#65).

This module is the stable public facade. Every write runs under the shared
``RoleControl`` lock, re-checks fresh campaign/member scopes, and writes
append-only audit evidence in the same transaction. Supplier orders, goods
receipts, corrections and pickups are append-only/immutable; confirmed
OrderItem snapshots are never edited. The implementation is split by
responsibility into focused ``services_*`` submodules; their names stay
re-exported here for existing callers and test seams.
"""
from uuid import uuid4

from . import services_supplier
from .services_common import (
    MAX_TEXT as MAX_TEXT,
)
from .services_common import (
    _as_uuid as _as_uuid,
)
from .services_common import (
    _audit as _audit,
)
from .services_common import (
    _clean_text as _clean_text,
)
from .services_common import (
    _digest as _digest,
)
from .services_common import (
    _entry_payload as _entry_payload,
)
from .services_common import (
    _iso as _iso,
)
from .services_common import (
    _lock_actor as _lock_actor,
)
from .services_common import (
    _member_details as _member_details,
)
from .services_common import (
    _order_audit as _order_audit,
)
from .services_common import (
    _quantity_int as _quantity_int,
)
from .services_common import (
    _require_reason as _require_reason,
)
from .services_common import (
    _required_submission_key as _required_submission_key,
)
from .services_common import (
    _submission_key as _submission_key,
)
from .services_common import (
    _validate_input_quantity as _validate_input_quantity,
)
from .services_notices import (
    NOTICE_CLOSE_REASONS as NOTICE_CLOSE_REASONS,
)
from .services_notices import (
    _check_manual_job as _check_manual_job,
)
from .services_notices import (
    _load_notice_locked as _load_notice_locked,
)
from .services_notices import (
    close_order_notices_locked as close_order_notices_locked,
)
from .services_notices import (
    complete_manual_notice as complete_manual_notice,
)
from .services_pickup import (
    _apply_pickup_transition as _apply_pickup_transition,
)
from .services_pickup import (
    _audit_pickup as _audit_pickup,
)
from .services_pickup import (
    _bump_order_campaign_revision as _bump_order_campaign_revision,
)
from .services_pickup import (
    _has_legacy_pickup as _has_legacy_pickup,
)
from .services_pickup import (
    _load_pickup_order_locked as _load_pickup_order_locked,
)
from .services_pickup import (
    _order_credited_quantities as _order_credited_quantities,
)
from .services_pickup import (
    _order_items_and_totals as _order_items_and_totals,
)
from .services_pickup import (
    _pickup_details as _pickup_details,
)
from .services_pickup import (
    _pickup_entries as _pickup_entries,
)
from .services_pickup import (
    _pickup_key as _pickup_key,
)
from .services_pickup import (
    _pickup_options as _pickup_options,
)
from .services_pickup import (
    _pickup_state as _pickup_state,
)
from .services_pickup import (
    _validate_correction_totals as _validate_correction_totals,
)
from .services_pickup import (
    _validate_handover_totals as _validate_handover_totals,
)
from .services_pickup import (
    correct_pickup as correct_pickup,
)
from .services_pickup import (
    order_remaining_pickup as order_remaining_pickup,
)
from .services_pickup import (
    record_full_pickup_locked as record_full_pickup_locked,
)
from .services_pickup import (
    record_pickup as record_pickup,
)
from .services_supplier import (
    MAX_SUPPLIER_ORDER_LINES as MAX_SUPPLIER_ORDER_LINES,
)
from .services_supplier import (
    SUPPLIER_ORDER_NUMBER_MAX_LENGTH as SUPPLIER_ORDER_NUMBER_MAX_LENGTH,
)
from .services_supplier import (
    _aggregated_supplier_lines as _aggregated_supplier_lines,
)
from .services_supplier import (
    _check_supplier_order_readiness as _check_supplier_order_readiness,
)
from .services_supplier import (
    _line_maps as _line_maps,
)
from .services_supplier import (
    _line_totals as _line_totals,
)
from .services_supplier import (
    _load_supplier_order_locked as _load_supplier_order_locked,
)
from .services_supplier import (
    _lock_campaign_for_order as _lock_campaign_for_order,
)
from .services_supplier import (
    _next_supplier_version as _next_supplier_version,
)
from .services_supplier import (
    _parse_entries as _parse_entries,
)
from .services_supplier import (
    _replayed_supplier_order as _replayed_supplier_order,
)
from .services_supplier import (
    _resolve_supplier as _resolve_supplier,
)
from .services_supplier import (
    _supplier_line_details as _supplier_line_details,
)
from .services_supplier import (
    _supplier_order_campaign_eligible as _supplier_order_campaign_eligible,
)
from .services_supplier import (
    _supplier_order_options as _supplier_order_options,
)
from .services_supplier import (
    correct_goods_receipt as correct_goods_receipt,
)
from .services_supplier import (
    correct_supplier_order as correct_supplier_order,
)
from .services_supplier import (
    create_supplier_order as create_supplier_order,
)
from .services_supplier import (
    record_goods_receipt as record_goods_receipt,
)


def _supplier_order_number(now):
    return services_supplier._supplier_order_number(now, uuid_factory=uuid4)
