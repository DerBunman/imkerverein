from django.db import migrations, models


def mark_existing_archives(apps, schema_editor):
    notice = apps.get_model("fees", "AssessmentNotice")
    document = apps.get_model("fees", "AssessmentDocument")
    notice.objects.filter(pk__in=document.objects.values("notice_id")).update(document_required=True)


class Migration(migrations.Migration):
    dependencies = [("fees", "0014_assessment_document")]
    operations = [
        migrations.AddField(
            model_name="assessmentnotice", name="document_required", field=models.BooleanField(default=False),
        ),
        migrations.RunPython(mark_existing_archives, migrations.RunPython.noop),
    ]
