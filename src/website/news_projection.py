"""Derived validation evidence for immutable published news; not an ACL."""
from django.db.models import (
    BinaryField,
    BooleanField,
    Case,
    CharField,
    F,
    Func,
    Q,
    TextField,
    Value,
    When,
)
from django.db.models.functions import Cast, Concat

from .models import Revision

# Bump whenever the read-time CMS/news validation contract changes.
VALIDATION_VERSION = "v2:"


def fingerprint(field):
    # PostgreSQL built-ins, no extension or untrusted SQL. Compare the exact JSONB
    # value stored in the database, not Python/JSON serialization conventions.
    encoded = Func(Cast(F(field), TextField()), Value("UTF8"), function="CONVERT_TO",
                   output_field=BinaryField())
    digest = Func(encoded, function="SHA256", output_field=BinaryField())
    return Concat(Value(VALIDATION_VERSION),
                  Func(digest, Value("hex"), function="ENCODE", output_field=CharField()))


def stamp_validated(revision):
    """Call only after validating this revision; stale payloads cannot be stamped."""
    return Revision.objects.filter(pk=revision.pk, document_id=revision.document_id,
                                   payload=revision.payload).update(news_validation=fingerprint("payload"))


def verified_expression(due):
    scheduled = Q(scheduled__document_id=F("pk"),
                  scheduled__news_validation=fingerprint("scheduled__payload"))
    published = Q(published__document_id=F("pk"),
                  published__news_validation=fingerprint("published__payload"))
    return Case(
        When(due & scheduled, then=Value(True)),
        When(~due & published, then=Value(True)),
        default=Value(False), output_field=BooleanField(),
    )
