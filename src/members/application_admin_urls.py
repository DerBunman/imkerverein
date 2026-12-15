from django.urls import path

from .application_views import review

app_name = "member_application_admin"
urlpatterns = [path("", review, name="index")]
