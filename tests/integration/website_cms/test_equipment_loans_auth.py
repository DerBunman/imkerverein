"""Authentication/MFA boundary tests for #87 loan endpoints with real Argon2 hashing."""
from http import HTTPStatus

import pytest
from django.test import Client
from django.urls import reverse

from accounts.models import User

from .test_equipment_loans import issue, scenario

pytestmark = pytest.mark.django_db


def test_loan_endpoints_require_authentication_and_mfa(local_cms, settings):
    assert settings.PASSWORD_HASHERS[0] == "django.contrib.auth.hashers.Argon2PasswordHasher"
    request, manager, _, asset, _, member, _ = scenario(local_cms, "loan-auth")
    assert User.objects.get(pk=manager.pk).password.startswith("argon2$")
    loan = issue(request, asset, member)
    admin_paths = [
        reverse("equipment_admin:loan_list"),
        reverse("equipment_admin:loan_create"),
        reverse("equipment_admin:loan_detail", args=[loan.pk]),
        reverse("equipment_admin:reminder_settings"),
    ]
    export_paths = [
        reverse("equipment_admin:inventory_export"),
        reverse("equipment_admin:loan_export"),
    ]
    member_paths = [
        reverse("equipment:my_loans"),
        reverse("equipment:my_transfers"),
        reverse("equipment:member_loan_detail", args=[loan.pk]),
    ]
    anonymous = Client()
    for path in admin_paths + member_paths:
        assert anonymous.get(path).status_code == HTTPStatus.FORBIDDEN
    for path in export_paths:
        assert anonymous.get(path).status_code == HTTPStatus.METHOD_NOT_ALLOWED
        assert anonymous.post(path).status_code == HTTPStatus.FORBIDDEN
    password_only = Client()
    password_only.force_login(manager)
    for path in admin_paths:
        assert password_only.get(path).status_code == HTTPStatus.FORBIDDEN
    for path in export_paths:
        assert password_only.post(path).status_code == HTTPStatus.FORBIDDEN
