from django.urls import path

from . import application_views as views

app_name = "member_applications"
urlpatterns = [
    path("", views.apply, name="apply"),
    path("eingegangen/", views.submitted, name="submitted"),
    path("link/<str:token>/", views.open_link, name="link"),
    path("bestaetigen/", views.confirm, name="confirm"),
    path("bestaetigt/", views.confirmed, name="confirmed"),
]
