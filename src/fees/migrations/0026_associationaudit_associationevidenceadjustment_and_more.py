"""Extend association evidence with immutable corrections and export audit (#96).

Upgrade note: this migration changed after the earlier local candidates
(2bd0ee6/a36e400/b8353ead/c130e9e) for the strict rebate backfill (anchored
positive template only; rejection of question/signed/ambiguous wording).
Local/test databases that already applied the earlier version must be rebuilt;
it is not merged.
"""

import re

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

REBATE_CENTS = 210
QUESTION_OR_SIGN_PATTERN = re.compile(r"[?？]|(?<!\w)[-+\u2212]\s*(?:2,10|2\.10)")
NEGATION_PATTERN = re.compile(
    r"\b(?:kein\w*|nicht|ohne|entfällt|unklar\w*|ungeklärt|unbekannt|offen|fraglich|"
    r"frage\w*|eventuell|vielleicht|möglicherweise|vermutlich|annahme|vorbehalten|"
    r"geplant|prüfen|klären|zu prüfen|zu klären|negativ\w*|minus)\b",
)
REBATE_AMOUNT_PATTERN = r"(?:2,10|2\.10)\s*(?:eur|€)"
REBATE_PATTERNS = (
    re.compile(
        rf"^(?:quelle\s*:\s*)?kreisrückvergütung\s*:?\s*{REBATE_AMOUNT_PATTERN}"
        r"(?:\s+im\s+(?:ivr-)?beitrag\s+enthalten)?\s*[.!]?$",
    ),
    re.compile(
        rf"^(?:quelle\s*:\s*)?{REBATE_AMOUNT_PATTERN}\s*kreisrückvergütung"
        r"(?:\s+im\s+(?:ivr-)?beitrag\s+enthalten)?\s*[.!]?$",
    ),
)


def _explicit_rebate_note(note):
    """Only an unambiguous positive statement of exactly 2.10 EUR is accepted.

    The whole normalized note must match a single affirmative template;
    question marks, signed/negative amounts, uncertain/questioning wording and
    any additional or alternative information are rejected fail-closed.
    """
    text = " ".join(str(note or "").replace("\u00a0", " ").split()).lower()
    if not text or QUESTION_OR_SIGN_PATTERN.search(text) or NEGATION_PATTERN.search(text):
        return False
    return any(pattern.fullmatch(text) for pattern in REBATE_PATTERNS)


def backfill_rebates(apps, schema_editor):
    """Backfill only tariffs explicitly marked with the 2.10 EUR district rebate.

    Unmarked tariffs, negated notes, other amounts (for example 3.50 EUR),
    other years, approved plans, special tariffs, group tariffs and
    zero/unknown amounts stay NULL instead of guessing.
    """
    alias = schema_editor.connection.alias
    rate_model = apps.get_model("fees", "FeeRate")
    item_model = apps.get_model("fees", "FeeItem")
    ivr_ids = list(item_model.objects.using(alias).filter(key="IVR").values_list("pk", flat=True))
    if not ivr_ids:
        return
    candidates = rate_model.objects.using(alias).filter(
        item_id__in=ivr_ids,
        enabled=True,
        scope="type",
        membership_type__isnull=False,
        association_group__isnull=True,
        membership_type__is_active=True,
        membership_type__archived_at__isnull=True,
        schedule__matrix_mode=True,
        schedule__approved_at__isnull=True,
        basis="annual",
        annual_cents__isnull=False,
        annual_cents__gte=REBATE_CENTS,
        includes_district_rebate_cents__isnull=True,
    ).order_by("pk").values_list("pk", "source_note")
    marked = [pk for pk, note in candidates if _explicit_rebate_note(note)]
    if marked:
        rate_model.objects.using(alias).filter(pk__in=marked).update(
            includes_district_rebate_cents=REBATE_CENTS,
        )


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    for model_name in ("AssociationAudit", "AssociationEvidenceAdjustment", "AssociationExportRun"):
        if apps.get_model("fees", model_name).objects.using(alias).exists():
            raise RuntimeError(
                "Rollback would discard documented association accountability data.",
            )
    evidence = apps.get_model("fees", "AssociationEvidence").objects.using(alias)
    if evidence.filter(kind="invoice").exists() or evidence.exclude(reason="").exists() \
            or evidence.filter(submission_id__isnull=False).exists():
        raise RuntimeError(
            "Rollback would discard extended association evidence fields or invoice evidence.",
        )
    rates = apps.get_model("fees", "FeeRate").objects.using(alias)
    if rates.filter(includes_district_rebate_cents__isnull=False).exists():
        raise RuntimeError(
            "Rollback would discard maintained district rebate values.",
        )


