"""Import-surface, re-export and patch-seam regressions for split orders services."""
import hashlib
import json
from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.utils import timezone

from orders import (
    catalog,
    corrections,
    finalization,
    services,
    services_common,
    shortfall,
)

SERVICE_NAMES = (
    "CATALOG_LIMITS",
    "FINALIZATION_ACTIVE_STATUSES",
    "FINALIZATION_CSV_MAX_BYTES",
    "FINALIZATION_CSV_MAX_ROWS",
    "FINALIZATION_PREVIEW_MAX_AGE",
    "FINALIZATION_PREVIEW_ORDER_LIMIT",
    "FINALIZATION_PREVIEW_SALT",
    "MAX_CAMPAIGN_TITLE_LENGTH",
    "MAX_PAYMENT_DUE_DAYS",
    "MAX_PRODUCT_POSITION",
    "MAX_SHORTFALL_RELEASES",
    "MAX_TEXT",
    "ORDER_AMENDMENT_MAX_AGE",
    "ORDER_AMENDMENT_SALT",
    "ORDER_PREVIEW_MAX_AGE",
    "ORDER_PREVIEW_SALT",
    "SHORTFALL_RELEASE_MAX_AGE",
    "SHORTFALL_RELEASE_SALT",
    "_BLANK_QUANTITIES",
    "_OrderDraft",
    "_actor_member",
    "_amendment_preview_identity",
    "_apply_confirmed_correction",
    "_audit",
    "_aware_datetime",
    "_bump_campaign_revision",
    "_calculate_due",
    "_campaign_audit_snapshot",
    "_campaign_product_position",
    "_campaign_product_prices",
    "_campaign_product_quantities",
    "_campaign_product_snapshot",
    "_campaign_product_target",
    "_canonical_submission_quantities",
    "_catalog_product_relations",
    "_catalog_text",
    "_catalog_value_snapshot",
    "_catalog_values",
    "_clean_text",
    "_close_fulfillment_notices",
    "_complete_shortfall_locked",
    "_confirm_locked",
    "_confirm_reserved_order",
    "_confirmed_target_rows",
    "_consistent_read",
    "_create_order",
    "_ensure_campaign_product_unique",
    "_finalization_correction_delta_subquery",
    "_finalization_member_access",
    "_finalization_order_page",
    "_finalization_order_total",
    "_finalization_orders_digest",
    "_finalization_preconditions",
    "_finalization_preview_data",
    "_finalization_preview_data_unlocked",
    "_finalization_products",
    "_finalization_snapshot",
    "_finalization_snapshot_payload",
    "_finalization_token",
    "_fixed_prices",
    "_iso",
    "_item_details",
    "_item_values",
    "_items_details",
    "_iter_finalization_full_rows",
    "_load_order_locked",
    "_lock_actor",
    "_member_cancel_preconditions",
    "_member_cancel_receivable_adjustment",
    "_member_details",
    "_new_confirmed_order_item",
    "_new_order_number",
    "_normalize_items",
    "_offline_order_options",
    "_order_description",
    "_order_preview_payload",
    "_parse_confirmed_quantity",
    "_parse_order_quantity",
    "_parse_tiers",
    "_persist_order",
    "_prepare_order_member",
    "_replace_reserved_items",
    "_replay_existing",
    "_replayed_order",
    "_require_campaign_scope",
    "_require_global",
    "_require_member_scope",
    "_require_reason",
    "_shortfall_amounts",
    "_shortfall_completion_details",
    "_shortfall_entries",
    "_shortfall_existing_payload",
    "_shortfall_payload",
    "_shortfall_picked_quantities",
    "_shortfall_prepare",
    "_shortfall_release_identity",
    "_shortfall_release_plan",
    "_shortfall_release_token",
    "_submission_digest",
    "_submission_key",
    "_update_confirmed_fixed_order",
    "_update_confirmed_variable_order",
    "_uuid",
    "_validate_campaign_data",
    "_validate_campaign_product",
    "_validate_publishable_products",
    "_validated_line_quantity",
    "_verify_amendment_preview",
    "_verify_finalization_token",
    "_verify_order_preview_token",
    "_verify_shortfall_release_token",
    "add_campaign_product",
    "cancel_campaign",
    "cancel_offline_order",
    "cancel_own_order",
    "close_campaign",
    "complete_campaign",
    "confirm_offline_order",
    "confirm_own_order",
    "confirmed_order_preview",
    "create_campaign",
    "create_catalog",
    "create_offline_order",
    "create_own_order",
    "credit_shortfall",
    "finalization_preview_csv",
    "finalization_preview_page",
    "finalize_campaign_preview",
    "finalize_campaign_prices",
    "issue_order_preview_token",
    "mark_collected",
    "mark_pickup_ready",
    "order_amendment_preview",
    "publish_campaign",
    "remove_campaign_product",
    "replay_offline_order",
    "replay_own_order",
    "shortfall_credit_preview",
    "start_fulfilling",
    "update_campaign",
    "update_campaign_product",
    "update_catalog",
    "update_offline_order",
    "update_own_order",
)


