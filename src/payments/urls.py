from django.urls import path

from fees import (
    account_views,
    association_views,
    membership_reports,
    payment_policy_views,
    reminder_views,
)

from . import (
    allocation_views,
    audit_views,
    cashier_views,
    credit_views,
    member_correction_views,
    preview_views,
    refund_views,
    views,
)

app_name = "payments"
urlpatterns = [
    path("", views.index, name="index"),
    path("dashboard/", cashier_views.cashier_dashboard, name="cashier_dashboard"),
    path("pruefung/", audit_views.overview, name="finance_audit"),
    path("export/", cashier_views.finance_export, name="finance_export"),
    path("zahlungserinnerungen/", reminder_views.index, name="fee_reminders"),
    path("beitragszahlungen/", payment_policy_views.index, name="fee_policy"),
    path("guthaben/", credit_views.index, name="credit"),
    path("verbandsabgaben/", association_views.index, name="association"),
    path("verbandsabgaben/<int:year>/mitgliedermeldung/", membership_reports.index, name="association_membership_report"),
    path(
        "verbandsabgaben/<int:year>/mitgliedermeldung/<int:report_id>/originalabgleich/",
        membership_reports.attest_legacy_report,
        name="association_report_attestation",
    ),
    path("verbandsabgaben/<int:year>/csv/", association_views.export, name="association_export"),
    path("verbandsabgaben/<int:year>/abgleich/", association_views.accountability, name="association_accountability"),
    path(
        "verbandsabgaben/<int:year>/abgleich/export/",
        association_views.accountability_export,
        name="association_accountability_export",
    ),
    path(
        "verbandsabgaben/<int:year>/nachweis/<int:evidence_id>/korrektur/",
        association_views.evidence_adjust,
        name="association_evidence_adjust",
    ),
    path("verbandsabgaben/<int:year>/position/<str:key>/", association_views.position, name="association_position"),
    path("abrechnung/<int:assessment_id>/pdf/", account_views.admin_pdf, name="assessment_pdf"),
    path("erfassen/", views.choose, name="choose"),
    path("erfassen/spende/", views.create, name="donation"),
    path("erfassen/spende/vorschau/", preview_views.booking, name="donation_preview"),
    path("erfassen/<uuid:member_id>/vorschau/", preview_views.booking, name="booking_preview"),
    path("erfassen/<uuid:member_id>/", views.create, name="create"),
    path("<int:payment_id>/", views.detail, name="detail"),
    path("<int:payment_id>/mitglied-korrigieren/", member_correction_views.choose, name="member_correction"),
    path("<int:payment_id>/mitglied-korrigieren/<uuid:member_id>/",
         member_correction_views.confirm, name="member_correction_confirm"),
    path("<int:payment_id>/rueckbuchung/", refund_views.create, name="refund"),
    path("<int:payment_id>/rueckbuchung/vorschau/", preview_views.refund, name="refund_preview"),
    path("<int:payment_id>/zuordnung/<str:action>/vorschau/", preview_views.allocation, name="allocation_preview"),
    path("<int:payment_id>/zuordnung/<str:action>/", allocation_views.edit, name="allocation_edit"),
]
