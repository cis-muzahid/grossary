import json
import os
import unittest
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from .cutover_readiness import assess_readiness, runtime_config_findings
from .models import Category, Customer, Order, Product

PRODUCTION_ENV = {
    'DJANGO_DEBUG': 'false',
    'DJANGO_ALLOWED_HOSTS': 'staging.example.com',
    'DJANGO_SECRET_KEY': 'staging-only-secret-value-not-for-production-use',
    'DATABASE_ENGINE': 'postgres',
    'DATABASE_NAME': 'grocerypilot_staging',
    'DATABASE_USER': 'grocerypilot',
    'DATABASE_PASSWORD': 'staging-password',
    'DATABASE_HOST': 'db',
    'DATABASE_PORT': '5432',
    'DJANGO_CSRF_TRUSTED_ORIGINS': 'https://staging.example.com',
    'DJANGO_SECURE_SSL_REDIRECT': 'true',
}
POSTGRES_DATABASE = {
    'alias': 'default', 'engine': 'django.db.backends.postgresql',
    'name': 'grocerypilot_staging', 'connected': True, 'error': None,
}
CURRENT_MIGRATIONS = {
    'pending': [], 'applied_count': 24, 'has_0007': True, 'error': None,
}
CLEAN_INTEGRITY = {
    'ok': True,
    'blocking_errors': [],
    'default_locations': [{'id': 1, 'code': 'MAIN', 'name': 'Main Store'}],
    'missing_balances': [],
    'mismatches': [],
    'duplicate_balances': [],
    'negative_values': [],
}
BLOCKED_INTEGRITY = {
    'ok': False,
    'blocking_errors': [
        'Multiple default locations are marked: MAIN, DEMO-MAIN.',
        '40 product/default-location balance(s) are missing.',
    ],
    'default_locations': [
        {'id': 1, 'code': 'MAIN', 'name': 'Main Store'},
        {'id': 2, 'code': 'DEMO-MAIN', 'name': 'Demo Main Store'},
    ],
    'missing_balances': [{}] * 40,
    'mismatches': [],
    'duplicate_balances': [],
    'negative_values': [],
}


class ReadinessAssessmentTests(SimpleTestCase):
    def test_clean_production_state_is_ready(self):
        report = assess_readiness(
            PRODUCTION_ENV, POSTGRES_DATABASE, CURRENT_MIGRATIONS, CLEAN_INTEGRITY, [], True,
        )
        self.assertEqual(report['status'], 'pass')
        self.assertEqual(report['blockers'], [])
        codes = {item['code'] for item in report['verified']}
        self.assertTrue({'config', 'database.connection', 'migrations.state', 'integrity'}.issubset(codes))
        action_codes = {item['code'] for item in report['operator_actions']}
        self.assertIn('staging.rehearsal', action_codes)

    def test_integrity_blockers_prevent_cutover_and_block_migration(self):
        report = assess_readiness(
            PRODUCTION_ENV, POSTGRES_DATABASE, CURRENT_MIGRATIONS, BLOCKED_INTEGRITY, [], True,
        )
        self.assertEqual(report['status'], 'blocked')
        messages = ' '.join(item['message'] for item in report['blockers'])
        self.assertIn('Multiple default locations', messages)
        action_codes = {item['code'] for item in report['operator_actions']}
        self.assertIn('integrity.repair', action_codes)
        self.assertIn('migrations.order', action_codes)
        self.assertNotIn('staging.rehearsal', action_codes)

    def test_pending_0007_is_a_blocker_and_requires_integrity_signoff(self):
        migrations = {'pending': ['core.0007_location_one_default'], 'applied_count': 23,
                      'has_0007': False, 'error': None}
        report = assess_readiness(
            PRODUCTION_ENV, POSTGRES_DATABASE, migrations, CLEAN_INTEGRITY, [], True,
        )
        self.assertEqual(report['status'], 'blocked')
        self.assertIn('migrations.pending', {item['code'] for item in report['blockers']})
        action_codes = {item['code'] for item in report['operator_actions']}
        self.assertIn('migrations.apply', action_codes)
        self.assertNotIn('migrations.order', action_codes)

    def test_missing_production_configuration_is_a_blocker(self):
        report = assess_readiness(
            {'DJANGO_DEBUG': 'true', 'DATABASE_ENGINE': 'sqlite'},
            {'alias': 'default', 'engine': 'django.db.backends.sqlite3', 'name': 'db.sqlite3',
             'connected': True, 'error': None},
            CURRENT_MIGRATIONS, CLEAN_INTEGRITY, [], True,
        )
        self.assertEqual(report['status'], 'blocked')
        codes = {item['code'] for item in report['blockers']}
        self.assertIn('config', codes)
        self.assertIn('database.engine', codes)

    def test_runtime_setting_blockers_are_included(self):
        report = assess_readiness(
            PRODUCTION_ENV, POSTGRES_DATABASE, CURRENT_MIGRATIONS, CLEAN_INTEGRITY, [], True,
            runtime_blockers=[('settings.debug', 'Django settings have DEBUG=True.')],
        )
        self.assertEqual(report['status'], 'blocked')
        self.assertIn('settings.debug', {item['code'] for item in report['blockers']})

    @override_settings(
        DEBUG=True,
        SECRET_KEY='dev-only-change-this-secret-key-32chars',
        ALLOWED_HOSTS=[],
        CSRF_TRUSTED_ORIGINS=[],
        SECURE_SSL_REDIRECT=False,
    )
    def test_runtime_config_findings_detect_effective_django_settings(self):
        blockers, warnings = runtime_config_findings()
        codes = {code for code, _ in blockers}
        self.assertTrue({'settings.debug', 'settings.secret', 'settings.hosts'}.issubset(codes))
        self.assertEqual(warnings, [])


