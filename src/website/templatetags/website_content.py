from django import template
from django.core.exceptions import ValidationError
from django.template.defaultfilters import linebreaksbr
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from website import cms, media, richtext
from website.models import MediaAsset

register = template.Library()


@register.simple_tag(takes_context=True)
def render_content(context, payload, key=None):
    key = key or context.get("content_key")
    revision = context.get("preview_revision")
    preview_id = revision.pk if revision and revision.document_id == key else None
    if "rich" in payload:
        try:
            content = richtext.render_document(
                payload["rich"], key=key, preview_id=preview_id,
                internal=context.get("internal_content", False), request=context.get("request"),
                source_audience=payload.get("audience", "public"),
            )
        except ValidationError:
            return format_html("<p>{}</p>", "Inhalt nicht verfügbar.")
    else:
        content = format_html("<p>{}</p>", linebreaksbr(payload["body"], autoescape=True))
    downloads = attachment_list(payload, key, preview_id=preview_id,
                                internal=context.get("internal_content", False))
    return format_html("{}{}", content, downloads)


def attachment_list(payload, key, *, preview_id=None, internal=False):
    ids = payload.get("attachments", [])
    if not ids or not key:
        return ""
    assets = {str(asset.pk): asset for asset in MediaAsset.objects.filter(
        pk__in=ids, document_id=key, audience=payload.get("audience", "public"), suffix="pdf",
    )}
    links = format_html_join("", '<li><a href="{}">{}</a> <small>PDF · {} KiB</small></li>', (
        (media.url(key, asset.pk, preview_id=preview_id, internal=internal),
         asset.alt or "PDF-Dokument", f"{asset.size / 1024:.0f}")
        for asset_id in ids if (asset := assets.get(asset_id)) is not None
    ))
    if not links:
        return ""
    return format_html('<section class="content-attachments" aria-label="Anhänge"><h3>Anhänge</h3><ul>{}</ul></section>', links)


@register.simple_tag(takes_context=True)
def render_cover(context, payload, key=None):
    if not payload:
        return ""
    key = key or context.get("content_key")
    revision = context.get("preview_revision")
    preview_id = revision.pk if revision and revision.document_id == key else None
    image = media.cover_asset(key, payload, preview_id=preview_id,
                              internal=context.get("internal_content", False))
    if image is None:
        return ""
    caption = format_html("<figcaption>{}</figcaption>", image["caption"]) if image["caption"] else ""
    responsive = format_html(' srcset="{}" sizes="(max-width: 800px) 100vw, 800px"', image["srcset"]) if image["srcset"] else ""
    return format_html('<figure class="content-cover"><img src="{}" alt="{}" width="{}" height="{}"{}>{}</figure>',
                       image["url"], image["alt"], image["width"], image["height"], responsive, caption)


@register.inclusion_tag("website/components/content_edit_link.html", takes_context=True)
def content_edit_link(context, key, label="Bearbeiten"):
    """Read-only shortcut, never an authorization boundary.

    Use the same object and historical-audience checks as the editor, and
    reuse the decision only within this rendering request.
    """
    request = context.get("request")
    if (request is None or not request.user.is_authenticated
            or context.get("draft_preview") or not isinstance(key, str)):
        return {}
    if key != "identity" and not cms.request_known_key(request, key):
        return {}
    cache = getattr(request, "_content_edit_links", None)
    if cache is None:
        cache = request._content_edit_links = {}
    if key not in cache:
        if key == "identity":
            cache[key] = (reverse("website:identity")
                          if cms.can_manage_identity(request, write=True) else "")
        else:
            cache[key] = (reverse("website:cms_edit", kwargs={"key": key})
                          if cms.authorized(request, key, write=True) else "")
    return {"edit_url": cache[key], "edit_label": label}


@register.simple_tag(takes_context=True)
def public_downloads_available(context):
    """Expose the navigation link only for an available published page."""
    return cms.published_payload("downloads", request=context.get("request")) is not None


@register.simple_tag(takes_context=True)
def public_custom_menu(context):
    return [(key, payload["title"]) for key, payload in cms.public_custom_pages(context.get("request"))
            if payload["show_in_menu"]]
