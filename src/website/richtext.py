"""Bounded ProseMirror JSON allowlist; never render client HTML."""
import re
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import conditional_escape, format_html, format_html_join
from django.utils.safestring import SafeString

from events import links as event_links
from orders import links as order_links

from . import media

MAX_TEXT = 20000
MAX_NODES = 1200
MAX_DEPTH = 10
MAX_CLUB_LINKS = 32
MAX_MARKS = 5
PAGE_TARGETS = frozenset({"home", "about", "history", "goals", "board", "join", "contact", "downloads", "imprint", "privacy"})
# Server-owned functional destinations: label, route, availability guard.
# Register public functions here so editor and rendering share one allowlist.
ACTION_TARGETS = {
    "action:account": ("Mitgliederbereich", "accounts:home", "always"),
    "action:calendar": ("Terminkalender", "public_events", "events"),
    "action:contact": ("Kontaktformular", "website:contact_form", "contact"),
    "action:membership-application": ("Mitgliedsantrag stellen", "member_applications:apply", "application"),
}
TARGETS = frozenset({*ACTION_TARGETS, *(f"page:{key}" for key in PAGE_TARGETS)})
NEWS_TARGET = re.compile(r"news:news-[0-9a-f]{24}")
CUSTOM_PAGE_TARGET = re.compile(r"page:page-[a-z0-9](?:[a-z0-9-]{0,25}[a-z0-9])?")
EVENT_TARGET = event_links.EVENT_TARGET
EQUIPMENT_TARGET = "equipment:catalog"
BLOCKS = frozenset({"paragraph", "heading", "bulletList", "orderedList", "blockquote", "horizontalRule", "table", "mediaImage"})
INLINE = frozenset({"text", "hardBreak", "clubLink"})
MARKS = {"bold": "strong", "italic": "em", "strike": "s", "underline": "u"}


def invalid():
    raise ValidationError("Ungültiger oder nicht unterstützter formatierter Inhalt.")


def exact(value, allowed, required=()):
    if not isinstance(value, dict) or not set(value) <= set(allowed) or not set(required) <= set(value):
        invalid()


