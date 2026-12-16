"""Bounded structural validation for static PDF downloads (not malware scanning)."""
import json
import re
import subprocess  # nosec B404 - fixed local validator, no shell
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError

MAX_PDF_BYTES = 4 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_PAGES = 100
MAX_STRUCTURAL_ITEMS = 100_000
# Static-document policy: no automatic actions, forms, arbitrary embedded
# files, multimedia, encryption or external streams. Explicit user-clicked
# URI link annotations, tagged layout attributes and C2PA metadata are allowed.
FORBIDDEN_NAMES = frozenset({
    "/AA", "/A", "/OpenAction", "/AcroForm", "/XFA", "/JavaScript", "/JS",
    "/Launch", "/EmbeddedFiles", "/EmbeddedFile", "/Filespec", "/FileAttachment",
    "/RichMedia", "/RichMediaContent", "/3D", "/Movie", "/Sound", "/SubmitForm",
    "/ImportData", "/URI", "/GoToR", "/GoToE", "/Rendition", "/Encrypt", "/Annots",
    "/EF", "/AF", "/FFilter", "/FDecodeParms", "/Collection", "/RichMediaSettings",
})


def content_credentials_exceptions(objects):
    """Recognize only the standard, single C2PA manifest shape.

    This is a structural exception, not authentication of the manifest.
    The original PDF is still delivered only as a download.
    """
    def value(reference):
        if not isinstance(reference, str):
            return None
        entry = objects.get("obj:" + reference)
        return entry.get("value") if isinstance(entry, dict) else None

    trailer_entry = objects.get("trailer")
    trailer = trailer_entry.get("value") if isinstance(trailer_entry, dict) else None
    catalog = value(trailer.get("/Root")) if isinstance(trailer, dict) else None
    if not isinstance(catalog, dict) or catalog.get("/Type") != "/Catalog":
        return {}
    associated = catalog.get("/AF")
    names = catalog.get("/Names")
    if not isinstance(associated, list) or len(associated) != 1 or not isinstance(names, dict):
        return {}
    reference = associated[0]
    spec = value(reference)
    if not isinstance(spec, dict) or set(spec) - {
        "/Type", "/Subtype", "/AFRelationship", "/Desc", "/F", "/UF", "/EF",
    }:
        return {}
    if (spec.get("/Type") != "/Filespec"
            or spec.get("/Subtype") not in ("u:application/c2pa", "/application/c2pa")
            or spec.get("/AFRelationship") != "/C2PA_Manifest"
            or spec.get("/F") != "u:Content Credentials"
            or spec.get("/UF", "u:Content Credentials") != "u:Content Credentials"):
        return {}
    embedded = names.get("/EmbeddedFiles")
    if not isinstance(embedded, dict) or embedded != {
        "/Names": ["u:Content Credentials", reference],
    }:
        return {}
    ef = spec.get("/EF")
    if not isinstance(ef, dict) or set(ef) != {"/F"} or not isinstance(ef["/F"], str):
        return {}
    entry = objects.get("obj:" + ef["/F"])
    wrapper = entry.get("stream") if isinstance(entry, dict) else None
    stream = wrapper.get("dict") if isinstance(wrapper, dict) else None
    if (not isinstance(stream, dict)
            or stream.get("/Type") != "/EmbeddedFile"
            or stream.get("/Subtype") != "/application/c2pa"
            or set(stream) - {"/Type", "/Subtype", "/Filter", "/Length", "/Params"}
            or stream.get("/Filter") not in (None, "/FlateDecode")):
        return {}
    # Do not globally allow these names; grant only at these exact dictionaries.
    return {
        id(catalog): {"/AF"},
        id(names): {"/EmbeddedFiles"},
        id(spec): {"/EF", "/Filespec"},
        id(stream): {"/EmbeddedFile"},
    }


def _object_value(objects, reference):
    if not isinstance(reference, str):
        return reference
    entry = objects.get("obj:" + reference)
    return entry.get("value") if isinstance(entry, dict) else None


def _safe_uri(value):
    if not isinstance(value, str) or not value.startswith("u:"):
        return False
    uri = value[2:]
    if not uri or len(uri) > 4096 or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in uri):
        return False
    try:
        parts = urlsplit(uri)
        if parts.scheme in {"http", "https"}:
            return bool(parts.hostname) and parts.username is None and parts.password is None
        return parts.scheme == "mailto" and bool(parts.path) and not parts.netloc
    except ValueError:
        return False


def _link_annotation(objects, reference):
    annotation = _object_value(objects, reference)
    if not isinstance(annotation, dict) or annotation.get("/Subtype") != "/Link":
        return None
    if annotation.get("/Type", "/Annot") != "/Annot" or "/Dest" in annotation:
        return None
    action = annotation.get("/A")
    # Only a self-contained, explicit URI action; never action chains or
    # reusable indirect action objects.
    if not isinstance(action, dict) or set(action) - {"/Type", "/S", "/URI"}:
        return None
    if action.get("/Type", "/Action") != "/Action" or action.get("/S") != "/URI":
        return None
    if not _safe_uri(action.get("/URI")):
        return None
    return annotation, action


