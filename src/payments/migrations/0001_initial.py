import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ("members", "0030_public_profile"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="Receivable",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(max_length=40)),
                ("reference", models.CharField(max_length=160)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="receivables", to="members.member")),
                ("amount_cents", models.PositiveBigIntegerField()),
                ("currency", models.CharField(default="EUR", max_length=3)),
                ("description", models.CharField(max_length=180)),
                ("due_on", models.DateField()),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["source","reference"], name="payments_receivable_source_ref"),
                models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_receivable_key_nonblank"),
                models.CheckConstraint(condition=models.Q(amount_cents__gte=0, amount_cents__lte=1000000000000), name="payments_receivable_amount"),
                models.CheckConstraint(condition=models.Q(currency="EUR"), name="payments_receivable_eur"),
            ]},
        ),
        migrations.CreateModel(
            name="ReceivableAdjustment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(max_length=40)),
                ("reference", models.CharField(max_length=160)),
                ("receivable", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="adjustments", to="payments.receivable")),
                ("delta_cents", models.BigIntegerField()),
                ("reason", models.CharField(max_length=300)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["source","reference"], name="payments_adjustment_source_ref"),
                models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_adjustment_key_nonblank"),
                models.CheckConstraint(condition=models.Q(delta_cents__gte=-1000000000000, delta_cents__lte=1000000000000) & ~models.Q(delta_cents=0), name="payments_adjustment_amount"),
            ]},
        ),
        migrations.CreateModel(
            name="CaptureExpectation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider", models.CharField(max_length=40)),
                ("order_reference", models.CharField(max_length=160)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="capture_expectations", to="members.member")),
                ("amount_cents", models.PositiveBigIntegerField()),
                ("currency", models.CharField(default="EUR", max_length=3)),
                ("recipient_reference", models.CharField(max_length=160)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["provider","order_reference"], name="payments_expected_order"),
                models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_expected_amount"),
                models.CheckConstraint(condition=models.Q(currency="EUR"), name="payments_expected_eur"),
                models.CheckConstraint(condition=~models.Q(provider="") & ~models.Q(order_reference="") & ~models.Q(recipient_reference=""), name="payments_expected_nonblank"),
            ]},
        ),
        migrations.CreateModel(
            name="Payment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(max_length=40)),
                ("reference", models.CharField(max_length=160)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="payments", to="members.member")),
                ("amount_cents", models.PositiveBigIntegerField()),
                ("currency", models.CharField(default="EUR", max_length=3)),
                ("method", models.CharField(max_length=12, choices=[("bank", "Überweisung"), ("cash", "Bar"), ("capture", "Provider")])),
                ("expectation", models.OneToOneField(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT, related_name="payment", to="payments.captureexpectation")),
                ("reason", models.CharField(max_length=300)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["source","reference"], name="payments_payment_source_ref"),
                models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_payment_key_nonblank"),
                models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_payment_amount"),
                models.CheckConstraint(condition=models.Q(currency="EUR"), name="payments_payment_eur"),
                models.CheckConstraint(condition=(models.Q(method="capture", expectation__isnull=False) | models.Q(method__in=["bank", "cash"], expectation__isnull=True)), name="payments_payment_method"),
            ]},
        ),
        migrations.CreateModel(
            name="Allocation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(max_length=40)),
                ("reference", models.CharField(max_length=160)),
                ("payment", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="allocations", to="payments.payment")),
                ("receivable", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="allocations", to="payments.receivable")),
                ("amount_cents", models.PositiveBigIntegerField()),
                ("reason", models.CharField(max_length=300)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["source","reference"], name="payments_allocation_source_ref"),
                models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_allocation_key_nonblank"),
                models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_allocation_amount"),
            ]},
        ),
        migrations.CreateModel(
            name="Refund",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(max_length=40)),
                ("reference", models.CharField(max_length=160)),
                ("payment", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="refunds", to="payments.payment")),
                ("amount_cents", models.PositiveBigIntegerField()),
                ("kind", models.CharField(max_length=12, choices=[("refund", "Erstattung"), ("reversal", "Rückbuchung")])),
                ("reason", models.CharField(max_length=300)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["source","reference"], name="payments_refund_source_ref"),
                models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_refund_key_nonblank"),
                models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_refund_amount"),
                models.CheckConstraint(condition=models.Q(kind__in=["refund", "reversal"]), name="payments_refund_kind"),
            ]},
        ),
        migrations.CreateModel(
            name="AllocationRelease",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(max_length=40)),
                ("reference", models.CharField(max_length=160)),
                ("allocation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="releases", to="payments.allocation")),
                ("refund", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="releases", null=True, blank=True, to="payments.refund")),
                ("amount_cents", models.PositiveBigIntegerField()),
                ("reason", models.CharField(max_length=300)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["source","reference"], name="payments_release_source_ref"),
                models.CheckConstraint(condition=~models.Q(source="") & ~models.Q(reference=""), name="payments_release_key_nonblank"),
                models.CheckConstraint(condition=models.Q(amount_cents__gte=1, amount_cents__lte=1000000000000), name="payments_release_amount"),
            ]},
        ),
        migrations.CreateModel(
            name="CaptureReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider", models.CharField(max_length=40)),
                ("capture_reference", models.CharField(max_length=160)),
                ("order_reference", models.CharField(max_length=160)),
                ("evidence_digest", models.CharField(max_length=64)),
                ("amount_cents", models.BigIntegerField()),
                ("currency", models.CharField(max_length=3)),
                ("code", models.CharField(max_length=40)),
                ("expectation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reviews", null=True, blank=True, to="payments.captureexpectation")),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["provider","capture_reference","evidence_digest","code"], name="payments_review_evidence"),
            ]},
        ),
    ]
