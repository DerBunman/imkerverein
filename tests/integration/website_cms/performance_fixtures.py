"""Shared synthetic data for deterministic query budgets and optional timing benchmarks."""
from datetime import timedelta

from django.utils import timezone

from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from website import cms, news_projection
from website.models import Document, Revision


def seed_members(actor, count):
    day = timezone.localdate() - timedelta(days=30)
    kind = MembershipType.objects.get(key="ORDINARY")
    members = Member.objects.bulk_create([
        Member(member_number=f"BENCH-{i:04d}", given_names=f"Demo {i:04d}", family_name="Biene",
               person_kind="adult", contact_email=f"bench-{i}@example.invalid")
        for i in range(count)
    ])
    Membership.objects.bulk_create([
        Membership(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
        for member in members
    ])
    MembershipStatusPeriod.objects.bulk_create([
        MembershipStatusPeriod(member=member, status="ended" if i % 5 == 0 else "active",
                               valid_from=day, recorded_by=actor)
        for i, member in enumerate(members)
    ])
    return members


def seed_news(actor, count):
    docs = Document.objects.bulk_create([Document(key=f"news-{i:024x}") for i in range(count)])
    revisions = Revision.objects.bulk_create([
        Revision(document=doc, author=actor, payload={
            "title": f"Nachricht {i}", "description": "Synthetische Messung",
            "body": "Testinhalt " * 80,
            "audience": ("internal" if i % 5 == 0 else "board" if i % 7 == 0 else "public"),
        })
        for i, doc in enumerate(docs)
    ])
    for doc, rev in zip(docs, revisions, strict=True):
        doc.published = rev
        doc.draft = rev
    Document.objects.bulk_update(docs, ["published", "draft"])
    for revision in revisions:
        cms.validate(revision.document_id, revision.payload)
        news_projection.stamp_validated(revision)
    return docs
