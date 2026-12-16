from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST, require_safe

from . import profile_requests
from .models import ProfileChangeRequest


class DecisionForm(forms.Form):
    outcome = forms.ChoiceField(choices=[("approved", "Genehmigen"), ("rejected", "Ablehnen")])
    reason = forms.CharField(max_length=300)


@never_cache
@require_safe
def index(request):
    members = profile_requests.manageable(request)
    rows = ProfileChangeRequest.objects.filter(member__in=members, outcome="pending").select_related(
        "member",
    ).order_by("created_at", "pk")
    return render(request, "members/profile_requests.html", {
        "page_obj": Paginator(rows, 25).get_page(request.GET.get("page")),
    })


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
def decide(request, key):
    profile_requests.manageable(request)
    form = DecisionForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Bitte eine gültige Entscheidung und Begründung angeben.")
    else:
        try:
            profile_requests.decide(request, key, **form.cleaned_data)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            messages.success(request, "Änderungswunsch entschieden.")
    return redirect("member_admin:profile_requests")
