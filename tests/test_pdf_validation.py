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


def credential_objects():
    return {
        "trailer": {"value": {"/Root": "1 0 R"}},
        "obj:1 0 R": {"value": {
            "/Type": "/Catalog", "/AF": ["2 0 R"],
            "/Names": {"/EmbeddedFiles": {"/Names": ["u:Content Credentials", "2 0 R"]}},
        }},
        "obj:2 0 R": {"value": {
            "/Type": "/Filespec", "/Subtype": "u:application/c2pa",
            "/AFRelationship": "/C2PA_Manifest", "/F": "u:Content Credentials",
            "/UF": "u:Content Credentials", "/EF": {"/F": "3 0 R"},
        }},
        "obj:3 0 R": {"stream": {"dict": {
            "/Type": "/EmbeddedFile", "/Subtype": "/application/c2pa", "/Filter": "/FlateDecode",
        }}},
    }


def test_tagged_pdf_layout_attributes_are_not_actions():
    inspect_structure(report(qpdf=[{}, {
        "obj:1 0 R": {"value": {"/Type": "/StructElem", "/A": "2 0 R"}},
        "obj:2 0 R": {"value": {"/O": "/Layout", "/Placement": "/Block", "/BBox": [0, 0, 100, 100]}},
    }]))


def test_single_standard_content_credentials_manifest_allowed():
    inspect_structure(report(qpdf=[{}, credential_objects()]))


@pytest.mark.parametrize("change", ["wrong_type", "wrong_name", "extra_file", "action", "external_stream"])
def test_content_credentials_exception_does_not_allow_arbitrary_attachments(change):
    objects = credential_objects()
    if change == "wrong_type":
        objects["obj:3 0 R"]["stream"]["dict"]["/Subtype"] = "/application/zip"
    elif change == "wrong_name":
        objects["obj:2 0 R"]["value"]["/F"] = "u:payload.exe"
    elif change == "extra_file":
        objects["obj:1 0 R"]["value"]["/AF"].append("4 0 R")
    elif change == "action":
        objects["obj:4 0 R"] = {"value": {"/Type": "/StructElem", "/A": {"/S": "/JavaScript"}}}
    elif change == "external_stream":
        objects["obj:4 0 R"] = {"stream": {"dict": {"/F": "u:remote"}}}
    with pytest.raises(ValidationError):
        inspect_structure(report(qpdf=[{}, objects]))


def test_action_outside_structure_element_remains_blocked():
    with pytest.raises(ValidationError):
        inspect_structure(report(qpdf=[{}, {"obj:1 0 R": {"value": {"/A": {"/S": "/GoTo"}}}}]))


@pytest.mark.parametrize("entry", [None, [], {"stream": None}, {"stream": []}])
def test_malformed_credential_object_does_not_bypass_attachment_policy(entry):
    objects = credential_objects()
    objects["obj:3 0 R"] = entry
    with pytest.raises(ValidationError):
        inspect_structure(report(qpdf=[{}, objects]))


def test_malformed_trailer_does_not_grant_credentials_exception():
    objects = credential_objects()
    objects["trailer"] = None
    with pytest.raises(ValidationError):
        inspect_structure(report(qpdf=[{}, objects]))
