from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.contrib.postgres.operations import BtreeGistExtension
from django.db import migrations, models
from django.db.models.functions import ExtractYear, Lower


class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        BtreeGistExtension(),
        migrations.CreateModel(
            name="Member",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)),
                ("member_number", models.CharField(max_length=40, unique=True, editable=False)),
                ("user", models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="club_member")),
                ("salutation", models.CharField(max_length=80, blank=True)),
                ("given_names", models.CharField(max_length=150)),
                ("family_name", models.CharField(max_length=150)),
                ("street", models.CharField(max_length=200, blank=True)),
                ("postal_code", models.CharField(max_length=20, blank=True)),
                ("locality", models.CharField(max_length=160, blank=True)),
                ("phone", models.CharField(max_length=80, blank=True)),
                ("mobile", models.CharField(max_length=80, blank=True)),
                ("contact_email", models.EmailField(blank=True)),
                ("legacy_source", models.CharField(max_length=100, blank=True)),
                ("legacy_reference", models.CharField(max_length=100, blank=True)),
                ("first_entry_year", models.PositiveSmallIntegerField(null=True, blank=True)),
                ("first_entry_date", models.DateField(null=True, blank=True)),
                ("archived_at", models.DateTimeField(null=True, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_number_not_blank", condition=~models.Q(member_number="")),
                models.CheckConstraint(name="members_names_not_blank", condition=~models.Q(given_names="") & ~models.Q(family_name="")),
                models.CheckConstraint(name="members_entry_year_range", condition=(models.Q(first_entry_year__isnull=True) | models.Q(first_entry_year__gte=1, first_entry_year__lte=9999))),
                models.CheckConstraint(name="members_entry_date_precision", condition=(models.Q(first_entry_date__isnull=True) | (models.Q(first_entry_year__isnull=False) & models.Q(first_entry_year=ExtractYear("first_entry_date"))))),
            ]},
        ),
        migrations.CreateModel(
            name="MembershipType",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=40, unique=True, editable=False)),
                ("name", models.CharField(max_length=120, unique=True)),
                ("description", models.TextField(blank=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(Lower("name"), name="members_type_name_ci_unique"),
                models.CheckConstraint(name="members_type_nonempty", condition=~models.Q(key="") & ~models.Q(name="")),
            ]},
        ),
        migrations.CreateModel(
            name="MembershipTypeVersion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("membership_type", models.ForeignKey("members.membershiptype", on_delete=models.PROTECT, related_name="versions")),
                ("valid_from", models.DateField(null=True, blank=True)),
                ("valid_until", models.DateField(null=True, blank=True)),
                ("local_fee_exempt", models.BooleanField(null=True, blank=True)),
                ("colony_reporting_required", models.BooleanField(null=True, blank=True)),
                ("voting_eligible", models.BooleanField(null=True, blank=True)),
                ("collective_orders_eligible", models.BooleanField(null=True, blank=True)),
                ("equipment_loans_eligible", models.BooleanField(null=True, blank=True)),
                ("default_association_fee_group", models.CharField(max_length=80, blank=True)),
                ("approved_at", models.DateTimeField(null=True, blank=True)),
                ("approved_by", models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True)),
                ("created_by", models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_type_version_interval", condition=(models.Q(valid_from__isnull=True, valid_until__isnull=True) | (models.Q(valid_from__isnull=False) & (models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))))),
                models.CheckConstraint(name="members_type_approval_pair", condition=(models.Q(approved_at__isnull=True, approved_by__isnull=True) | models.Q(approved_at__isnull=False, approved_by__isnull=False, valid_from__isnull=False))),
                ExclusionConstraint(name="members_type_approved_no_overlap", expressions=[
                ("membership_type", RangeOperators.EQUAL),
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ], condition=models.Q(approved_at__isnull=False)),
            ]},
        ),
        migrations.CreateModel(
            name="Membership",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("member", models.ForeignKey("members.member", on_delete=models.PROTECT, related_name="memberships")),
                ("membership_type", models.ForeignKey("members.membershiptype", on_delete=models.PROTECT, related_name="memberships")),
                ("valid_from", models.DateField()),
                ("valid_until", models.DateField(null=True, blank=True)),
                ("recorded_by", models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_membership_interval", condition=(models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))),
                ExclusionConstraint(name="members_membership_no_overlap", expressions=[
                ("member", RangeOperators.EQUAL),
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ]),
            ]},
        ),
        migrations.CreateModel(
            name="MembershipStatusPeriod",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("member", models.ForeignKey("members.member", on_delete=models.PROTECT, related_name="status_periods")),
                ("status", models.CharField(max_length=16, choices=[("pending", "Offen"), ("active", "Aktiv"), ("suspended", "Gesperrt"), ("ended", "Ausgetreten"), ("deceased", "Verstorben")])),
                ("valid_from", models.DateField()),
                ("valid_until", models.DateField(null=True, blank=True)),
                ("recorded_by", models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_status_interval", condition=(models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))),
                models.CheckConstraint(name="members_status_valid", condition=models.Q(status__in=["pending", "active", "suspended", "ended", "deceased"])),
                ExclusionConstraint(name="members_status_no_overlap", expressions=[
                ("member", RangeOperators.EQUAL),
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ]),
            ]},
        ),
        migrations.CreateModel(
            name="HonoraryAward",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("member", models.ForeignKey("members.member", on_delete=models.PROTECT, related_name="honorary_awards")),
                ("valid_from", models.DateField()),
                ("valid_until", models.DateField(null=True, blank=True)),
                ("resolution_reference", models.CharField(max_length=160, blank=True)),
                ("recorded_by", models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_honorary_interval", condition=(models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))),
                ExclusionConstraint(name="members_honorary_no_overlap", expressions=[
                ("member", RangeOperators.EQUAL),
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ]),
            ]},
        ),
        migrations.CreateModel(
            name="MembershipPolicyVersion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("mode", models.CharField(max_length=16, default="unconfirmed", choices=[("unconfirmed", "Ungeklärt"), ("exclusive", "Eigenständiger Typ"), ("additive", "Zusätzliche Auszeichnung")])),
                ("valid_from", models.DateField(null=True, blank=True)),
                ("valid_until", models.DateField(null=True, blank=True)),
                ("resolution_reference", models.CharField(max_length=160, blank=True)),
                ("approved_at", models.DateTimeField(null=True, blank=True)),
                ("approved_by", models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(name="members_policy_interval", condition=(models.Q(valid_from__isnull=True, valid_until__isnull=True) | (models.Q(valid_from__isnull=False) & (models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))))),
                models.CheckConstraint(name="members_policy_mode_valid", condition=models.Q(mode__in=["unconfirmed", "exclusive", "additive"])),
                models.CheckConstraint(name="members_policy_approval_pair", condition=(models.Q(approved_at__isnull=True, approved_by__isnull=True) | (models.Q(approved_at__isnull=False, approved_by__isnull=False, valid_from__isnull=False, mode__in=["exclusive", "additive"]) & ~models.Q(resolution_reference="")))),
                ExclusionConstraint(name="members_policy_no_overlap", expressions=[
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ], condition=models.Q(approved_at__isnull=False)),
            ]},
        ),
    ]