def test_services_facade_reexports_original_surface():
    for name in SERVICE_NAMES:
        assert hasattr(services, name), name
    assert services.timezone is timezone
    assert services.create_catalog is catalog.create_catalog
    assert services.update_catalog is catalog.update_catalog
    assert services.finalize_campaign_preview is finalization.finalize_campaign_preview
    assert services.finalization_preview_page is finalization.finalization_preview_page
    assert services.finalization_preview_csv is finalization.finalization_preview_csv
    assert services.finalize_campaign_prices is finalization.finalize_campaign_prices
    assert services.shortfall_credit_preview is shortfall.shortfall_credit_preview
    assert services.credit_shortfall is shortfall.credit_shortfall
    assert services.order_amendment_preview is corrections.order_amendment_preview
    assert services.confirmed_order_preview is corrections.confirmed_order_preview
    assert services._lock_actor is services_common._lock_actor
    assert services._confirm_reserved_order is services_common._confirm_reserved_order
    assert services._finalization_products is finalization._finalization_products
    assert services.FINALIZATION_CSV_MAX_ROWS == 1000
    assert services.FINALIZATION_PREVIEW_ORDER_LIMIT == 100


def test_services_facade_keeps_finalization_patch_seams():
    sentinel = object()
    with (
        patch.object(services, "_finalization_products", sentinel),
        patch.object(services, "FINALIZATION_CSV_MAX_ROWS", 2),
        patch.object(services, "FINALIZATION_PREVIEW_ORDER_LIMIT", 7),
    ):
        assert finalization._service_module()._finalization_products is sentinel
        assert finalization._service_module().FINALIZATION_CSV_MAX_ROWS == 2
        assert finalization._service_module().FINALIZATION_PREVIEW_ORDER_LIMIT == 7
    assert services._finalization_products is finalization._finalization_products
    assert services.FINALIZATION_CSV_MAX_ROWS == 1000
    assert services.FINALIZATION_PREVIEW_ORDER_LIMIT == 100


def test_finalization_digest_serialization_is_canonical_and_shared():
    due_on = date(2026, 12, 31)
    rows = [
        {
            "order_id": "11111111-1111-1111-1111-111111111111",
            "member_id": "22222222-2222-2222-2222-222222222222",
            "order_number": "SB-1",
            "member_name": "Test Mitglied",
            "total_cents": 2000,
            "total_label": "20,00 €",
            "due_on": due_on,
            "due_on_label": "31.12.2026",
        },
        {
            "order_id": "33333333-3333-3333-3333-333333333333",
            "member_id": "44444444-4444-4444-4444-444444444444",
            "order_number": "SB-2",
            "member_name": "Zweites Mitglied",
            "total_cents": 12345,
            "total_label": "123,45 €",
            "due_on": date(2027, 1, 15),
            "due_on_label": "15.01.2027",
        },
    ]
    expected_payload = b"".join(
        json.dumps(
            [row["order_id"], row["member_id"], row["total_cents"], row["due_on"].isoformat()],
            separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8") + b"\n"
        for row in rows
    )
    expected_digest = hashlib.sha256(expected_payload).hexdigest()

    assert finalization._finalization_order_digest_bytes(rows[0]) == (
        expected_payload[:expected_payload.index(b"\n") + 1]
    )
    with patch.object(
        finalization, "_iter_finalization_full_rows", side_effect=lambda *a: iter(rows),
    ):
        digest, count, total = finalization._finalization_orders_digest(None, {}, due_on)
    assert (digest, count, total) == (expected_digest, 2, 14345)

    campaign = SimpleNamespace(
        pk=uuid4(), revision=4, price_mode="variable", status="closed",
        prices_finalized_at=None, title="Digest Test",
    )
    actor = SimpleNamespace(pk=uuid4())
    data = {
        "price_map": {},
        "snapshot": {"orders_digest": expected_digest, "orders_count": len(rows)},
        "today": due_on,
        "total_receivable_cents": sum(row["total_cents"] for row in rows),
    }

    class _CampaignQuerySet:
        def first(self):
            return campaign

    class _CampaignManager:
        @staticmethod
        def filter(**kwargs):
            assert kwargs == {"pk": campaign.pk}
            return _CampaignQuerySet()

    class _Campaign:
        objects = _CampaignManager()

    with (
        patch.object(finalization, "_consistent_read", return_value=nullcontext()),
        patch.object(finalization, "Campaign", _Campaign),
        patch.object(finalization.access, "actor", return_value=actor),
        patch.object(finalization.access, "can_manage_campaign_for", return_value=True),
        patch.object(finalization, "_finalization_snapshot", return_value=data),
        patch.object(finalization, "_calculate_due", return_value=due_on),
        patch.object(finalization, "_finalization_token", return_value="token"),
        patch.object(
            finalization, "_iter_finalization_full_rows", side_effect=lambda *a: iter(rows),
        ),
    ):
        csv_data = finalization.finalization_preview_csv(
            SimpleNamespace(), campaign.pk, campaign.revision,
        )
    assert csv_data["row_count"] == 2
    assert csv_data["snapshot"]["orders_digest"] == expected_digest
    assert csv_data["preview_token"] == "token"
