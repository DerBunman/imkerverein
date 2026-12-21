import re

from django.db import migrations

AUTO_GENERATED = re.compile(r"^IV-[0-9a-f]{32}$")


def assign_sequential_numbers(apps, schema_editor):
    """Replace long auto-generated UUID numbers with short sequential numbers.

    Imported or explicitly assigned legacy member numbers stay unchanged. New
    numbers start after the highest existing numeric member number so existing
    references remain collision-free.
    """
    Member = apps.get_model("members", "Member")
    members = list(Member.objects.all().order_by("created_at", "pk"))
    numeric = [
        int(member.member_number)
        for member in members
        if isinstance(member.member_number, str)
        and member.member_number.isascii()
        and member.member_number.isdigit()
    ]
    next_number = max(numeric, default=0) + 1
    for member in members:
        if AUTO_GENERATED.fullmatch(member.member_number or ""):
            member.member_number = str(next_number)
            next_number += 1
            member.save(update_fields=["member_number"])


class Migration(migrations.Migration):
    dependencies = [("members", "0033_membership_type_archive")]
    operations = [
        migrations.RunPython(assign_sequential_numbers, migrations.RunPython.noop),
    ]
