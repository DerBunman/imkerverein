from django.urls import path

from notifications import contact_settings

from . import cms_views, contact, media_views, views

app_name = "website"
urlpatterns = [
    path("", views.home, name="home"),
    path("kontakt/", contact.contact_form, name="contact_form"),
    path("design/vorschau/", views.preview, name="preview"),
    path("favicon.svg", views.favicon, name="favicon"),
    path("verein/<str:key>/", views.page, name="page"),
    path("verwaltung/webseite/", cms_views.overview, name="cms"),
    path("verwaltung/editor.js", cms_views.editor_asset, name="editor_asset"),
    path("verwaltung/linkziele/<str:key>/", cms_views.editor_targets, name="editor_targets"),
    path("verwaltung/linkpruefung/<str:key>/", cms_views.editor_link_check, name="editor_link_check"),
    path("verwaltung/editor-lizenzen.txt", cms_views.editor_asset, {"licenses": True}, name="editor_licenses"),
    path("verwaltung/medien/<str:key>/hochladen/", media_views.upload, name="media_upload"),
    path("verwaltung/medien/<str:key>/anhaenge/hochladen/", media_views.upload_attachment, name="attachment_upload"),
    path("verwaltung/medien/theme/<uuid:asset_id>/loeschen/", media_views.delete_theme_asset, name="theme_asset_delete"),
    path("verwaltung/medien/<str:key>/<uuid:asset_id>/", media_views.editor, name="media_editor"),
    path("verwaltung/medien/<str:key>/vorschau/<int:revision_id>/<uuid:asset_id>/", media_views.preview, name="media_preview"),
    path("medien/<str:key>/<uuid:asset_id>/", media_views.published, name="media_public"),
    path("interne-medien/<str:key>/<uuid:asset_id>/", media_views.published, {"internal": True}, name="media_internal"),
    path("verwaltung/nachrichten/", cms_views.news_admin, name="news_admin"),
    path("verwaltung/nachrichten/anlegen/", cms_views.news_create, name="news_create"),
    path("verwaltung/nachrichten/<str:key>/archivieren/", cms_views.news_archive, name="news_archive"),
    path("verwaltung/nachrichten/<str:key>/verwerfen/", cms_views.news_discard, name="news_discard"),
    path("nachrichten/", views.news_list, name="news_list"),
    path("nachrichten/<str:key>/", views.news_detail, name="news_detail"),
    path("interne-downloads/", views.internal_downloads, name="internal_downloads"),
    path("interne-nachrichten/", views.news_list, {"internal": True}, name="news_internal"),
    path("interne-nachrichten/<str:key>/", views.news_detail, {"internal": True}, name="news_internal_detail"),
    path("verwaltung/webseite/kontakteinstellungen/", contact_settings.edit, name="contact_settings"),
    path("verwaltung/webseite/vereinsidentitaet/", cms_views.identity, name="identity"),
    path("verwaltung/webseite/anlegen/", cms_views.page_create, name="cms_page_create"),
    path("verwaltung/webseite/<str:key>/", cms_views.edit, name="cms_edit"),
    path("verwaltung/webseite/<str:key>/zuruecknehmen/", cms_views.page_unpublish, name="cms_page_unpublish"),
    path("verwaltung/webseite/<str:key>/archivieren/", cms_views.page_archive, name="cms_page_archive"),
    path("verwaltung/webseite/<str:key>/reaktivieren/", cms_views.page_archive, {"archived": False}, name="cms_page_reactivate"),
    path("verwaltung/webseite/<str:key>/veroeffentlichen/", cms_views.publish, name="cms_publish"),
    path("verwaltung/webseite/<str:key>/wiederherstellen/", cms_views.restore, name="cms_restore"),
    path("verwaltung/webseite/<str:key>/vorschau/<int:revision_id>/<str:layout>/", cms_views.preview, name="cms_preview"),
]
