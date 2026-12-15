import pytest
from django.core.exceptions import ValidationError

from website.pdf_validation import inspect_structure


def report(**changes):
    return {"version": 2, "qpdf": [{}, {"obj:1 0 R": {"value": {"/Type": "/Catalog"}}}],
            "pages": [{}], "encrypt": {"encrypted": False}, **changes}


def test_static_pdf_structure_report():
    inspect_structure(report())


@pytest.mark.parametrize("changes", [
    {"encrypt": {"encrypted": True}}, {"pages": []}, {"pages": [{}] * 101},
    {"qpdf": [{}, {"obj:1 0 R": {"value": {"/OpenAction": {"/S": "/JavaScript"}}}}]},
    {"qpdf": [{}, {"obj:1 0 R": {"stream": {"dict": {"/F": "u:remote", "/Length": 5}}}}]},
    {"version": 1},
])
def test_pdf_structure_rejects_active_encrypted_or_unbounded_report(changes):
    with pytest.raises(ValidationError):
        inspect_structure(report(**changes))
