from django.urls import include, path

from .views import health, ready

# Public homepage and privileged admin routes are not implemented yet.
urlpatterns = [
    path("konto/", include("accounts.urls")),
    path("healthz/", health, name="health"),
    path("readyz/", ready, name="ready"),
]
