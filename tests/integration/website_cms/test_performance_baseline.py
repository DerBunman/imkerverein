"""Opt-in synthetic measurements; normal pytest/CI does not run load samples."""
import json
import math
import os
import resource
import statistics
import time
from collections import Counter
from datetime import timedelta
from pathlib import Path
from traceback import extract_stack

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.permissions import PermissionCode
from members.models import Member, Membership, MembershipStatusPeriod, MembershipType
from website import cms, news_projection
from website.models import Document, Revision

from .helpers import account

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(os.environ.get("IMKERVEREIN_BENCHMARK") != "1", reason="Run make benchmark"),
]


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


def query_origins(client, url):
    """Separate, untimed request; report only source locations, never SQL or parameters."""
    counts = Counter()
    source = Path(__file__).resolve().parents[3] / "src"

    def record(execute, sql, params, many, context):
        frames = [
            f"{path.relative_to(source)}:{frame.lineno}:{frame.name}"
            for frame in extract_stack()
            if (path := Path(frame.filename)).is_relative_to(source)
        ]
        counts[tuple(frames[-6:])] += 1
        return execute(sql, params, many, context)

    with connection.execute_wrapper(record):
        assert client.get(url).status_code == 200
    modules = Counter()
    for stack, calls in counts.items():
        modules[stack[-1].split(":", 1)[0] if stack else "framework"] += calls
    return {
        "total": sum(counts.values()),
        "by_module": dict(modules.most_common()),
        "top": [{"calls": calls, "stack": list(stack)} for stack, calls in counts.most_common(20)],
    }


def measure(client, url, *, samples=7):
    assert client.get(url).status_code == 200
    timings, sql_times, counts, sizes = [], [], [], []
    for _ in range(samples):
        with CaptureQueriesContext(connection) as queries:
            start = time.perf_counter()
            response = client.get(url)
            timings.append((time.perf_counter() - start) * 1000)
        assert response.status_code == 200
        sizes.append(len(response.content))
        counts.append(len(queries))
        sql_times.append(sum(float(query["time"]) for query in queries) * 1000)
    return {
        "queries_max": max(counts), "sql_ms_p50": round(statistics.median(sql_times), 2),
        "response_ms_p50": round(statistics.median(timings), 2),
        "response_ms_p95": round(sorted(timings)[math.ceil(samples * .95) - 1], 2),
        "html_bytes_max": max(sizes), "samples": samples,
        "process_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }


@pytest.mark.parametrize(("member_count", "news_count"), [(5, 50), (25, 250), (100, 1000)])
def test_synthetic_baseline(local_cms, member_count, news_count):
    actor, client = account(
        "benchmark", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBERS_READ,
        PermissionCode.MEMBER_ACCOUNTS_READ, PermissionCode.MEMBER_INVITATIONS_SEND,
        PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH,
        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD,
    )
    members = seed_members(actor, member_count)
    seed_news(actor, news_count)
    public = Client()
    routes = {
        "home": (public, reverse("website:home")),
        "news": (public, reverse("website:news_list")),
        "dashboard": (client, reverse("accounts:home")),
        "members": (client, reverse("member_admin:index")),
        "member_detail": (client, reverse("member_admin:detail", kwargs={"key": members[0].pk})),
        "editor": (client, reverse("website:news_admin")),
    }
    result = {name: measure(*route) for name, route in routes.items()}
    print(json.dumps({"members": member_count, "news": news_count, "routes": result}, sort_keys=True))
    if member_count == 100:
        origins = {name: query_origins(*route) for name, route in routes.items() if route[0] is client}
        print(json.dumps({"query_origins": origins}, sort_keys=True))