def link_exceptions(objects, pages):
    """Allow only verified page-linked URI annotations, not arbitrary actions."""
    exceptions = {}
    for entry in pages:
        if not isinstance(entry, dict):
            continue
        page = _object_value(objects, entry.get("object"))
        if not isinstance(page, dict) or page.get("/Type") != "/Page":
            continue
        references = _object_value(objects, page.get("/Annots"))
        if not isinstance(references, list) or len(references) > 1000:
            continue
        links = [_link_annotation(objects, reference) for reference in references]
        if any(link is None for link in links):
            continue
        exceptions[id(page)] = {"/Annots"}
        for annotation, action in links:
            exceptions[id(annotation)] = {"/A"}
            exceptions[id(action)] = {"/URI"}
    return exceptions


def _inspect_dictionary(item, exceptions, pending):
    allowed = exceptions.get(id(item), set())
    # Tagged PDFs use /A for accessibility/layout attributes on
    # StructElem. Other dictionaries must not contain /A actions.
    if item.get("/Type") == "/StructElem":
        allowed = allowed | {"/A"}
    blocked = FORBIDDEN_NAMES.intersection(item) - allowed
    if blocked:
        raise ValidationError("PDF enthält nicht unterstützte aktive Funktionen oder Dateianhänge.")
    # qpdf JSON v2 omits /Length for stream dictionaries. Check the
    # actual stream wrapper, not the presence of /Length.
    stream = item.get("stream")
    if isinstance(stream, dict) and isinstance(stream.get("dict"), dict) and "/F" in stream["dict"]:
        raise ValidationError("PDF enthält externe Datenströme.")
    if "/F" in item and "/Length" in item:
        raise ValidationError("PDF enthält externe Datenströme.")
    for key, child in item.items():
        # A recognized URI link may also use the forbidden name /URI as
        # the value of its /S entry. All other action names stay blocked.
        permitted = frozenset(allowed) if key == "/Type" else frozenset()
        if key == "/S" and "/URI" in exceptions.get(id(item), set()):
            permitted = frozenset({"/URI"})
        pending.append((child, permitted))


def inspect_structure(report):
    if not isinstance(report, dict) or report.get("version") != 2:
        raise ValidationError("PDF-Struktur konnte nicht geprüft werden.")
    objects = report.get("qpdf")
    pages = report.get("pages")
    encryption = report.get("encrypt")
    if (not isinstance(objects, list) or len(objects) != 2
            or not isinstance(objects[1], dict) or not isinstance(pages, list)
            or not 1 <= len(pages) <= MAX_PAGES
            or not isinstance(encryption, dict) or encryption.get("encrypted") is not False):
        raise ValidationError("Nur unverschlüsselte PDF-Dokumente mit 1 bis 100 Seiten sind zulässig.")
    exceptions = content_credentials_exceptions(objects[1])
    exceptions.update(link_exceptions(objects[1], pages))
    pending = [(objects[1], frozenset())]
    seen = 0
    while pending:
        item, allowed_name = pending.pop()
        seen += 1
        if seen > MAX_STRUCTURAL_ITEMS:
            raise ValidationError("PDF-Struktur ist zu komplex.")
        if isinstance(item, dict):
            _inspect_dictionary(item, exceptions, pending)
        elif isinstance(item, list):
            pending.extend((child, frozenset()) for child in item)
        elif isinstance(item, str) and item in FORBIDDEN_NAMES and item not in allowed_name:
            raise ValidationError("PDF enthält nicht unterstützte aktive Funktionen oder Dateianhänge.")



def run_validator(source, output, *options):
    # Resource limits apply to the child, not the web worker. No shell, no user
    # supplied options, bounded output, fail closed on warnings and timeout.
    command = ["/usr/bin/prlimit", "--as=134217728", "--cpu=3:4",
               "--fsize=2097152", "--core=0", "--", "/usr/bin/qpdf",
               *options, str(source)]
    try:
        with output.open("wb") as stream:
            subprocess.run(command, stdin=subprocess.DEVNULL, stdout=stream,  # nosec B603
                           stderr=subprocess.DEVNULL, timeout=5, check=True,
                           cwd=source.parent, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError) as error:
        raise ValidationError("PDF ist ungültig, zu komplex oder konnte nicht geprüft werden.") from error


def validate_pdf(upload):
    if upload.content_type != "application/pdf" or upload.size > MAX_PDF_BYTES:
        raise ValidationError("Nur PDF-Dateien bis 4 MiB sind zulässig.")
    raw = upload.read(MAX_PDF_BYTES + 1)
    if (not raw or len(raw) > MAX_PDF_BYTES
            or not re.match(rb"%PDF-(?:1\.[0-7]|2\.0)[\r\n]", raw)
            or not raw.rstrip().endswith(b"%%EOF")):
        raise ValidationError("Datei ist kein gültiges PDF.")
    with TemporaryDirectory(prefix="cms-pdf-") as directory:
        source = Path(directory) / "input.pdf"
        output = Path(directory) / "report"
        source.write_bytes(raw)
        # Reject external references and active structures before asking the
        # validator to inspect stream data.
        run_validator(source, output, "--json", "--json-stream-data=none",
                      "--json-key=qpdf", "--json-key=pages", "--json-key=encrypt")
        try:
            if output.stat().st_size > MAX_JSON_BYTES:
                raise ValueError("JSON too large")
            report = json.loads(output.read_bytes())
        except (ValueError, RecursionError, OSError) as error:
            raise ValidationError("PDF-Struktur konnte nicht geprüft werden.") from error
        inspect_structure(report)
        run_validator(source, output, "--check")
    return raw
