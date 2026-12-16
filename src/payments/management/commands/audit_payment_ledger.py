import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from payments import integrity


class Command(BaseCommand):
    help = "Check ledger invariants on a read-only PostgreSQL snapshot; never repair or expose personal data."

    def handle(self, *args, **options):
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            findings = integrity.scan()
        self.stdout.write(json.dumps({"ok": not findings, "findings": findings}, sort_keys=True))
        if findings:
            raise CommandError("Ledger integrity violations; investigate before further finance processing.")
