import os
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.core.deployment_checks import evaluate_release_settings


class Command(BaseCommand):
    help = 'Check production settings, database readiness, migrations, static collection, and required deployment variables.'

    def handle(self, *args, **options):
        failures, warnings = evaluate_release_settings(os.environ)
        for warning in warnings:
            self.stdout.write(self.style.WARNING(f'WARN: {warning}'))
        for failure in failures:
            self.stdout.write(self.style.ERROR(f'FAIL: {failure}'))
        try:
            connection.ensure_connection()
            plan = MigrationExecutor(connection).migration_plan(MigrationExecutor(connection).loader.graph.leaf_nodes())
            if plan:
                failures.append(f'{len(plan)} unapplied migration operation(s) remain.')
                self.stdout.write(self.style.ERROR(f'FAIL: {failures[-1]}'))
            else:
                self.stdout.write(self.style.SUCCESS('PASS: database connection and migrations are current.'))
        except Exception as exc:
            failures.append(f'database connection/migration check failed: {exc}')
            self.stdout.write(self.style.ERROR(f'FAIL: {failures[-1]}'))
        try:
            static_root = Path(settings.STATIC_ROOT)
            static_root.mkdir(parents=True, exist_ok=True)
            call_command('collectstatic', interactive=False, dry_run=True, verbosity=0)
            self.stdout.write(self.style.SUCCESS(f'PASS: static collection is ready at {static_root}.'))
        except Exception as exc:
            failures.append(f'static collection readiness failed: {exc}')
            self.stdout.write(self.style.ERROR(f'FAIL: {failures[-1]}'))
        if failures:
            raise CommandError(f'Release readiness failed with {len(failures)} blocking issue(s).')
        self.stdout.write(self.style.SUCCESS('Release readiness passed; review warnings before cutover.'))