CREATE_TRIGGERS = """
CREATE FUNCTION fees_guard_association_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Verbandsnachweise und Korrekturen sind unveränderlich.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER fees_association_evidence_immutable
BEFORE UPDATE OR DELETE ON fees_associationevidence
FOR EACH ROW EXECUTE FUNCTION fees_guard_association_immutable();

CREATE TRIGGER fees_association_adjustment_immutable
BEFORE UPDATE OR DELETE ON fees_associationevidenceadjustment
FOR EACH ROW EXECUTE FUNCTION fees_guard_association_immutable();

CREATE TRIGGER fees_association_audit_immutable
BEFORE UPDATE OR DELETE ON fees_associationaudit
FOR EACH ROW EXECUTE FUNCTION fees_guard_association_immutable();

CREATE TRIGGER fees_association_exportrun_immutable
BEFORE UPDATE OR DELETE ON fees_associationexportrun
FOR EACH ROW EXECUTE FUNCTION fees_guard_association_immutable();

CREATE FUNCTION fees_guard_rate_rebate() RETURNS trigger AS $$
DECLARE item_key text;
BEGIN
    IF NEW.includes_district_rebate_cents IS NULL OR NEW.includes_district_rebate_cents = 0 THEN
        RETURN NEW;
    END IF;
    SELECT key INTO item_key FROM fees_feeitem WHERE id = NEW.item_id;
    IF item_key IS DISTINCT FROM 'IVR' THEN
        RAISE EXCEPTION 'Eine Kreisrückvergütung ist nur bei IVR-Tarifen zulässig.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.basis <> 'annual' OR NEW.annual_cents IS NULL
            OR NEW.includes_district_rebate_cents > NEW.annual_cents THEN
        RAISE EXCEPTION 'Die Kreisrückvergütung erfordert einen bekannten jährlichen IVR-Betrag.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER fees_feerate_rebate_guard
BEFORE INSERT OR UPDATE ON fees_feerate
FOR EACH ROW EXECUTE FUNCTION fees_guard_rate_rebate();
"""

