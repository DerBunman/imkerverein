"""Read-only annual financial projection, not evidence of transmission or remittance."""

from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db.models import OuterRef, Subquery
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from members.models import ColonyReportingYear
from payments import access

from . import presentation
from .models import AnnualAssessment, AnnualCorrection

MAX_ASSESSMENTS = 250
MAX_LINES = 100000


def summarize(year):
    latest = AnnualCorrection.objects.filter(assessment_id=OuterRef("pk")).order_by("-pk")
    rows = list(AnnualAssessment.objects.filter(campaign=year).annotate(
        current_lines=Subquery(latest.values("lines")[:1]),
        current_count=Subquery(latest.values("colony_revision__count")[:1]),
    ).values("lines", "current_lines", "colony_revision__count", "current_count")[:MAX_ASSESSMENTS + 1])
    if len(rows) > MAX_ASSESSMENTS:
        raise ValidationError("Auswertungsgrenze überschritten; keine unvollständige Summe.")
    groups = defaultdict(lambda: defaultdict(lambda: {"amount": 0, "members": 0, "colonies": 0}))
    colonies = missing = size = 0
    for row in rows:
        count = row["current_count"] if row["current_lines"] is not None else row["colony_revision__count"]
        if count is None:
            missing += 1
        else:
            colonies += count
        lines = row["current_lines"] if row["current_lines"] is not None else row["lines"]
        size += len(lines)
        if size > MAX_LINES:
            raise ValidationError("Auswertungsgrenze für Tarifpositionen überschritten.")
        for line in lines:
            item = groups[line["recipient"]][(line["item"], line["label"])]
            item["amount"] += line["amount_cents"]
            item["members"] += 1
            if line["basis"] in {"per_colony", "both"}:
                item["colonies"] += line["colony_count"] or 0
    return {
        "members": len(rows), "colonies": colonies, "missing_counts": missing,
        "groups": [{"recipient": recipient, "total": presentation.money(sum(v["amount"] for v in items.values())),
                    "items": [{"label": label, **values, "total": presentation.money(values["amount"])}
                              for (_, label), values in sorted(items.items())]}
                   for recipient, items in sorted(groups.items())],
    }


@never_cache
@require_safe
def index(request):
    access.require(request)
    years = list(ColonyReportingYear.objects.order_by("-year")[:100])
    chosen = request.GET.get("jahr")
    year = next((item for item in years if str(item.pk) == chosen), None) if chosen else (years[0] if years else None)
    if chosen and year is None:
        return render(request, "fees/association.html", {"years": years, "error": "Ungültiges Meldejahr."}, status=400)
    try:
        summary = summarize(year) if year else None
    except ValidationError as error:
        return render(request, "fees/association.html", {"years": years, "year": year,
                      "error": " ".join(error.messages)}, status=400)
    return render(request, "fees/association.html", {"years": years, "year": year, "summary": summary})
