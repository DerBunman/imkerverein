from django.urls import path

from .application_views import review
from .member_admin_views import decide

app_name = "member_application_admin"
urlpatterns = [path("", review, name="index"), path("<uuid:key>/entscheidung/", decide, name="decide")]
