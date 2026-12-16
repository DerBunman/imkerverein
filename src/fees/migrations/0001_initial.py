import django.db.models.deletion
from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ("members", "0030_public_profile"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="FeeRecipient",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=80, unique=True, editable=False)),
                ("name", models.CharField(max_length=180, unique=True)),
                ("is_active", models.BooleanField(default=True)),
                ("generation", models.PositiveIntegerField(default=0)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=~models.Q(key="") & ~models.Q(name=""), name="fees_recipient_nonblank"),
            ]},
        ),
        migrations.CreateModel(
            name="AssociationFeeGroup",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=80, unique=True, editable=False)),
                ("name", models.CharField(max_length=180, unique=True)),
                ("description", models.CharField(max_length=500, blank=True, default="")),
                ("is_active", models.BooleanField(default=True)),
                ("generation", models.PositiveIntegerField(default=0)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=~models.Q(key="") & ~models.Q(name=""), name="fees_group_nonblank"),
            ]},
        ),
        migrations.CreateModel(
            name="FeeItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=80, unique=True, editable=False)),
                ("name", models.CharField(max_length=180, unique=True)),
                ("recipient", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="items", to="fees.feerecipient")),
                ("purpose", models.CharField(max_length=500, blank=True, default="")),
                ("basis", models.CharField(max_length=12, choices=[["annual", "Jährlich"], ["per_colony", "Je Volk"], ["both", "Jährlich und je Volk"]])),
                ("scope", models.CharField(max_length=12, choices=[["type", "Mitgliedschaftstyp"], ["group", "Verbandsgruppe"]])),
                ("required", models.BooleanField(default=True)),
                ("option_group", models.CharField(max_length=80, blank=True, default="")),
                ("is_active", models.BooleanField(default=True)),
                ("generation", models.PositiveIntegerField(default=0)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(basis__in=["annual", "per_colony", "both"], scope__in=["type", "group"]), name="fees_item_basis_scope"),
                models.CheckConstraint(condition=models.Q(required=False) | models.Q(option_group=""), name="fees_item_required_no_option"),
                models.CheckConstraint(condition=~models.Q(key="") & ~models.Q(name=""), name="fees_item_nonblank"),
            ]},
        ),
        migrations.CreateModel(
            name="FeeSchedule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("year", models.PositiveSmallIntegerField()),
                ("version", models.PositiveIntegerField()),
                ("generation", models.PositiveIntegerField(default=0)),
                ("reporting_date", models.DateField(null=True, blank=True)),
                ("due_date", models.DateField(null=True, blank=True)),
                ("late_report_deadline", models.DateField(null=True, blank=True)),
                ("source_note", models.TextField(blank=True, default="")),
                ("decision", models.CharField(max_length=500, blank=True, default="")),
                ("approved_at", models.DateTimeField(null=True, blank=True)),
                ("approved_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", null=True, blank=True, to=settings.AUTH_USER_MODEL)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", null=True, blank=True, to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["year", "version"], name="fees_schedule_year_version"),
                models.CheckConstraint(condition=models.Q(year__gte=1900, year__lte=9999, version__gte=1), name="fees_schedule_valid_year"),
                models.CheckConstraint(condition=(models.Q(approved_at__isnull=True, approved_by__isnull=True) | models.Q(approved_at__isnull=False, approved_by__isnull=False)), name="fees_schedule_approval_pair"),
            ]},
        ),
        migrations.CreateModel(
            name="FeeRate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("schedule", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rates", to="fees.feeschedule")),
                ("item", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rates", to="fees.feeitem")),
                ("membership_type", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="fee_rates", null=True, blank=True, to="members.membershiptype")),
                ("association_group", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rates", null=True, blank=True, to="fees.associationfeegroup")),
                ("label", models.CharField(max_length=180)),
                ("recipient", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rates", to="fees.feerecipient")),
                ("recipient_name", models.CharField(max_length=180)),
                ("purpose", models.CharField(blank=True, default="", max_length=500)),
                ("basis", models.CharField(max_length=12, choices=[["annual", "Jährlich"], ["per_colony", "Je Volk"], ["both", "Jährlich und je Volk"]])),
                ("scope", models.CharField(max_length=12, choices=[["type", "Mitgliedschaftstyp"], ["group", "Verbandsgruppe"]])),
                ("required", models.BooleanField()),
                ("option_group", models.CharField(max_length=80, blank=True, default="")),
                ("annual_cents", models.PositiveBigIntegerField(null=True, blank=True)),
                ("per_colony_cents", models.PositiveBigIntegerField(null=True, blank=True)),
                ("enabled", models.BooleanField(default=True)),
                ("source_note", models.CharField(max_length=500, blank=True, default="")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["schedule", "item", "membership_type", "association_group"], name="fees_rate_scope_unique", nulls_distinct=False),
                models.CheckConstraint(condition=(models.Q(scope="type", membership_type__isnull=False, association_group__isnull=True) | models.Q(scope="group", membership_type__isnull=True, association_group__isnull=False) | models.Q(enabled=False, membership_type__isnull=True, association_group__isnull=True, scope__in=["type", "group"])), name="fees_rate_scope_valid"),
                models.CheckConstraint(condition=models.Q(basis__in=["annual", "per_colony", "both"]), name="fees_rate_basis_valid"),
                models.CheckConstraint(condition=(models.Q(basis="annual", per_colony_cents__isnull=True) | models.Q(basis="per_colony", annual_cents__isnull=True) | models.Q(basis="both")), name="fees_rate_amount_basis"),
                models.CheckConstraint(condition=models.Q(required=False) | models.Q(option_group=""), name="fees_rate_required_no_option"),
                models.CheckConstraint(condition=models.Q(annual_cents__isnull=True) | models.Q(annual_cents__lte=1000000000), name="fees_rate_annual_cents_limit"),
                models.CheckConstraint(condition=models.Q(per_colony_cents__isnull=True) | models.Q(per_colony_cents__lte=1000000000), name="fees_rate_per_colony_cents_limit"),
            ]},
        ),
        migrations.CreateModel(
            name="MemberFeeGroup",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="fee_groups", to="members.member")),
                ("group", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="memberships", to="fees.associationfeegroup")),
                ("valid_from", models.DateField()),
                ("valid_until", models.DateField(null=True, blank=True)),
                ("evidence", models.CharField(max_length=500)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")), name="fees_member_group_interval"),
                ExclusionConstraint(name="fees_member_group_no_overlap", expressions=[("member", RangeOperators.EQUAL), (models.Func("valid_from", "valid_until", models.Value("[)"), function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS)]),
            ]},
        ),
        migrations.CreateModel(
            name="FeeAudit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("target_kind", models.CharField(max_length=24)),
                ("target_id", models.PositiveBigIntegerField()),
                ("action", models.CharField(max_length=24)),
                ("before", models.JSONField(default=dict)),
                ("after", models.JSONField(default=dict)),
                ("reason", models.CharField(max_length=300)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
    ]
