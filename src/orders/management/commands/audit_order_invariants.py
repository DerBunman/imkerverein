import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from orders import invariants


class Command(BaseCommand):
    help = (
        "Check orders.0009 amendment and shortfall credit invariants on a "
        "read-only PostgreSQL snapshot; never repair or expose personal data."
    )

    def handle(self, *args, **options):
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            findings = invariants.scan()
        self.stdout.write(json.dumps({"ok": not findings, "findings": findings}, sort_keys=True))
        if findings:
            raise CommandError(
                "Order invariant violations; investigate before further order or finance "
                "processing."
            )