class ReadinessCommandTests(TestCase):
    def setUp(self):
        runtime = patch('apps.core.cutover_readiness.runtime_config_findings', return_value=([], []))
        runtime.start()
        self.addCleanup(runtime.stop)

    def run_ready_command(self):
        stdout = StringIO()
        with patch.dict(os.environ, PRODUCTION_ENV, clear=False), \
                patch('apps.core.cutover_readiness.database_details', return_value=POSTGRES_DATABASE), \
                patch('apps.core.cutover_readiness.migration_details', return_value=CURRENT_MIGRATIONS), \
                patch('apps.core.cutover_readiness.integrity_details', return_value=CLEAN_INTEGRITY), \
                patch('apps.core.cutover_readiness.system_check_issues', return_value=[]), \
                patch('apps.core.cutover_readiness.static_root_present', return_value=True):
            call_command('verify_cutover_readiness', stdout=stdout)
        return stdout.getvalue()

    def test_text_output_reports_ready_and_sections(self):
        output = self.run_ready_command()
        self.assertIn('Cutover readiness: READY', output)
        self.assertIn('BLOCKERS', output)
        self.assertIn('OPERATOR ACTIONS', output)

    def test_json_output_is_machine_readable(self):
        with patch.dict(os.environ, PRODUCTION_ENV, clear=False), \
                patch('apps.core.cutover_readiness.database_details', return_value=POSTGRES_DATABASE), \
                patch('apps.core.cutover_readiness.migration_details', return_value=CURRENT_MIGRATIONS), \
                patch('apps.core.cutover_readiness.integrity_details', return_value=CLEAN_INTEGRITY), \
                patch('apps.core.cutover_readiness.system_check_issues', return_value=[]), \
                patch('apps.core.cutover_readiness.static_root_present', return_value=True):
            stdout = StringIO()
            call_command('verify_cutover_readiness', as_json=True, stdout=stdout)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report['status'], 'pass')
        self.assertIn('operator_actions', report)

    def test_blockers_exit_non_zero_and_still_emit_json(self):
        with patch.dict(os.environ, PRODUCTION_ENV, clear=False), \
                patch('apps.core.cutover_readiness.database_details', return_value=POSTGRES_DATABASE), \
                patch('apps.core.cutover_readiness.migration_details', return_value=CURRENT_MIGRATIONS), \
                patch('apps.core.cutover_readiness.integrity_details', return_value=BLOCKED_INTEGRITY), \
                patch('apps.core.cutover_readiness.system_check_issues', return_value=[]), \
                patch('apps.core.cutover_readiness.static_root_present', return_value=True):
            stdout = StringIO()
            with self.assertRaises(CommandError):
                call_command('verify_cutover_readiness', as_json=True, stdout=stdout)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report['status'], 'blocked')
        self.assertTrue(report['blockers'])

    def test_read_only_command_does_not_create_static_root_or_change_records(self):
        before = Product.objects.count()
        with TemporaryDirectory() as directory:
            static_root = Path(directory) / 'staticfiles'
            stdout = StringIO()
            with override_settings(STATIC_ROOT=static_root), \
                    patch.dict(os.environ, PRODUCTION_ENV, clear=False), \
                    patch('apps.core.cutover_readiness.database_details', return_value=POSTGRES_DATABASE):
                call_command('verify_cutover_readiness', stdout=stdout)
            output = stdout.getvalue()
            self.assertFalse(static_root.exists())
        self.assertIn('Cutover readiness: READY', output)
        self.assertEqual(Product.objects.count(), before)


