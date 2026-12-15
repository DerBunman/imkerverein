from unittest.mock import patch

import pytest

from accounts.models import RoleControl


@pytest.fixture
def local_cms():
    RoleControl.objects.get_or_create(pk=1)
    with (
        patch("accounts.role_admin.local_enabled", return_value=True),
        patch("website.context.local_preview_enabled", return_value=True),
        patch("website.views.local_preview_enabled", return_value=True),
    ):
        yield
