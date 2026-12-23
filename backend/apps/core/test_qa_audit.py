import json
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .models import (
    AuditLog,
    Category,
    Customer,
    HeldSale,
    InventoryBalance,
    Location,
    Order,
    OrderItem,
    Payment,
    Product,
    Return,
    ReturnItem,
    Sale,
    SaleItem,
    StockMovement,
)


class QaAuditTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='qa_shopper', password='Password123!')
        self.customer = Customer.objects.create(user=self.user, name='QA Shopper', mobile='9876501234')
        self.category = Category.objects.create(name='QA Audit')
        self.product = Product.objects.create(
            name='Audit Bananas', sku='AUDIT-BANANA', barcode='AUDIT-BANANA',
            category=self.category, selling_price=Decimal('100'), cost_price=Decimal('50'),
            stock=Decimal('10'), tax_rate=Decimal('5'),
        )
        self.main = Location.objects.get(code='MAIN')
        self.balance = InventoryBalance.objects.create(
            product=self.product, location=self.main, quantity=Decimal('10'),
        )

    def create_order(self, number='WEB-AUDIT-1', key='qa-audit-key-1', quantity=Decimal('2'),
                     customer=None, product=None, location=None):
        customer = customer or self.customer
        product = product or self.product
        location = location or self.main
        subtotal = quantity * product.selling_price
        tax = subtotal * product.tax_rate / Decimal('100')
        order = Order.objects.create(
            customer=customer, location=location, order_number=number, subtotal=subtotal,
            tax=tax, total=subtotal + tax, payment_method='demo_payment', idempotency_key=key,
        )
        OrderItem.objects.create(
            order=order, product=product, quantity=quantity, unit_price=product.selling_price,
            tax_rate=product.tax_rate,
        )
        balance = InventoryBalance.objects.select_for_update().get(product=product, location=location)
        before = balance.quantity
        after = before - quantity
        balance.quantity = after
        balance.save(update_fields=['quantity'])
        if location.is_default:
            product.stock = after
            product.save(update_fields=['stock'])
        StockMovement.objects.create(
            product=product, location=location, movement_type='storefront_order', quantity=-quantity,
            before_quantity=before, after_quantity=after, reason=order.order_number,
            created_by=customer.user,
        )
        return order

    def run_json(self, **options):
        stdout = StringIO()
        error = None
        try:
            call_command('audit_qa_records', as_json=True, stdout=stdout, **options)
        except CommandError as exc:
            error = str(exc)
        raw = stdout.getvalue()
        return (json.loads(raw) if raw.strip() else None), error

    def test_safe_audit_reports_restoration_plan_and_passes(self):
        order = self.create_order()
        report, error = self.run_json(customer_username='qa_shopper')
        self.assertIsNone(error)
        self.assertTrue(report['read_only'])
        self.assertTrue(report['cleanup']['safe_to_delete'])
        self.assertEqual(report['cleanup']['blocking_risks'], [])
        plan = report['cleanup']['plan']['inventory_restoration']
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]['quantity_to_restore'], '2.000')
        self.assertEqual(plan[0]['balance_current'], '8.000')
        self.assertEqual(plan[0]['balance_expected_after'], '10.000')
        self.assertEqual(plan[0]['product_stock_expected_after'], '10.000')
        self.assertEqual(report['cleanup']['plan']['order_ids'], [order.pk])
        self.assertFalse(report['cleanup']['safe_to_run_cleanup_command_alone'])
        warning_codes = {item['code'] for item in report['cleanup']['warnings']}
        self.assertIn('cleanup.tooling_gap', warning_codes)
        self.assertIn('user.orphaned_by_cleanup', warning_codes)
        self.assertIn('idempotency.released', warning_codes)

    def test_order_id_criterion_is_exact_and_sufficient(self):
        order = self.create_order()
        report, error = self.run_json(order_ids=[order.pk])
        self.assertIsNone(error)
        self.assertTrue(report['cleanup']['safe_to_delete'])
        self.assertEqual(report['criteria']['order_ids'], [order.pk])

    def test_human_output_shows_read_only_plan_and_sections(self):
        self.create_order()
        stdout = StringIO()
        call_command('audit_qa_records', customer_username='qa_shopper', stdout=stdout)
        output = stdout.getvalue()
        self.assertIn('QA audit: SAFE TO APPROVE WITH PLAN', output)
        self.assertIn('Read-only: True', output)
        self.assertIn('ORDERS AND ITEMS', output)
        self.assertIn('STOCK RESTORATION PLAN (NOT EXECUTED)', output)
        self.assertIn('PROPOSED CLEANUP PLAN (NOT EXECUTED)', output)

    def test_missing_criteria_is_refused(self):
        report, error = self.run_json()
        self.assertIsNone(report)
        self.assertIn('broad matching is refused', error)

    def test_broad_username_is_refused(self):
        self.create_order()
        report, error = self.run_json(customer_username='qa')
        self.assertIsNone(report)
        self.assertIn('No unique Django user', error)

    def test_order_from_another_customer_is_refused(self):
        other_user = User.objects.create_user(username='other_qa', password='Password123!')
        other_customer = Customer.objects.create(user=other_user, name='Other QA', mobile='9876509999')
        other_order = self.create_order(number='WEB-OTHER-1', key='qa-other-key', customer=other_customer)
        report, error = self.run_json(customer_username='qa_shopper', order_ids=[other_order.pk])
        self.assertIsNone(report)
        self.assertIn('do not belong to customer', error)

    def test_partial_order_set_is_blocked(self):
        first = self.create_order(number='WEB-PART-1', key='qa-part-1')
        self.create_order(number='WEB-PART-2', key='qa-part-2')
        report, error = self.run_json(order_ids=[first.pk])
        self.assertIsNotNone(error)
        self.assertFalse(report['cleanup']['safe_to_delete'])
        self.assertIn('orders.incomplete_selection', {item['code'] for item in report['cleanup']['blocking_risks']})

    def test_missing_stock_movement_blocks(self):
        order = self.create_order()
        StockMovement.objects.filter(reason=order.order_number).delete()
        report, error = self.run_json(customer_username='qa_shopper')
        self.assertIsNotNone(error)
        self.assertFalse(report['cleanup']['safe_to_delete'])
        codes = {item['code'] for item in report['cleanup']['blocking_risks']}
        self.assertIn('movement.count_mismatch', codes)

    def test_default_stock_mismatch_blocks(self):
        self.create_order()
        Product.objects.filter(pk=self.product.pk).update(stock=Decimal('7'))
        report, error = self.run_json(customer_username='qa_shopper')
        self.assertIsNotNone(error)
        self.assertIn('stock.default_mismatch', {item['code'] for item in report['cleanup']['blocking_risks']})

    def test_sales_payments_and_returns_block_and_are_reported(self):
        order = self.create_order()
        sale = Sale.objects.create(
            invoice_number='GP-QA-SALE-1', idempotency_key='qa-sale-key', customer=self.customer,
            location=self.main, cashier=self.user, subtotal=Decimal('100'), discount=Decimal('0'),
            tax=Decimal('5'), total=Decimal('105'),
        )
        sale_item = SaleItem.objects.create(
            sale=sale, product=self.product, quantity=Decimal('1'), unit_price=Decimal('100'),
            tax_rate=Decimal('5'),
        )
        Payment.objects.create(sale=sale, mode='cash', amount=Decimal('105'))
        return_record = Return.objects.create(
            sale=sale, refund_mode='cash', total=Decimal('105'), created_by=self.user,
        )
        ReturnItem.objects.create(
            return_record=return_record, sale_item=sale_item, quantity=Decimal('1'), amount=Decimal('105'),
        )
        report, error = self.run_json(customer_username='qa_shopper')
        self.assertIsNotNone(error)
        self.assertFalse(report['cleanup']['safe_to_delete'])
        codes = {item['code'] for item in report['cleanup']['blocking_risks']}
        self.assertTrue({'sales.present', 'payments.present', 'returns.present'}.issubset(codes))
        self.assertEqual(len(report['sales']), 1)
        self.assertEqual(len(report['payments']), 1)
        self.assertEqual(len(report['returns']), 1)
        self.assertEqual(report['sales'][0]['items'][0]['product_id'], self.product.pk)
        self.assertEqual(order.pk, report['cleanup']['plan']['order_ids'][0])

    def test_held_sale_blocks(self):
        self.create_order()
        HeldSale.objects.create(cashier=self.user, customer=self.customer, payload={'items': []}, label='QA')
        report, error = self.run_json(customer_username='qa_shopper')
        self.assertIsNotNone(error)
        self.assertIn('held_sales.present', {item['code'] for item in report['cleanup']['blocking_risks']})

    def test_audit_log_reference_blocks(self):
        order = self.create_order()
        AuditLog.objects.create(
            user=self.user, action='qa_audit', entity='Order', entity_id=str(order.pk),
            detail={'order_number': order.order_number},
        )
        report, error = self.run_json(customer_username='qa_shopper')
        self.assertIsNotNone(error)
        self.assertIn('audit_logs.references', {item['code'] for item in report['cleanup']['blocking_risks']})
        self.assertEqual(len(report['audit_logs']), 1)

    def test_sale_idempotency_collision_blocks(self):
        order = self.create_order()
        Sale.objects.create(
            invoice_number='GP-QA-COLLISION', idempotency_key=order.idempotency_key,
            customer=None, location=self.main, cashier=self.user, subtotal=Decimal('0'),
            discount=Decimal('0'), tax=Decimal('0'), total=Decimal('0'),
        )
        report, error = self.run_json(customer_username='qa_shopper')
        self.assertIsNotNone(error)
        self.assertIn('idempotency.sale_collision', {item['code'] for item in report['cleanup']['blocking_risks']})

    def test_audit_is_read_only(self):
        order = self.create_order()
        before = {
            'orders': Order.objects.count(),
            'items': OrderItem.objects.count(),
            'movements': StockMovement.objects.count(),
            'balances': list(InventoryBalance.objects.order_by('pk').values_list('pk', 'quantity')),
            'stock': Product.objects.get(pk=self.product.pk).stock,
            'customers': Customer.objects.count(),
            'audit_logs': AuditLog.objects.count(),
        }
        self.run_json(customer_username='qa_shopper')
        stdout = StringIO()
        call_command('audit_qa_records', order_ids=[order.pk], stdout=stdout)
        after = {
            'orders': Order.objects.count(),
            'items': OrderItem.objects.count(),
            'movements': StockMovement.objects.count(),
            'balances': list(InventoryBalance.objects.order_by('pk').values_list('pk', 'quantity')),
            'stock': Product.objects.get(pk=self.product.pk).stock,
            'customers': Customer.objects.count(),
            'audit_logs': AuditLog.objects.count(),
        }
        self.assertEqual(before, after)
