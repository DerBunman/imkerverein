from django.urls import path

from . import cms_views, views

app_name = "website"
urlpatterns = [
    path("", views.home, name="home"),
    path("design/vorschau/", views.preview, name="preview"),
    path("favicon.svg", views.favicon, name="favicon"),
    path("verein/<str:key>/", views.page, name="page"),
    path("verwaltung/webseite/", cms_views.overview, name="cms"),
    path("verwaltung/editor.js", cms_views.editor_asset, name="editor_asset"),
    path("verwaltung/webseite/<str:key>/", cms_views.edit, name="cms_edit"),
    path("verwaltung/webseite/<str:key>/veroeffentlichen/", cms_views.publish, name="cms_publish"),
    path("verwaltung/webseite/<str:key>/wiederherstellen/", cms_views.restore, name="cms_restore"),
    path("verwaltung/webseite/<str:key>/vorschau/<int:revision_id>/<str:layout>/", cms_views.preview, name="cms_preview"),
]