def checked_text(value, maximum, *, nonempty=False):
    if not isinstance(value, str) or len(value) > maximum or (nonempty and not value.strip()):
        invalid()
    if any((ord(char) < 32 and char not in "\n\r\t") or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        invalid()
    return value


def valid_target(value):
    return isinstance(value, str) and (value in TARGETS or value == EQUIPMENT_TARGET
                                       or NEWS_TARGET.fullmatch(value) is not None
                                       or CUSTOM_PAGE_TARGET.fullmatch(value) is not None
                                       or EVENT_TARGET.fullmatch(value) is not None
                                       or order_links.CAMPAIGN_TARGET.fullmatch(value) is not None)


def external_url(value):
    checked_text(value, 2048, nonempty=True)
    if any(char.isspace() or ord(char) < 33 for char in value) or "\\" in value:
        invalid()
    try:
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None or url.port not in (None, 443):
            invalid()
    except ValueError:
        invalid()
    return value


def validate_mark(mark):
    exact(mark, {"type", "attrs"}, {"type"})
    kind = mark["type"]
    if not isinstance(kind, str):
        invalid()
    if kind in MARKS:
        if mark.get("attrs", {}) != {}:
            invalid()
        return {"type": kind}
    if kind != "link":
        invalid()
    attrs = mark.get("attrs")
    exact(attrs, {"href", "target", "rel", "class", "title"}, {"href"})
    return {"type": "link", "attrs": {"href": external_url(attrs["href"])}}


class Validator:
    def __init__(self, *, enforce_link_limit=True):
        self.enforce_link_limit = enforce_link_limit
        self.nodes = 0
        self.text_length = 0
        self.club_links = 0

    def _add_text(self, length):
        self.text_length += length
        if self.text_length > MAX_TEXT:
            invalid()

    def _text(self, value):
        exact(value, {"type", "text", "marks"}, {"type", "text"})
        text = checked_text(value["text"], MAX_TEXT)
        if not text:
            invalid()
        self._add_text(len(text))
        marks = value.get("marks", [])
        if not isinstance(marks, list) or len(marks) > MAX_MARKS:
            invalid()
        marks = [validate_mark(mark) for mark in marks]
        if len({mark["type"] for mark in marks}) != len(marks):
            invalid()
        return {"type": "text", "text": text, **({"marks": marks} if marks else {})}

    def _image(self, value, attrs):
        exact(attrs, {"id", "alt", "caption"}, {"id", "alt", "caption"})
        asset_id = media.valid_id(attrs["id"])
        alt = checked_text(attrs["alt"], 240)
        caption = checked_text(attrs["caption"], 240)
        if value.get("content", []) != []:
            invalid()
        self._add_text(len(alt) + len(caption))
        return {"type": "mediaImage", "attrs": {"id": asset_id, "alt": alt, "caption": caption}}

    def _club_link(self, value, attrs):
        self.club_links += 1
        if self.enforce_link_limit and self.club_links > MAX_CLUB_LINKS:
            invalid()
        exact(attrs, {"target", "label", "button"}, {"target", "label", "button"})
        target = attrs["target"]
        if not valid_target(target) or type(attrs["button"]) is not bool:
            invalid()
        marks = value.get("marks", [])
        if not isinstance(marks, list) or len(marks) > MAX_MARKS:
            invalid()
        for mark in marks:
            validate_mark(mark)
        label = checked_text(attrs["label"], 120, nonempty=True)
        if value.get("content", []) != []:
            invalid()
        self._add_text(len(label))
        return {"type": "clubLink", "attrs": {"target": target, "label": label, "button": attrs["button"]}}

    @staticmethod
    def _container_attrs(kind, attrs, result):
        if kind == "heading":
            exact(attrs, {"level"}, {"level"})
            if type(attrs["level"]) is not int or attrs["level"] not in (2, 3, 4):
                invalid()
            result["attrs"] = {"level": attrs["level"]}
        elif kind == "orderedList":
            exact(attrs, {"start", "type"})
            start = attrs.get("start", 1)
            if type(start) is not int or not 1 <= start <= 1000 or attrs.get("type") is not None:
                invalid()
            result["attrs"] = {"start": start}
        elif kind in {"tableCell", "tableHeader"}:
            exact(attrs, {"colspan", "rowspan", "colwidth", "align"})
            if (type(attrs.get("colspan", 1)) is not int or attrs.get("colspan", 1) != 1
                    or type(attrs.get("rowspan", 1)) is not int or attrs.get("rowspan", 1) != 1
                    or attrs.get("colwidth") is not None or attrs.get("align") is not None):
                invalid()
        elif attrs:
            invalid()

    @staticmethod
    def _child_types(kind, children):
        if kind in {"paragraph", "heading"}:
            types = INLINE
        elif kind in {"bulletList", "orderedList"}:
            types = {"listItem"}
        elif kind == "table":
            types = {"tableRow"}
            if not 1 <= len(children) <= 30:
                invalid()
        elif kind == "tableRow":
            types = {"tableCell", "tableHeader"}
            if not 1 <= len(children) <= 12:
                invalid()
        elif kind in {"tableCell", "tableHeader"}:
            types = {"paragraph", "bulletList", "orderedList"}
        else:
            types = BLOCKS
        return types

    def _container(self, value, kind, attrs, depth):
        result = {"type": kind}
        self._container_attrs(kind, attrs, result)
        children = value.get("content", [])
        if not isinstance(children, list):
            invalid()
        types = self._child_types(kind, children)
        if not children and kind not in {"paragraph", "heading", "doc"}:
            invalid()
        nodes = [self.node(child, types, depth + 1) for child in children]
        if kind == "table" and len({len(row["content"]) for row in nodes}) != 1:
            invalid()
        if kind == "listItem" and nodes[0]["type"] != "paragraph":
            invalid()
        if nodes:
            result["content"] = nodes
        return result

    def node(self, value, allowed, depth=0):
        self.nodes += 1
        if self.nodes > MAX_NODES or depth > MAX_DEPTH:
            invalid()
        exact(value, {"type", "attrs", "content", "marks", "text"}, {"type"})
        kind = value["type"]
        if not isinstance(kind, str) or kind not in allowed:
            invalid()
        if kind == "text":
            return self._text(value)
        exact(value, {"type", "attrs", "content", "marks"} if kind == "clubLink" else {"type", "attrs", "content"}, {"type"})
        attrs = value.get("attrs", {})
        if not isinstance(attrs, dict):
            invalid()
        if kind == "mediaImage":
            return self._image(value, attrs)
        if kind == "clubLink":
            return self._club_link(value, attrs)
        if kind in {"hardBreak", "horizontalRule"}:
            if attrs or value.get("content", []) != []:
                invalid()
            return {"type": kind}
        return self._container(value, kind, attrs, depth)


def plain_text(node):
    if node["type"] == "text":
        return node["text"]
    if node["type"] == "mediaImage":
        return node["attrs"]["caption"] or node["attrs"]["alt"]
    if node["type"] == "clubLink":
        return node["attrs"]["label"]
    if node["type"] == "hardBreak":
        return "\n"
    sep = "" if node["type"] in {"paragraph", "heading"} else "\n"
    return sep.join(plain_text(child) for child in node.get("content", []))


def validate_document(value, *, enforce_link_limit=True):
    doc = Validator(enforce_link_limit=enforce_link_limit).node(value, {"doc"})
    if not doc.get("content"):
        doc["content"] = [{"type": "paragraph"}]
    if len(plain_text(doc)) > MAX_TEXT:
        invalid()
    return doc


def _action_url(target):
    _, route, guard = ACTION_TARGETS[target]
    if guard == "contact":
        from . import contact

        if not contact.available():
            return None
    elif guard == "application":
        from members import applications

        if not applications.available():
            return None
    elif guard == "events":
        from accounts import role_admin

        if not role_admin.operations_enabled():
            return None
    elif guard != "always":
        return None
    return reverse(route)


def _news_url(key, request, source_audience):
    from . import news

    if news.visible(None, key=key, limit=1, summary=True):
        return reverse("website:news_detail", kwargs={"key": key})
    if request is not None and source_audience in {"internal", "board"}:
        entries = news.visible(request, internal=True, key=key, limit=1, summary=True)
        if entries and (source_audience == "board" or entries[0]["page"]["audience"] == "internal"):
            return reverse("website:news_internal_detail", kwargs={"key": key})
    return None


def _page_url(key, request):
    from . import cms

    if key == "home":
        return reverse("website:home")
    if cms.published_payload(key, request=request) is None:
        return None
    return reverse("website:page", kwargs={"key": key})


def _equipment_url(request, source_audience):
    from equipment import access

    if request is None or source_audience not in {"internal", "board"}:
        return None
    return reverse("equipment:catalog") if access.current_member(request) else None


def _campaign_url(key, request, source_audience, campaign_resolver=None):
    if request is None or source_audience not in {"internal", "board"}:
        return None
    if campaign_resolver is not None:
        return campaign_resolver.url(key)
    return order_links.member_campaign_url(key, request)


def _typed_target_url(target, key, request, source_audience, campaign_resolver=None):
    if target.startswith("news:"):
        return _news_url(key, request, source_audience)
    if target.startswith("event:"):
        return event_links.public_event_url(key)
    if target.startswith("campaign:"):
        return _campaign_url(key, request, source_audience, campaign_resolver)
    return _page_url(key, request)


def _resolve_target_url(target, *, request, source_audience, campaign_resolver=None):
    # Resolving a reference never grants access. Private targets are only
    # resolved for a suitably protected source and an authorized reader.
    if isinstance(target, str) and target in ACTION_TARGETS:
        return _action_url(target)
    if not valid_target(target):
        return None
    if target == EQUIPMENT_TARGET:
        return _equipment_url(request, source_audience)
    return _typed_target_url(
        target, target.split(":", 1)[1], request, source_audience, campaign_resolver,
    )


def target_url(target, *, request=None, source_audience="public"):
    return _resolve_target_url(target, request=request, source_audience=source_audience)


def link_warnings(value, *, request=None, source_audience="public"):
    """Inspect validated content using exactly the reader's target policy.

    Return only source-owned labels, never target titles, IDs, or reasons.
    Older documents may exceed the current link budget; fail closed beyond it.
    """
    if value is None:
        return []
    document = validate_document(value, enforce_link_limit=False)
    resolve = target_resolver(request=request, source_audience=source_audience)
    warnings = []

    def visit(node):
        if node["type"] == "clubLink":
            attrs = node["attrs"]
            if resolve(attrs["target"]) is None and len(warnings) < MAX_CLUB_LINKS:
                warnings.append(attrs["label"])
        for child in node.get("content", []):
            visit(child)

    visit(document)
    return warnings


def target_resolver(*, request=None, source_audience="public"):
    cache = {}
    campaign_resolver = (
        order_links.campaign_url_resolver(request)
        if request is not None and source_audience in {"internal", "board"} else None
    )

    def resolve(target):
        if target not in cache:
            if len(cache) >= MAX_CLUB_LINKS:
                return None
            cache[target] = _resolve_target_url(
                target, request=request, source_audience=source_audience,
                campaign_resolver=campaign_resolver,
            )
        return cache[target]

    return resolve


def join(parts):
    return format_html_join("", "{}", ((part,) for part in parts))


def _render_text(node):
    output = conditional_escape(node["text"])
    for mark in node.get("marks", []):
        if mark["type"] == "link":
            output = format_html('<a href="{}" rel="noopener noreferrer">{}</a>', mark["attrs"]["href"], output)
        else:
            tag = MARKS[mark["type"]]
            output = format_html("<{}>{}</{}>", tag, output, tag)
    return output


def _render_image(node, key, preview_id, internal, images):
    if key is None:
        return SafeString("")
    attrs = node["attrs"]
    src = media.url(key, attrs["id"], preview_id=preview_id, internal=internal)
    caption = format_html("<figcaption>{}</figcaption>", attrs["caption"]) if attrs["caption"] else SafeString("")
    image = (images or {}).get(attrs["id"])
    dimensions = format_html(' width="{}" height="{}"', image["width"], image["height"]) if image else ""
    responsive = (format_html(' srcset="{}" sizes="(max-width: 800px) 100vw, 800px"', image["srcset"])
                  if image and image["srcset"] else "")
    return format_html('<figure><img src="{}" alt="{}"{}{} loading="lazy" decoding="async">{}</figure>',
                       src, attrs["alt"], dimensions, responsive, caption)


def _render_club_link(node, resolve_target):
    attrs = node["attrs"]
    url = resolve_target(attrs["target"])
    if url is None:
        return format_html('<span class="muted">{}</span>', "Link nicht verfügbar")
    return format_html('<a class="{}" href="{}">{}</a>', "button secondary" if attrs["button"] else "internal-link", url, attrs["label"])


def _render_container(node, children):
    kind = node["type"]
    if kind == "doc":
        return children
    if kind == "table":
        return format_html('<div class="rich-table" tabindex="0" role="region" aria-label="Tabelle"><table><tbody>{}</tbody></table></div>', children)
    if kind == "orderedList":
        return format_html('<ol start="{}">{}</ol>', node["attrs"]["start"], children)
    tags = {"paragraph": "p", "heading": f"h{node.get('attrs', {}).get('level', 2)}",
            "bulletList": "ul", "listItem": "li", "blockquote": "blockquote",
            "tableRow": "tr", "tableCell": "td", "tableHeader": "th"}
    tag = tags[kind]
    return format_html("<{}>{}</{}>", tag, children, tag)


def render_node(node, *, key, preview_id=None, internal=False, resolve_target=target_url, images=None):
    kind = node["type"]
    if kind == "text":
        return _render_text(node)
    if kind == "mediaImage":
        return _render_image(node, key, preview_id, internal, images)
    if kind == "clubLink":
        return _render_club_link(node, resolve_target)
    if kind == "hardBreak":
        return SafeString("<br>")
    if kind == "horizontalRule":
        return SafeString("<hr>")
    children = join(render_node(child, key=key, preview_id=preview_id, internal=internal, resolve_target=resolve_target, images=images) for child in node.get("content", []))
    return _render_container(node, children)


def render_document(value, *, key=None, preview_id=None, internal=False, request=None, source_audience="public"):
    # Never discard an older document solely because of the newly introduced
    # link budget. Resolve at most MAX_CLUB_LINKS distinct targets per render.
    resolver = target_resolver(request=request, source_audience=source_audience)

    document = validate_document(value, enforce_link_limit=False)
    images = media.rich_image_info(key, document, audience=source_audience,
                                   preview_id=preview_id, internal=internal) if key and request is not None else {}
    return render_node(document, key=key, preview_id=preview_id,
                       internal=internal, resolve_target=resolver, images=images)