@unittest.skipUnless(
    settings.DATABASES['default']['ENGINE'].endswith('sqlite3'),
    'QA cleanup is intentionally restricted to SQLite.',
)
class QaCleanupSafetyTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(name='QA Shopper', mobile='9876501234')
        self.order = Order.objects.create(
            customer=self.customer,
            order_number='WEB-QA-1',
            subtotal=Decimal('100.00'),
            tax=Decimal('5.00'),
            total=Decimal('105.00'),
            idempotency_key='qa-cleanup-1',
        )
        self.backup_patch = patch(
            'apps.core.management.commands.cleanup_qa_records.backup_sqlite',
            return_value=(Path('/tmp/qa-backup.sqlite3'), Path('/tmp/qa-backup.sqlite3.sha256'), 'test-digest'),
        )

    def call_cleanup(self, directory, **options):
        values = {
            'customer_mobile': self.customer.mobile,
            'order_numbers': [self.order.order_number],
            'backup_dir': directory,
        }
        values.update(options)
        return call_command('cleanup_qa_records', **values)

    def test_default_is_dry_run_and_preserves_records(self):
        with TemporaryDirectory() as directory, self.backup_patch:
            self.call_cleanup(directory)
            self.assertTrue(Customer.objects.filter(pk=self.customer.pk).exists())
            self.assertTrue(Order.objects.filter(pk=self.order.pk).exists())
            self.assertTrue(list(Path(directory).glob('qa-cleanup-*.json')))

    def test_write_without_confirmation_is_refused_before_backup(self):
        with TemporaryDirectory() as directory, \
                patch('apps.core.management.commands.cleanup_qa_records.backup_sqlite') as backup:
            with self.assertRaises(CommandError):
                self.call_cleanup(directory, write=True)
        backup.assert_not_called()
        self.assertTrue(Customer.objects.filter(pk=self.customer.pk).exists())

    def test_ambiguous_customer_order_set_is_refused_before_backup(self):
        Order.objects.create(
            customer=self.customer,
            order_number='WEB-QA-2',
            subtotal=Decimal('50.00'),
            tax=Decimal('2.50'),
            total=Decimal('52.50'),
            idempotency_key='qa-cleanup-2',
        )
        with TemporaryDirectory() as directory, \
                patch('apps.core.management.commands.cleanup_qa_records.backup_sqlite') as backup:
            with self.assertRaises(CommandError):
                self.call_cleanup(directory, write=True, confirm_cleanup=True)
        backup.assert_not_called()
        self.assertEqual(Order.objects.filter(customer=self.customer).count(), 2)

    def test_order_belonging_to_another_customer_is_refused(self):
        other = Customer.objects.create(name='Other QA', mobile='9876509999')
        other_order = Order.objects.create(
            customer=other,
            order_number='WEB-QA-OTHER',
            subtotal=Decimal('10.00'),
            tax=Decimal('0.50'),
            total=Decimal('10.50'),
            idempotency_key='qa-cleanup-other',
        )
        with TemporaryDirectory() as directory, \
                patch('apps.core.management.commands.cleanup_qa_records.backup_sqlite') as backup:
            with self.assertRaises(CommandError):
                self.call_cleanup(directory, order_numbers=[other_order.order_number], write=True, confirm_cleanup=True)
        backup.assert_not_called()
        self.assertTrue(Order.objects.filter(pk=other_order.pk).exists())

    def test_confirmed_write_deletes_only_the_targeted_records_and_writes_audit(self):
        with TemporaryDirectory() as directory, self.backup_patch:
            self.call_cleanup(directory, write=True, confirm_cleanup=True)
            self.assertFalse(Customer.objects.filter(pk=self.customer.pk).exists())
            self.assertFalse(Order.objects.filter(pk=self.order.pk).exists())
            audit_files = list(Path(directory).glob('qa-cleanup-*.json'))
            self.assertEqual(len(audit_files), 1)
            audit = json.loads(audit_files[0].read_text(encoding='utf-8'))
            self.assertEqual(audit['action'], 'cleanup_qa_records')
            self.assertEqual(audit['criteria']['customer_mobile'], self.customer.mobile)
            self.assertIn('result', audit)


class ReadinessWithRealIntegrityTests(TestCase):
    def setUp(self):
        runtime = patch('apps.core.cutover_readiness.runtime_config_findings', return_value=([], []))
        runtime.start()
        self.addCleanup(runtime.stop)
        category = Category.objects.create(name='Readiness')
        self.product = Product.objects.create(
            name='Readiness Rice', sku='READINESS-1', barcode='READINESS-1', category=category,
            selling_price=Decimal('10'), cost_price=Decimal('5'), stock=Decimal('2'),
        )
        from .models import InventoryBalance, Location
        InventoryBalance.objects.create(
            product=self.product, location=Location.objects.get(code='MAIN'), quantity=Decimal('2'),
        )

    def test_real_clean_integrity_and_migrations_pass(self):
        stdout = StringIO()
        with override_settings(STATIC_ROOT=Path('/tmp/opencode/readiness-static-root')), \
                patch.dict(os.environ, PRODUCTION_ENV, clear=False), \
                patch('apps.core.cutover_readiness.database_details', return_value=POSTGRES_DATABASE):
            call_command('verify_cutover_readiness', stdout=stdout)
        self.assertIn('Cutover readiness: READY', stdout.getvalue())
