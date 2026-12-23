import json
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .models import (
    Category,
    Customer,
    CustomerAddress,
    InventoryBalance,
    Location,
    Order,
    OrderItem,
    Product,
    StockMovement,
)
from .qa_reconcile import ReconcileError


class QaReconcileTests(TestCase):
    def setUp(self):
        self.temp_dir = Path(mkdtemp(prefix='qa-reconcile-test-'))
        self.backup_dir = self.temp_dir / 'backups'
        self.report_dir = self.temp_dir / 'reports'

        self.user = User.objects.create_user(username='qa_recon', password='Password123!')
        self.customer = Customer.objects.create(user=self.user, name='QA Recon', mobile='9876505555')
        self.address = CustomerAddress.objects.create(
            customer=self.customer, label='Home', line1='1 QA Street', city='QA City',
            postal_code='000001', is_default=True,
        )
        self.category = Category.objects.create(name='QA Reconciliation')
        self.product = Product.objects.create(
            name='Recon Bananas', sku='RECON-BANANA', barcode='RECON-BANANA',
            category=self.category, selling_price=Decimal('100'), cost_price=Decimal('50'),
            stock=Decimal('10'), tax_rate=Decimal('5'),
        )
        self.main = Location.objects.get(code='MAIN')
        self.balance = InventoryBalance.objects.create(
            product=self.product, location=self.main, quantity=Decimal('10'),
        )
        self.order_one, self.movement_one = self.create_order(
            'WEB-RECON-1', 'recon-key-1', Decimal('1'), Decimal('10'), Decimal('9'),
        )
        self.order_two, self.movement_two = self.create_order(
            'WEB-RECON-2', 'recon-key-2', Decimal('1'), Decimal('9'), Decimal('8'),
        )
        self.spec = (
            f'{self.product.pk},{self.main.pk},8,10,8,10,'
            f'{self.movement_one.pk}|{self.movement_two.pk}'
        )

    def create_order(self, number, key, quantity, before, after):
        subtotal = quantity * self.product.selling_price
        tax = subtotal * self.product.tax_rate / Decimal('100')
        order = Order.objects.create(
            customer=self.customer, location=self.main, address=self.address,
            order_number=number, subtotal=subtotal, tax=tax, total=subtotal + tax,
            payment_method='demo_payment', idempotency_key=key,
        )
        OrderItem.objects.create(
            order=order, product=self.product, quantity=quantity,
            unit_price=self.product.selling_price, tax_rate=self.product.tax_rate,
        )
        balance = InventoryBalance.objects.get(product=self.product, location=self.main)
        balance.quantity = after
        balance.save(update_fields=['quantity'])
        self.product.stock = after
        self.product.save(update_fields=['stock'])
        movement = StockMovement.objects.create(
            product=self.product, location=self.main, movement_type='storefront_order',
            quantity=-quantity, before_quantity=before, after_quantity=after,
            reason=order.order_number, created_by=self.user,
        )
        return order, movement

    def options(self, **overrides):
        values = {
            'customer_username': 'qa_recon',
            'order_ids': [self.order_one.pk, self.order_two.pk],
            'movement_ids': [self.movement_one.pk, self.movement_two.pk],
            'expectations': [self.spec],
            'backup_dir': str(self.backup_dir),
            'report_dir': str(self.report_dir),
            'as_json': True,
        }
        values.update(overrides)
        return values

    def run_json(self, **overrides):
        stdout = StringIO()
        call_command('cleanup_qa_reconcile', stdout=stdout, **self.options(**overrides))
        raw = stdout.getvalue()
        return json.loads(raw) if raw.strip() else None

    def run_write(self, **overrides):
        return self.run_json(
            write=True,
            confirm_reconciliation=True,
            approval_reference='CHG-QA-RECON-1',
            **overrides,
        )

    def test_dry_run_is_default_and_changes_nothing(self):
        report = self.run_json()
        self.assertEqual(report['status'], 'dry_run')
        self.assertTrue(report['read_only'])
        self.assertEqual(report['criteria']['order_ids'], [self.order_one.pk, self.order_two.pk])
        self.assertEqual(report['criteria']['movement_ids'], [self.movement_one.pk, self.movement_two.pk])
        self.assertEqual(report['expectations'][0]['balance_before'], '8')
        self.assertEqual(report['expectations'][0]['balance_after'], '10')
        self.assertTrue(Path(report['dry_run_report']['path']).is_file())
        self.assertEqual(Path(report['dry_run_report']['path']).stat().st_mode & 0o222, 0)
        self.assertFalse(self.backup_dir.exists())
        self.assertTrue(Order.objects.filter(pk=self.order_one.pk).exists())
        self.assertTrue(StockMovement.objects.filter(pk=self.movement_one.pk).exists())
        self.assertEqual(InventoryBalance.objects.get(pk=self.balance.pk).quantity, Decimal('8.000'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('8.000'))
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_write_restores_stock_and_deletes_only_approved_records(self):
        report = self.run_write()
        self.assertEqual(report['status'], 'applied')
        self.assertFalse(Order.objects.filter(pk__in=[self.order_one.pk, self.order_two.pk]).exists())
        self.assertFalse(
            OrderItem.objects.filter(order_id__in=[self.order_one.pk, self.order_two.pk]).exists()
        )
        self.assertFalse(
            StockMovement.objects.filter(
                pk__in=[self.movement_one.pk, self.movement_two.pk]
            ).exists()
        )
        self.assertFalse(Customer.objects.filter(pk=self.customer.pk).exists())
        self.assertFalse(CustomerAddress.objects.filter(pk=self.address.pk).exists())

        balance = InventoryBalance.objects.get(product=self.product, location=self.main)
        self.assertEqual(balance.quantity, Decimal('10.000'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('10.000'))

        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.assertEqual(report['user']['action'], 'retain')
        self.assertTrue(report['verification']['user_retained'])
        self.assertEqual(report['deleted']['orders']['count'], 2)
        self.assertEqual(report['deleted']['stock_movements']['count'], 2)
        self.assertEqual(report['deleted']['users']['count'], 0)
        self.assertEqual(report['expectations'][0]['movement_ids'],
                         [self.movement_one.pk, self.movement_two.pk])
        self.assertEqual(report['deletions']['stock_movement_ids'],
                         [self.movement_one.pk, self.movement_two.pk])
        self.assertTrue(any('delete stock movements' in action for action in report['planned_actions']))

        backup = Path(report['backup']['path'])
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.stat().st_mode & 0o222, 0)
        self.assertTrue(Path(report['backup']['checksum_path']).is_file())
        self.assertIn(report['backup']['sha256'], Path(report['backup']['checksum_path']).read_text())
        self.assertTrue(report['plan_report']['immutable_mode'].endswith('444'))
        self.assertTrue(Path(report['result_report']['path']).is_file())
        self.assertTrue(report['post_write']['counts']['ok'])

    def test_stale_stock_is_refused_before_any_change(self):
        InventoryBalance.objects.filter(pk=self.balance.pk).update(quantity=Decimal('7'))
        Product.objects.filter(pk=self.product.pk).update(stock=Decimal('7'))
        with self.assertRaises(CommandError) as caught:
            self.run_write()
        self.assertIn('Stale stock refusal', str(caught.exception))
        self.assertTrue(Order.objects.filter(pk=self.order_one.pk).exists())
        self.assertTrue(StockMovement.objects.filter(pk=self.movement_one.pk).exists())
        self.assertEqual(InventoryBalance.objects.get(pk=self.balance.pk).quantity, Decimal('7.000'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('7.000'))
        self.assertTrue(Customer.objects.filter(pk=self.customer.pk).exists())
        self.assertFalse(self.backup_dir.exists())

    def test_incomplete_order_selection_is_refused(self):
        options = self.options(
            order_ids=[self.order_one.pk],
            movement_ids=[self.movement_one.pk],
            expectations=[f'{self.product.pk},{self.main.pk},9,10,9,10,{self.movement_one.pk}'],
            write=True,
            confirm_reconciliation=True,
            approval_reference='CHG-QA-RECON-1',
        )
        with self.assertRaises(CommandError) as caught:
            call_command('cleanup_qa_reconcile', stdout=StringIO(), **options)
        self.assertIn('audit gate failed', str(caught.exception))
        self.assertIn('incomplete_selection', str(caught.exception))
        self.assertTrue(Order.objects.filter(pk=self.order_one.pk).exists())
        self.assertTrue(Order.objects.filter(pk=self.order_two.pk).exists())

    def test_rollback_leaves_every_record_unchanged(self):
        before = {
            'orders': list(Order.objects.order_by('pk').values_list('pk', flat=True)),
            'items': list(OrderItem.objects.order_by('pk').values_list('pk', flat=True)),
            'movements': list(StockMovement.objects.order_by('pk').values_list('pk', flat=True)),
            'customer': Customer.objects.filter(pk=self.customer.pk).exists(),
            'balance': InventoryBalance.objects.get(pk=self.balance.pk).quantity,
            'stock': Product.objects.get(pk=self.product.pk).stock,
            'user': User.objects.filter(pk=self.user.pk).exists(),
        }
        with patch(
            'apps.core.qa_reconcile._verify_applied_state',
            side_effect=ReconcileError('forced verification failure'),
        ):
            with self.assertRaises(CommandError) as caught:
                self.run_write()
        self.assertIn('forced verification failure', str(caught.exception))
        after = {
            'orders': list(Order.objects.order_by('pk').values_list('pk', flat=True)),
            'items': list(OrderItem.objects.order_by('pk').values_list('pk', flat=True)),
            'movements': list(StockMovement.objects.order_by('pk').values_list('pk', flat=True)),
            'customer': Customer.objects.filter(pk=self.customer.pk).exists(),
            'balance': InventoryBalance.objects.get(pk=self.balance.pk).quantity,
            'stock': Product.objects.get(pk=self.product.pk).stock,
            'user': User.objects.filter(pk=self.user.pk).exists(),
        }
        self.assertEqual(before, after)
        self.assertTrue((self.backup_dir).exists())

    def test_user_is_retained_by_default(self):
        report = self.run_write()
        self.assertEqual(report['user']['action'], 'retain')
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.assertTrue(report['verification']['login_user_preserved'])

    def test_user_deletion_requires_separate_confirmation(self):
        with self.assertRaises(CommandError) as caught:
            self.run_write(delete_user=True)
        self.assertIn('--confirm-delete-user', str(caught.exception))
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.assertTrue(Order.objects.filter(pk=self.order_one.pk).exists())

    def test_user_deletion_with_both_flags_is_reported(self):
        report = self.run_write(delete_user=True, confirm_delete_user=True)
        self.assertEqual(report['status'], 'applied')
        self.assertEqual(report['user']['action'], 'delete')
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertEqual(report['deleted']['users']['count'], 1)
