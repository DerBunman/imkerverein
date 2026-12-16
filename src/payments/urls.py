from django.urls import path

from fees import association_views

from . import views

app_name = "payments"
urlpatterns = [
    path("", views.index, name="index"),
    path("verbandsabgaben/", association_views.index, name="association"),
    path("erfassen/", views.choose, name="choose"),
    path("erfassen/spende/", views.create, name="donation"),
    path("erfassen/<uuid:member_id>/", views.create, name="create"),
    path("<int:payment_id>/", views.detail, name="detail"),
]
