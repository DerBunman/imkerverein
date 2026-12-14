"""Real PostgreSQL locking for simultaneous factor replay attempts."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pyotp
import pytest
from django.db import close_old_connections
from django.test import Client
from django.urls import reverse

from accounts import mfa
from accounts.models import MFADevice, MFARecoveryCode, User

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("factor", ["totp", "recovery"])
def test_two_sessions_cannot_reuse_same_factor(factor):
    user = User.objects.create_user(
        "concurrent-mfa@example.invalid", password="Synthetic concurrent MFA passphrase 39!",
    )
    seed = pyotp.random_base32()
    device = MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, seed))
    if factor == "totp":
        code = pyotp.TOTP(seed).now()
    else:
        code = mfa.new_recovery_codes(device)[0]
    clients = [Client(), Client()]
    for client in clients:
        client.force_login(user)
    barrier = Barrier(2)

    def verify(client):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            response = client.post(reverse("accounts:mfa_challenge"), {"code": code})
            return response.status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(verify, clients))
    # A losing recovery request may already have its session invalidated and
    # redirect to login; distinguish by the resulting home access, not 302 alone.
    if factor == "totp":
        assert sorted(results) == [200, 302]
        device.refresh_from_db()
        assert device.last_timecode >= 0
    else:
        assert MFARecoveryCode.objects.filter(device=device, used_at__isnull=False).count() == 1
        user.refresh_from_db()
        assert user.mfa_epoch == 1
    assert sorted(client.get(reverse("accounts:home")).status_code for client in clients) == [200, 302]
