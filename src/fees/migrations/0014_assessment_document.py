import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("fees", "0013_manual_notice_delivery")]
    operations = [
        migrations.CreateModel(
            name="AssessmentDocument",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("content", models.BinaryField(editable=False)),
                ("sha256", models.CharField(editable=False, max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("notice", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                               related_name="document", to="fees.assessmentnotice")),
            ],
        ),
    ]
