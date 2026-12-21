import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from payments import finance_integrity


class Command(BaseCommand):
    help = (
        "Check ledger, cash book, annual assessment and association invariants on a "
        "read-only PostgreSQL snapshot; never repair or expose personal data."
    )

    def handle(self, *args, **options):
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            findings = finance_integrity.scan()
        self.stdout.write(json.dumps({"ok": not findings, "findings": findings}, sort_keys=True))
        if findings:
            raise CommandError(
                "Finance integrity violations; investigate before further finance processing."
            )
