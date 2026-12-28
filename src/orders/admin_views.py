"""Authorized administration for collective order campaigns (#53-#57).

All existing top-level names stay importable from this module. The HTTP view
groups live in focused ``orders.admin_*_views`` modules and URL patterns keep
resolving through this stable module.
"""
from .admin_aggregation_views import aggregation as aggregation
from .admin_aggregation_views import aggregation_export as aggregation_export
from .admin_campaign_views import _apply_campaign_action as _apply_campaign_action
from .admin_campaign_views import _campaign_form_data as _campaign_form_data
from .admin_campaign_views import _product_form_data as _product_form_data
from .admin_campaign_views import _run_campaign_status_action as _run_campaign_status_action
from .admin_campaign_views import campaign_create as campaign_create
from .admin_campaign_views import campaign_detail as campaign_detail
from .admin_campaign_views import campaign_edit as campaign_edit
from .admin_campaign_views import (
    campaign_finalization_preview as campaign_finalization_preview,
)
from .admin_campaign_views import campaign_list as campaign_list
from .admin_campaign_views import campaign_product_create as campaign_product_create
from .admin_campaign_views import campaign_product_edit as campaign_product_edit
from .admin_campaign_views import index as index
from .admin_catalog_views import _kind_or_404 as _kind_or_404
from .admin_catalog_views import catalog_create as catalog_create
from .admin_catalog_views import catalog_edit as catalog_edit
from .admin_catalog_views import catalog_list as catalog_list
from .admin_order_views import _admin_order_detail_context as _admin_order_detail_context
from .admin_order_views import _apply_order_action as _apply_order_action
from .admin_order_views import _attach_order_actor_labels as _attach_order_actor_labels
from .admin_order_views import _edit_preview_token as _edit_preview_token
from .admin_order_views import _initial_order_forms as _initial_order_forms
from .admin_order_views import _offline_cart as _offline_cart
from .admin_order_views import _offline_cart_post as _offline_cart_post
from .admin_order_views import _offline_replay_order as _offline_replay_order
from .admin_order_views import _offline_selection as _offline_selection
from .admin_order_views import _preview_response as _preview_response
from .admin_order_views import _render_offline_members as _render_offline_members
from .admin_order_views import _shortfall_form as _shortfall_form
from .admin_order_views import invoice as invoice
from .admin_order_views import order_create as order_create
from .admin_order_views import order_detail as order_detail
from .admin_order_views import order_edit as order_edit
from .admin_order_views import order_list as order_list
from .admin_view_common import DETAIL_PAGE_SIZE as DETAIL_PAGE_SIZE
from .admin_view_common import PAGE_SIZE as PAGE_SIZE
from .admin_view_common import _confirmed_form as _confirmed_form
from .admin_view_common import _require_global as _require_global
