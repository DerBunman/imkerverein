from django.urls import include, path

from .views import health, ready

# Public design scaffold; privileged native Django admin stays unexposed.
urlpatterns = [
    path("konto/dokumente/", include("members.protected_document_urls")),
    path("konto/", include("accounts.urls")),
    path("verwaltung/beitraege/", include("fees.urls")),
    path("verwaltung/finanzen/", include("payments.urls")),
    path("verwaltung/mitgliedschaftstypen/", include("members.urls")),
    path("mitglieder/", include("members.public_profile_urls")),
    path("mitglied-werden/", include("members.application_urls")),
    path("verwaltung/mitgliedsantraege/", include("members.application_admin_urls")),
    path("verwaltung/mitglieder/import/", include("members.import_urls")),
    path("verwaltung/mitglieder/", include("members.member_admin_urls")),
    path("healthz/", health, name="health"),
    path("readyz/", ready, name="ready"),
    path("", include("website.urls")),
]
