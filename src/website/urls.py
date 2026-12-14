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
    path("verwaltung/nachrichten/", cms_views.news_admin, name="news_admin"),
    path("verwaltung/nachrichten/anlegen/", cms_views.news_create, name="news_create"),
    path("verwaltung/nachrichten/<str:key>/archivieren/", cms_views.news_archive, name="news_archive"),
    path("nachrichten/", views.news_list, name="news_list"),
    path("nachrichten/<str:key>/", views.news_detail, name="news_detail"),
    path("interne-nachrichten/", views.news_list, {"internal": True}, name="news_internal"),
    path("interne-nachrichten/<str:key>/", views.news_detail, {"internal": True}, name="news_internal_detail"),
    path("verwaltung/webseite/<str:key>/", cms_views.edit, name="cms_edit"),
    path("verwaltung/webseite/<str:key>/veroeffentlichen/", cms_views.publish, name="cms_publish"),
    path("verwaltung/webseite/<str:key>/wiederherstellen/", cms_views.restore, name="cms_restore"),
    path("verwaltung/webseite/<str:key>/vorschau/<int:revision_id>/<str:layout>/", cms_views.preview, name="cms_preview"),
]
