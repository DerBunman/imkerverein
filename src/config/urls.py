from django.urls import path

from .views import health, ready

# No admin/login routes before the identity and access-control epic.
urlpatterns = [
    path("healthz/", health, name="health"),
    path("readyz/", ready, name="ready"),
]
