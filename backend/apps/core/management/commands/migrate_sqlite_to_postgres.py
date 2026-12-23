import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.migration_tools import (SOURCE_ALIAS, add_source_connection, backup_sqlite, compare_reports,
                                       export_application_data, import_application_data, integrity_snapshot,
                                       is_fresh_migrated_target, model_counts, refuse_same_database, safety_mode, sqlite_path,
                                       validate_migrations, validate_target, internal_integrity_mismatches)


class Command(BaseCommand):
    help = 'Safely export application data from SQLite and optionally import it into the configured PostgreSQL database.'

    def add_arguments(self, parser):
        parser.add_argument('--source-sqlite', default=str(settings.BASE_DIR / 'db.sqlite3'))
        parser.add_argument('--backup-dir', default=str(settings.BASE_DIR / 'migration_backups'))
        parser.add_argument('--dry-run', action='store_true', help='Validate, back up, and export without writing to PostgreSQL.')
        parser.add_argument('--write-target', action='store_true', help='Permit the import phase.')
        parser.add_argument('--replace-target', action='store_true', help='Delete existing application data on the target before import.')
        parser.add_argument('--confirm-target', action='store_true', help='Explicitly confirm the requested target write.')

    def handle(self, *args, **options):
        confirmed = options['confirm_target'] or os.getenv('SQLITE_POSTGRES_CONFIRM') == 'I_UNDERSTAND_TARGET_WRITE'
        safety_mode(options['write_target'], options['dry_run'], confirmed, options['replace_target'])
        source = sqlite_path(options['source_sqlite'])
        refuse_same_database(source)
        validate_target()
        source_connection = add_source_connection(source)
        try:
            validate_migrations(SOURCE_ALIAS)
            backup, checksum, digest = backup_sqlite(source, options['backup_dir'])
            source_report = integrity_snapshot(SOURCE_ALIAS)
            source_integrity = internal_integrity_mismatches(source_report, 'source')
            if source_integrity:
                raise CommandError('Source integrity validation failed:\n' + '\n'.join(f'- {item}' for item in source_integrity))
            export_file = Path(options['backup_dir']).expanduser().resolve() / f'{source.stem}-{backup.stem.rsplit("-", 1)[-1]}.json'
            exported = export_application_data(SOURCE_ALIAS, export_file)
            target_counts = model_counts('default')
            fresh_migrated_target = is_fresh_migrated_target(target_counts)
            target_has_data = any(target_counts.values()) and not fresh_migrated_target
            if target_has_data and not options['replace_target']:
                raise CommandError('Target already contains application data. Use a fresh migrated database or explicitly add --replace-target --confirm-target.')
            self.stdout.write(self.style.SUCCESS('Source and target validation passed.'))
            self.stdout.write(f'SQLite backup: {backup} (sha256={digest})')
            self.stdout.write(f'Checksum file: {checksum}')
            self.stdout.write(f'Application export: {export_file} ({exported} objects; no environment secrets included)')
            if not options['write_target']:
                self.stdout.write(self.style.WARNING('DRY RUN: no writes were made to PostgreSQL.'))
                return
        finally:
            source_connection.close()
        from django.db import transaction
        with transaction.atomic(using='default'):
            import_application_data('default', export_file, options['replace_target'], fresh_migrated_target)
            mismatches = compare_reports(source_report, integrity_snapshot('default'))
            if mismatches:
                raise CommandError('Post-import integrity verification failed:\n' + '\n'.join(f'- {item}' for item in mismatches))
        self.stdout.write(self.style.SUCCESS('Import completed and all integrity checks passed.'))
