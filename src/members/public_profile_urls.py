from django.urls import path

from . import public_profile_views as views

app_name = "public_profiles"
urlpatterns = [
    path("", views.directory, name="directory"),
    path("<uuid:key>/", views.detail, name="detail"),
    path("<uuid:key>/bild/", views.image, name="image"),
]
