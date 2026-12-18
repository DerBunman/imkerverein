from uuid import uuid4

import pyotp
import pytest
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import MFADevice
from events import personal_feed

from .test_event_services import verify_email
from .test_own_profile import create_profile

pytestmark = pytest.mark.django_db


def test_actual_mfa_replacement_invalidates_feed_and_permits_fresh_issue(local_cms):
    user, _, client = create_profile("feed-real-mfa-replacement")
    verify_email(user)
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    session = client.session
    session[mfa.MARKER] = {"user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp())}
    session.save()
    request = RequestFactory().post("/")
    request.user, request.session = user, client.session
    old_token = personal_feed.issue(request, operation_id=uuid4())
    old_url = reverse("private_event_feed", args=[old_token])
    assert Client().get(old_url).status_code == 200
    device_id = MFADevice.objects.get(user=user).pk

    assert mfa.start_enrollment(request, "Synthetic profile passphrase 39!")
    seed = mfa.decrypt_seed(user, request.session[mfa.PENDING]["seed"])
    assert mfa.finish_enrollment(request, pyotp.TOTP(seed).now())
    assert MFADevice.objects.get(user=user).pk == device_id
    assert Client().get(old_url).status_code == 404
    new_token = personal_feed.issue(request, operation_id=uuid4())
    assert Client().get(reverse("private_event_feed", args=[new_token])).status_code == 200
    assert Client().get(old_url).status_code == 404
    # A real recovery-code use increments the same credential epoch.
    # Obtain a fresh synthetic recovery code through the existing lifecycle.
    codes = mfa.new_recovery_codes(MFADevice.objects.get(user=user))
    assert mfa.verify_factor(request, codes[0])
    assert Client().get(reverse("private_event_feed", args=[new_token])).status_code == 404
