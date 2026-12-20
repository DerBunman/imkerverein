from django.db import migrations, models


def backfill_line_kind(apps, schema_editor):
    alias = schema_editor.connection.alias
    GoodsReceiptLine = apps.get_model("fulfillment", "GoodsReceiptLine")
    GoodsReceiptLine.objects.using(alias).filter(
        receipt__kind="correction",
    ).update(kind="correction")


def guard_existing_data(apps, schema_editor):
    alias = schema_editor.connection.alias
    SupplierOrder = apps.get_model("fulfillment", "SupplierOrder")
    if SupplierOrder.objects.using(alias).filter(
        version__gt=1, version_reason="",
    ).exists():
        raise RuntimeError(
            "Cannot enforce fulfillment version reason constraint: "
            "existing versioned supplier orders without reason exist.",
        )
    GoodsReceiptLine = apps.get_model("fulfillment", "GoodsReceiptLine")
    if GoodsReceiptLine.objects.using(alias).filter(
        models.Q(kind="receipt", quantity_delta__lt=0)
        | models.Q(kind="correction", quantity_delta=0),
    ).exists():
        raise RuntimeError(
            "Cannot enforce fulfillment receipt line kind constraint: "
            "incompatible existing receipt lines exist.",
        )


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in (
        "SupplierOrder", "SupplierOrderLine", "SupplierOrderCorrection",
        "SupplierOrderCorrectionLine", "GoodsReceipt", "GoodsReceiptLine",
        "OrderPickup", "OrderPickupLine", "OrderNotice", "FulfillmentAudit",
        "FulfillmentExportRun",
    ):
        if apps.get_model("fulfillment", name).objects.using(alias).exists():
            raise RuntimeError("Rollback would discard fulfillment data.")


class Migration(migrations.Migration):

    dependencies = [
        ("fulfillment", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="goodsreceiptline",
            name="kind",
            field=models.CharField(
                choices=[("receipt", "Wareneingang"), ("correction", "Korrektur")],
                default="receipt", max_length=12,
            ),
        ),
        migrations.RunPython(backfill_line_kind, migrations.RunPython.noop),
        migrations.RunPython(guard_existing_data, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="goodsreceiptline",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(kind__in=("receipt", "correction"))
                    & (
                        models.Q(kind="receipt", quantity_delta__gte=0)
                        | (models.Q(kind="correction") & ~models.Q(quantity_delta=0))
                    )
                ),
                name="fulfillment_receipt_line_kind_quantity",
            ),
        ),
        migrations.AddConstraint(
            model_name="supplierorder",
            constraint=models.CheckConstraint(
                condition=models.Q(version=1) | ~models.Q(version_reason=""),
                name="fulfillment_so_version_reason",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
