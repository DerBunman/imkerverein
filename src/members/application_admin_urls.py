from django.urls import path

from .application_views import resend, review
from .member_admin_views import decide

app_name = "member_application_admin"
urlpatterns = [
    path("", review, name="index"),
    path("<uuid:key>/entscheidung/", decide, name="decide"),
    path("<uuid:key>/bestaetigung-erneut-senden/", resend, name="resend"),
]