REVERSE_TRIGGERS = """
DROP TRIGGER IF EXISTS fees_association_evidence_immutable ON fees_associationevidence;
DROP TRIGGER IF EXISTS fees_association_adjustment_immutable ON fees_associationevidenceadjustment;
DROP TRIGGER IF EXISTS fees_association_audit_immutable ON fees_associationaudit;
DROP TRIGGER IF EXISTS fees_association_exportrun_immutable ON fees_associationexportrun;
DROP FUNCTION IF EXISTS fees_guard_association_immutable();
DROP TRIGGER IF EXISTS fees_feerate_rebate_guard ON fees_feerate;
DROP FUNCTION IF EXISTS fees_guard_rate_rebate();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('fees', '0025_association_report_evidence_keys'),
        ('members', '0033_membership_type_archive'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='AssociationAudit',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(max_length=32)),
                ('reason', models.CharField(blank=True, default='', max_length=300)),
                ('details', models.JSONField(default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.CreateModel(
            name='AssociationEvidenceAdjustment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('submission_id', models.UUIDField(editable=False, unique=True)),
                ('amount_delta_cents', models.BigIntegerField()),
                ('occurred_on', models.DateField()),
                ('reference', models.CharField(max_length=160)),
                ('reason', models.CharField(max_length=300)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.CreateModel(
            name='AssociationExportRun',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('breakdown', 'Soll/Ist-Auswertung'), ('package', 'Nachmeldepaket'), ('summary', 'Beitragsauswertung (Alt-CSV)')], max_length=12)),
                ('file_format', models.CharField(default='csv', max_length=8)),
                ('as_of_date', models.DateField(blank=True, null=True)),
                ('row_count', models.PositiveIntegerField()),
                ('sections', models.JSONField(default=list)),
                ('filtered', models.BooleanField(default=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.RemoveConstraint(
            model_name='associationevidence',
            name='fees_association_evidence_amount',
        ),
        migrations.AddField(
            model_name='associationevidence',
            name='reason',
            field=models.CharField(blank=True, default='', max_length=300),
        ),
        migrations.AddField(
            model_name='associationevidence',
            name='liability_recipient',
            field=models.CharField(blank=True, default='', max_length=180),
        ),
        migrations.AddField(
            model_name='associationevidence',
            name='submission_id',
            field=models.UUIDField(blank=True, editable=False, null=True, unique=True),
        ),
        migrations.AddField(
            model_name='feerate',
            name='includes_district_rebate_cents',
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name='associationevidence',
            name='kind',
            field=models.CharField(choices=[('report', 'Meldung'), ('remittance', 'Abführung'), ('invoice', 'Verbandsrechnung')], max_length=12),
        ),
        migrations.AddConstraint(
            model_name='associationevidence',
            constraint=models.CheckConstraint(condition=models.Q(('kind__in', ['report', 'remittance', 'invoice'])), name='fees_association_evidence_kind'),
        ),
        migrations.AddConstraint(
            model_name='associationevidence',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('amount_cents__isnull', True), ('kind', 'report')), models.Q(('amount_cents__gt', 0), ('amount_cents__isnull', False), ('kind__in', ['remittance', 'invoice'])), _connector='OR'), name='fees_association_evidence_amount'),
        ),
        migrations.AddConstraint(
            model_name='feerate',
            constraint=models.CheckConstraint(
                condition=models.Q(('includes_district_rebate_cents__isnull', True))
                | models.Q(('includes_district_rebate_cents__lte', 1000000000)),
                name='fees_rate_rebate_limit',
            ),
        ),
        migrations.AddConstraint(
            model_name='feerate',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(('includes_district_rebate_cents__isnull', True))
                    | models.Q(('includes_district_rebate_cents', 0))
                    | models.Q(('annual_cents__isnull', False), ('basis', 'annual'),
                               ('includes_district_rebate_cents__lte', models.F('annual_cents')))
                ),
                name='fees_rate_rebate_within_annual',
            ),
        ),
        migrations.AddField(
            model_name='associationaudit',
            name='actor',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='associationaudit',
            name='campaign',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='members.colonyreportingyear'),
        ),
        migrations.AddField(
            model_name='associationaudit',
            name='evidence',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='audit_events', to='fees.associationevidence'),
        ),
        migrations.AddField(
            model_name='associationevidenceadjustment',
            name='actor',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='associationevidenceadjustment',
            name='evidence',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='adjustments', to='fees.associationevidence'),
        ),
        migrations.AddField(
            model_name='associationaudit',
            name='adjustment',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='audit_events', to='fees.associationevidenceadjustment'),
        ),
        migrations.AddField(
            model_name='associationexportrun',
            name='actor',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='associationexportrun',
            name='campaign',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='members.colonyreportingyear'),
        ),
        migrations.AddConstraint(
            model_name='associationevidenceadjustment',
            constraint=models.UniqueConstraint(fields=('evidence', 'reference'), name='fees_association_adjustment_reference_unique'),
        ),
        migrations.AddConstraint(
            model_name='associationevidenceadjustment',
            constraint=models.CheckConstraint(condition=models.Q(('amount_delta_cents__gte', -1000000000000), ('amount_delta_cents__lte', 1000000000000), models.Q(('amount_delta_cents', 0), _negated=True)), name='fees_association_adjustment_amount'),
        ),
        migrations.AddConstraint(
            model_name='associationevidenceadjustment',
            constraint=models.CheckConstraint(condition=models.Q(('reference', ''), _negated=True), name='fees_association_adjustment_reference'),
        ),
        migrations.AddConstraint(
            model_name='associationevidenceadjustment',
            constraint=models.CheckConstraint(condition=models.Q(('reason', ''), _negated=True), name='fees_association_adjustment_reason'),
        ),
        migrations.AddConstraint(
            model_name='associationaudit',
            constraint=models.CheckConstraint(condition=models.Q(('action', ''), _negated=True), name='fees_association_audit_action'),
        ),
        migrations.AddConstraint(
            model_name='associationexportrun',
            constraint=models.CheckConstraint(condition=models.Q(('file_format', 'csv')), name='fees_association_export_format'),
        ),
        migrations.AddConstraint(
            model_name='associationexportrun',
            constraint=models.CheckConstraint(condition=models.Q(('kind__in', ['breakdown', 'package', 'summary'])), name='fees_association_export_kind'),
        ),
        migrations.RunSQL(CREATE_TRIGGERS, REVERSE_TRIGGERS),
        migrations.RunPython(backfill_rebates, guard_reverse),
    ]
