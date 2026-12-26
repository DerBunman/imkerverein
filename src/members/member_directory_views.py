from django.core.paginator import Paginator
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from . import member_directory


@never_cache
@require_safe
def index(request):
    viewer = member_directory.require_member(request)
    members = member_directory.directory_members(timezone.localdate())
    page = Paginator(members, member_directory.PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "members/member_directory.html", {
        "page_obj": page, "viewer": viewer,
    })
