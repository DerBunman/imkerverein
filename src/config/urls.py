from django.urls import include, path

from events import views as event_views

from .views import health, ready

# Public design scaffold; privileged native Django admin stays unexposed.
urlpatterns = [
    path("konto/dokumente/", include("members.protected_document_urls")),
    path("konto/geraete/", include("equipment.urls")),
    path("konto/bestellungen/", include("orders.urls")),
    path("konto/", include("accounts.urls")),
    path("verwaltung/jahresablauf/", include("annualcycle.urls")),
    path("verwaltung/beitraege/", include("fees.urls")),
    path("verwaltung/finanzen/kasse/", include("cashbook.urls")),
    path("verwaltung/finanzen/", include("payments.urls")),
    path("verwaltung/geraete/", include("equipment.admin_urls")),
    path("verwaltung/bestellungen/abwicklung/", include("fulfillment.admin_urls")),
    path("verwaltung/bestellungen/", include("orders.admin_urls")),
    path("verwaltung/rundschreiben/", include("circulars.admin_urls")),
    path("verwaltung/termine/", include("events.urls")),
    path("verwaltung/mitgliedschaftstypen/", include("members.urls")),
    path("mitglieder/", include("members.public_profile_urls")),
    path("termine/", event_views.public_calendar, name="public_events"),
    path("termine/kalender.ics", event_views.public_feed, name="public_events_feed"),
    path("termine/abo/<str:token>/", event_views.private_feed, name="private_event_feed"),
    path("termine/<uuid:event_id>/", event_views.public_detail, name="public_event_detail"),
    path("mitglied-werden/", include("members.application_urls")),
    path("verwaltung/mitgliedsantraege/", include("members.application_admin_urls")),
    path("verwaltung/mitglieder/import/", include("members.import_urls")),
    path("verwaltung/mitglieder/", include("members.member_admin_urls")),
    path("healthz/", health, name="health"),
    path("readyz/", ready, name="ready"),
    path("", include("website.urls")),
]
