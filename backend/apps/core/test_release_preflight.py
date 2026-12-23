import json
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from .release_preflight import assess_preflight


POSTGRES = {
    'DJANGO_DEBUG': 'false',
    'DATABASE_ENGINE': 'postgres',
    'DATABASE_NAME': 'grocerypilot_staging',
    'DATABASE_USER': 'grocerypilot',
    'DATABASE_PASSWORD': 'test-only-value',
    'DATABASE_HOST': 'db',
    'DATABASE_PORT': '5432',
}
VALUES = {key: POSTGRES[key] for key in (
    'DATABASE_NAME', 'DATABASE_USER', 'DATABASE_PASSWORD', 'DATABASE_HOST', 'DATABASE_PORT',
)}


class ProductionPreflightAssessmentTests(SimpleTestCase):
    def test_accepts_postgres_with_one_default_and_no_pending_migrations(self):
        report = assess_preflight(POSTGRES, 'postgres', VALUES, [{'pk': 1, 'code': 'MAIN'}], [])
        self.assertEqual(report['status'], 'pass')
        self.assertEqual(report['blockers'], [])

    def test_rejects_sqlite_in_production_mode(self):
        report = assess_preflight(POSTGRES, 'sqlite', VALUES, [{'pk': 1, 'code': 'MAIN'}], [])
        self.assertIn('database.engine', {item['code'] for item in report['blockers']})

    def test_reports_missing_database_configuration_without_values(self):
        report = assess_preflight(POSTGRES, 'postgres', {}, [{'pk': 1, 'code': 'MAIN'}], [])
        message = ' '.join(item['message'] for item in report['blockers'])
        self.assertIn('DATABASE_PASSWORD', message)
        self.assertNotIn('test-only-value', message)

    def test_reports_duplicate_default_locations(self):
        report = assess_preflight(
            POSTGRES, 'postgres', VALUES,
            [{'pk': 1, 'code': 'MAIN'}, {'pk': 2, 'code': 'DEMO-MAIN'}], [],
        )
        self.assertIn('location.default_count', {item['code'] for item in report['blockers']})
        self.assertIn('MAIN', report['blockers'][0]['message'] + report['blockers'][-1]['message'])

    def test_reports_pending_migrations(self):
        report = assess_preflight(POSTGRES, 'postgres', VALUES, [{'pk': 1, 'code': 'MAIN'}], ['core.0008_purchase_idempotency_key'])
        self.assertIn('migrations.pending', {item['code'] for item in report['blockers']})


class ProductionPreflightCommandTests(SimpleTestCase):
    def test_blocked_command_exits_non_zero_and_json_has_no_password(self):
        report = assess_preflight(POSTGRES, 'sqlite', VALUES, [], [])
        stdout = StringIO()
        with patch('apps.core.management.commands.production_release_preflight.collect_preflight', return_value=report), \
                self.assertRaises(CommandError):
            call_command('production_release_preflight', as_json=True, stdout=stdout)
        parsed = json.loads(stdout.getvalue())
        self.assertEqual(parsed['status'], 'blocked')
        self.assertNotIn(POSTGRES['DATABASE_PASSWORD'], stdout.getvalue())
