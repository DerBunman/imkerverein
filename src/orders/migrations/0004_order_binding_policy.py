from django.db import migrations, models


def guard_binding_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if apps.get_model("orders", "Order").objects.using(alias).exists():
        raise RuntimeError("Rollback would discard collective order data and binding policy.")


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0003_binding_order_labels"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="binding",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.RunPython(migrations.RunPython.noop, guard_binding_reverse),
    ]
