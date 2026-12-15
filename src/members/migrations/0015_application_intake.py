from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0014_death_correction")]
    operations = [
        migrations.AddField(model_name="member", name="birth_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="member", name="initial_beekeeping", field=models.CharField(
            blank=True, default="", max_length=12, choices=[
                ("keeping", "Hält bereits Bienenvölker"),
                ("planning", "Möchte mit der Imkerei beginnen"),
                ("supporting", "Unterstützt den Verein ohne eigene Bienenhaltung"),
            ])),
        migrations.AddField(model_name="member", name="initial_colony_count", field=models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField(model_name="member", name="initial_reported_on", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="membershipapplication", name="salutation", field=models.CharField(blank=True, default="", max_length=80)),
        migrations.AddField(model_name="membershipapplication", name="birth_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="membershipapplication", name="mobile", field=models.CharField(blank=True, default="", max_length=80)),
        migrations.AddField(model_name="membershipapplication", name="beekeeping", field=models.CharField(
            blank=True, default="", max_length=12, choices=[
                ("keeping", "Hält bereits Bienenvölker"),
                ("planning", "Möchte mit der Imkerei beginnen"),
                ("supporting", "Unterstützt den Verein ohne eigene Bienenhaltung"),
            ])),
        migrations.AddField(model_name="membershipapplication", name="colony_count", field=models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField(model_name="membershipapplication", name="applicant_message", field=models.TextField(blank=True, default="", max_length=2000)),
        migrations.AddField(model_name="membershipapplication", name="statute_acknowledged", field=models.BooleanField(blank=True, null=True)),
    ]
