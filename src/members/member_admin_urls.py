from django.urls import path

from . import member_admin_views as views

app_name = "member_admin"
urlpatterns = [
    path("", views.index, name="index"),
    path("<uuid:key>/", views.detail, name="detail"),
    path("<uuid:key>/einladung/", views.invite, name="invite"),
]
