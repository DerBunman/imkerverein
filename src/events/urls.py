from django.urls import path

from . import views

app_name = "events"
urlpatterns = [
    path("", views.calendar, name="calendar"),
    path("anlegen/", views.create, name="create"),
    path("anlegen/serie/", views.create_series, name="create_series"),
    path("kalenderabo/", views.feed_settings, name="feed_settings"),
    path("zustellung/", views.manual_notices, name="manual_notices"),
    path("<uuid:event_id>/", views.detail, name="detail"),
    path("<uuid:event_id>/serie/", views.series_detail, name="series_detail"),
]
