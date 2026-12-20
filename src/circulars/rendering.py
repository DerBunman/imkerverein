"""E-mail-safe rich text validation and rendering for club circulars (#48).

The structured ProseMirror allowlist from #33 is reused unchanged; e-mail
circulars reject media image nodes because private CMS media paths must never
appear in e-mail. Rendering uses only fixed escaped tags and public typed
target resolution with a canonical origin for absolute links. The plain-text
alternative keeps link destinations visible. One cached target resolver is
shared by the HTML and plain-text rendering pass, so repeated club links do
not trigger repeated database lookups.
"""
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.safestring import SafeString

from website import richtext

MAX_SUBJECT_LENGTH = 160
CONTROL_LOW = 32
ASCII_DELETE = 127
MAX_BODY_LENGTH = 20000
MAX_HTML_LENGTH = 200000
MAX_TEXT_LENGTH = 100000


def reject_images(node):
    if node.get("type") == "mediaImage":
        raise ValidationError("Bilder sind in Rundschreiben-E-Mails nicht zulässig.")
    for child in node.get("content", []):
        reject_images(child)


def validate_content(value):
    document = richtext.validate_document(value)
    reject_images(document)
    return document


def _has_control(value):
    return any(ord(char) < CONTROL_LOW or ord(char) == ASCII_DELETE for char in value)


def validate_subject(value):
    if not isinstance(value, str):
        raise ValidationError("Bitte einen gültigen Betreff angeben.")
    subject = value.strip()
    if not subject or len(subject) > MAX_SUBJECT_LENGTH or _has_control(subject):
        raise ValidationError(
            "Bitte einen gültigen Betreff ohne Steuerzeichen angeben (höchstens 160 Zeichen).",
        )
    return subject


def canonical_origin():
    """Configured canonical origin without trailing slash, or empty if unconfigured."""
    from notifications import mail

    try:
        return mail.canonical_link("/").rstrip("/")
    except ValidationError:
        return ""


def dispatch_origin():
    """Strict canonical origin required before previewing or saving e-mail bodies."""
    from notifications import mail

    try:
        return mail.canonical_link("/").rstrip("/")
    except ValidationError as error:
        raise ValidationError(
            "Mailversand ist nicht vollständig konfiguriert: ungültige kanonische Adresse.",
        ) from error


def plain_document(text):
    value = "" if text is None else text
    if not isinstance(value, str):
        raise ValidationError("Ungültiger Inhalt.")
    lines = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    content = []
    for line in lines:
        paragraph = {"type": "paragraph"}
        if line:
            paragraph["content"] = [{"type": "text", "text": line}]
        content.append(paragraph)
    return {"type": "doc", "content": content}


def content_document(rich, body):
    if rich is not None:
        return validate_content(rich)
    return validate_content(plain_document(body))


def _collect_targets(node):
    if node.get("type") == "clubLink":
        return [node["attrs"]["target"]]
    targets = []
    for child in node.get("content", []):
        targets.extend(_collect_targets(child))
    return targets


def _classify_target(target):
    if not isinstance(target, str):
        return "fallback", target
    for kind in ("page", "news", "event"):
        prefix = kind + ":"
        if target.startswith(prefix) and richtext.valid_target(target):
            key = target.split(":", 1)[1]
            if kind == "page" and key == "home":
                return "home", key
            return kind, key
    return "fallback", target


def _resolve_pages(targets):
    if not targets:
        return {}
    from website import cms

    payloads = cms.published_payloads([key for _target, key in targets])
    return {
        target: reverse("website:page", kwargs={"key": key}) if payloads.get(key) else None
        for target, key in targets
    }


def _resolve_news(targets):
    if not targets:
        return {}
    from website import news

    visible = news.visible_public_keys([key for _target, key in targets])
    return {
        target: reverse("website:news_detail", kwargs={"key": key}) if key in visible else None
        for target, key in targets
    }


def _resolve_events(targets):
    if not targets:
        return {}
    from events import links as event_links

    urls = event_links.public_event_urls([key for _target, key in targets])
    return {target: urls.get(key) for target, key in targets}


