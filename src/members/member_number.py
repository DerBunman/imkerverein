"""Visible, sequential member numbers; internal identity stays the UUID primary key."""
from .models import Member


def next_member_number() -> str:
    """Return the next free numeric member number.

    Creation services hold the shared role control lock, so the lookup and
    subsequent insert are serialized. Non-numeric legacy/imported numbers are
    preserved and ignored for the numeric sequence.
    """
    numbers = []
    for value in Member.objects.values_list("member_number", flat=True).iterator():
        if isinstance(value, str) and value.isascii() and value.isdigit():
            numbers.append(int(value))
    return str(max(numbers, default=0) + 1)
