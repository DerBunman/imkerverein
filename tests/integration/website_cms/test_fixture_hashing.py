"""Guard the opt-in fixture boundary without changing production or test defaults."""
from django.contrib.auth.hashers import check_password, get_hasher, make_password


def test_fast_fixture_hashing_is_opt_in(fast_fixture_passwords):
    assert get_hasher().algorithm == "md5"
    encoded = make_password("fixture-only")
    assert check_password("fixture-only", encoded)
    assert not check_password("different-fixture", encoded)


def test_default_hashing_is_real_argon2():
    assert get_hasher().algorithm == "argon2"
