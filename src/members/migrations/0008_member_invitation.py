import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0007_member_administration"),
        ("accounts", "0015_completed_login"),
    ]
    operations = [
        migrations.CreateModel(
            name="MemberInvitation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("invitation", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="member_binding", to="accounts.invitation")),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="account_invitations", to="members.member")),
            ],
        ),
    ]
