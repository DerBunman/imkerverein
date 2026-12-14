from django.urls import path

from . import views

app_name = "website"
urlpatterns = [
    path("", views.home, name="home"),
    path("design/vorschau/", views.preview, name="preview"),
    path("favicon.svg", views.favicon, name="favicon"),
]
