from django import template
from django.core.exceptions import ValidationError
from django.template.defaultfilters import linebreaksbr
from django.utils.html import format_html

from website import cms, media, news, richtext

register = template.Library()


@register.simple_tag(takes_context=True)
def render_content(context, payload, key=None):
    key = key or context.get("content_key")
    revision = context.get("preview_revision")
    preview_id = revision.pk if revision and revision.document_id == key else None
    if "rich" in payload:
        try:
            return richtext.render_document(
                payload["rich"], key=key, preview_id=preview_id,
                internal=context.get("internal_content", False), request=context.get("request"),
                source_audience=payload.get("audience", "public"),
            )
        except ValidationError:
            return format_html("<p>{}</p>", "Inhalt nicht verfügbar.")
    return format_html("<p>{}</p>", linebreaksbr(payload["body"], autoescape=True))


@register.simple_tag(takes_context=True)
def render_cover(context, payload, key=None):
    if not payload:
        return ""
    key = key or context.get("content_key")
    revision = context.get("preview_revision")
    preview_id = revision.pk if revision and revision.document_id == key else None
    is_news = cms.is_news(key)
    if is_news and preview_id is None:
        return ""
    if is_news:
        _, candidate = news.teaser(payload)
        if candidate is None:
            return ""
        payload = {**payload, "cover_image": candidate["id"]}
    image = media.cover_asset(key, payload, preview_id=preview_id,
                              internal=context.get("internal_content", False))
    if image is None:
        return ""
    if is_news:
        return format_html('<aside class="cover-teaser-preview"><strong>Vorschaubild für Nachrichtenlisten</strong>'
                           '<img src="{}" alt="{}"><small>Nicht Bestandteil des Artikels.</small></aside>',
                           image["url"], candidate.get("alt", image["alt"]))
    caption = format_html("<figcaption>{}</figcaption>", image["caption"]) if image["caption"] else ""
    return format_html('<figure class="content-cover"><img src="{}" alt="{}">{}</figure>',
                       image["url"], image["alt"], caption)
