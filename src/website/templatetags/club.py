from django import template
from django.conf import settings

register = template.Library()


@register.simple_tag
def club_name():
    return settings.CLUB_NAME


@register.simple_tag
def club_tagline():
    return settings.CLUB_TAGLINE


@register.simple_tag
def club_home_eyebrow():
    return settings.CLUB_HOME_EYEBROW