def _batch_resolve_urls(targets):
    groups = {"page": [], "news": [], "event": [], "fallback": []}
    resolved = {}
    for target in targets:
        kind, key = _classify_target(target)
        if kind == "home":
            resolved[target] = reverse("website:home")
        elif kind == "fallback":
            groups["fallback"].append(target)
        else:
            groups[kind].append((target, key))
    resolved.update(_resolve_pages(groups["page"]))
    resolved.update(_resolve_news(groups["news"]))
    resolved.update(_resolve_events(groups["event"]))
    base = richtext.target_resolver(request=None, source_audience="public")
    for target in groups["fallback"]:
        resolved[target] = base(target)
    return resolved


def link_warnings(document):
    """Inspect validated content with batched public target resolution."""
    document = validate_content(document)
    targets = list(dict.fromkeys(_collect_targets(document)))
    urls = _batch_resolve_urls(targets)
    warnings = []

    def visit(node):
        if node.get("type") == "clubLink":
            attrs = node["attrs"]
            if urls.get(attrs["target"]) is None and len(warnings) < richtext.MAX_CLUB_LINKS:
                warnings.append(attrs["label"])
        for child in node.get("content", []):
            visit(child)

    visit(document)
    return warnings


def _resolver(origin, document):
    prefix = origin.rstrip("/") if isinstance(origin, str) else ""
    targets = list(dict.fromkeys(_collect_targets(document)))
    urls = _batch_resolve_urls(targets)

    def resolve(target):
        url = urls.get(target)
        if url is None:
            return None
        if prefix and url.startswith("/"):
            return prefix + url
        return url

    return resolve


def _plain_leaf(node, resolve):
    kind = node["type"]
    if kind == "text":
        output = node["text"]
        for mark in node.get("marks", []):
            if mark["type"] == "link":
                output = f"{output} ({mark['attrs']['href']})"
        return output
    if kind == "hardBreak":
        return "\n"
    if kind == "horizontalRule":
        return "\n---\n"
    if kind == "clubLink":
        attrs = node["attrs"]
        url = resolve(attrs["target"])
        return f"{attrs['label']} ({url})" if url else attrs["label"]
    if kind == "mediaImage":
        return ""
    return None


def _plain_block(kind, children):
    if kind in {"paragraph", "heading"}:
        return "".join(children)
    if kind == "listItem":
        return "- " + "".join(children).strip()
    if kind in {"bulletList", "orderedList", "table"}:
        return "\n".join(children)
    if kind == "tableRow":
        return " | ".join(child.strip() for child in children)
    if kind == "doc":
        return "\n\n".join(child.strip("\n") for child in children if child.strip("\n"))
    return " ".join(child.strip() for child in children if child.strip())


def _plain_node(node, resolve):
    leaf = _plain_leaf(node, resolve)
    if leaf is not None:
        return leaf
    children = [_plain_node(child, resolve) for child in node.get("content", [])]
    kind = node["type"]
    if kind == "blockquote":
        text = "\n".join(children).strip()
        return "\n".join(f"> {line}" for line in text.splitlines())
    return _plain_block(kind, children)


def render_bodies(document, *, origin=""):
    """Validate and render both e-mail bodies, enforcing the delivery size limits."""
    document = validate_content(document)
    resolve = _resolver(origin, document)
    rendered = richtext.render_node(document, key=None, resolve_target=resolve)
    if not isinstance(rendered, SafeString):
        raise ValidationError("Inhalt konnte nicht sicher dargestellt werden.")
    plain = _plain_node(document, resolve).strip()
    if len(rendered) > MAX_HTML_LENGTH or len(plain) > MAX_TEXT_LENGTH:
        raise ValidationError("Der Rundschreibeninhalt ist zu groß für den E-Mail-Versand.")
    return rendered, plain


def render_html(document, *, origin=""):
    """Render a validated document with public targets and fixed safe tags."""
    rendered, _plain = render_bodies(document, origin=origin)
    return rendered


def body_text(document, *, origin=""):
    _html, plain = render_bodies(document, origin=origin)
    return plain
