from django import template
from django.core.exceptions import ValidationError
from django.template.defaultfilters import linebreaksbr
from django.utils.html import format_html

from website import richtext

register = template.Library()


@register.simple_tag
def render_content(payload):
    if "rich" in payload:
        try:
            return richtext.render_document(payload["rich"])
        except ValidationError:
            return format_html("<p>{}</p>", "Inhalt nicht verfügbar.")
    return format_html("<p>{}</p>", linebreaksbr(payload["body"], autoescape=True))
