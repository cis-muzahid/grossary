from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from apps.core.deployment_checks import evaluate_release_settings
from apps.core.migration_tools import compare_reports, refuse_same_database, safety_mode
from config.settings import build_database_config


class DeploymentSettingsTests(SimpleTestCase):
    def test_sqlite_remains_the_local_default(self):
        database = build_database_config('sqlite', Path('/tmp/grocerypilot'), {})
        self.assertEqual(database['default']['ENGINE'], 'django.db.backends.sqlite3')
        self.assertEqual(database['default']['NAME'], Path('/tmp/grocerypilot/db.sqlite3'))
        self.assertEqual(settings.DATABASES['default']['ENGINE'], 'django.db.backends.sqlite3')

    def test_postgres_configuration_uses_environment_values(self):
        database = build_database_config('postgres', Path('/tmp/grocerypilot'), {
            'DATABASE_NAME': 'pos', 'DATABASE_USER': 'app', 'DATABASE_PASSWORD': 'secret',
            'DATABASE_HOST': 'db', 'DATABASE_PORT': '5432', 'DATABASE_CONN_MAX_AGE': '30',
            'DATABASE_SSLMODE': 'require',
        })['default']
        self.assertEqual(database['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(database['HOST'], 'db')
        self.assertEqual(database['CONN_MAX_AGE'], 30)
        self.assertEqual(database['OPTIONS']['sslmode'], 'require')

    def test_target_write_requires_confirmation(self):
        with self.assertRaises(CommandError):
            safety_mode(True, False, False, False)
        with self.assertRaises(CommandError):
            safety_mode(True, True, True, False)

    def test_dry_run_mode_does_not_require_confirmation(self):
        safety_mode(False, True, False, False)

    def test_same_sqlite_source_and_target_is_rejected(self):
        with self.assertRaises(CommandError):
            refuse_same_database(settings.DATABASES['default']['NAME'])

    def test_integrity_mismatch_is_reported(self):
        source = {'counts': {'core.Product': 2}, 'inventory_by_location': {}, 'product_stock_total': '2', 'default_location_balance_total': '2', 'default_location': {'id': 1, 'code': 'MAIN'}}
        target = {'counts': {'core.Product': 1}, 'inventory_by_location': {}, 'product_stock_total': '1', 'default_location_balance_total': '1', 'default_location': {'id': 1, 'code': 'MAIN'}}
        mismatches = compare_reports(source, target)
        self.assertTrue(any('core.Product' in mismatch for mismatch in mismatches))

    def test_release_settings_fail_without_production_values(self):
        failures, warnings = evaluate_release_settings({'DJANGO_DEBUG': 'true', 'DATABASE_ENGINE': 'sqlite'})
        self.assertGreaterEqual(len(failures), 4)
        self.assertTrue(warnings)
