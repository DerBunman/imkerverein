"""Bounded structural validation for static PDF downloads (not malware scanning)."""
import json
import re
import subprocess  # nosec B404 - fixed local validator, no shell
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.exceptions import ValidationError

MAX_PDF_BYTES = 4 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_PAGES = 100
# Conservative static-document policy. No annotations, actions, forms,
# embedded files, multimedia, encryption or external stream references.
FORBIDDEN_NAMES = frozenset({
    "/AA", "/A", "/OpenAction", "/AcroForm", "/XFA", "/JavaScript", "/JS",
    "/Launch", "/EmbeddedFiles", "/EmbeddedFile", "/Filespec", "/FileAttachment",
    "/RichMedia", "/RichMediaContent", "/3D", "/Movie", "/Sound", "/SubmitForm",
    "/ImportData", "/URI", "/GoToR", "/GoToE", "/Rendition", "/Encrypt", "/Annots",
    "/EF", "/AF", "/FFilter", "/FDecodeParms", "/Collection", "/RichMediaSettings",
})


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
    pending = [objects[1]]
    seen = 0
    while pending:
        item = pending.pop()
        seen += 1
        if seen > 100000:
            raise ValidationError("PDF-Struktur ist zu komplex.")
        if isinstance(item, dict):
            if FORBIDDEN_NAMES.intersection(item) or ("/F" in item and "/Length" in item):
                raise ValidationError("PDF enthält aktive oder eingebettete Inhalte.")
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str) and item in FORBIDDEN_NAMES:
            raise ValidationError("PDF enthält aktive oder eingebettete Inhalte.")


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
