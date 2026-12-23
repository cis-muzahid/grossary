from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from .models import (
    Category,
    Customer,
    InventoryBalance,
    Location,
    Payment,
    Product,
    Purchase,
    PurchaseItem,
    Sale,
    SaleItem,
    StockMovement,
    StoreSettings,
    Supplier,
)


class PosInventoryAndPermissionTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user('pos_admin', password='Admin123!', is_staff=True)
        self.cashier = User.objects.create_user('pos_cashier', password='Cashier123!')
        self.category = Category.objects.create(name='POS Test')
        self.product = Product.objects.create(
            name='Rice', sku='POS-RICE', barcode='POS-RICE', category=self.category,
            selling_price=Decimal('100.00'), cost_price=Decimal('70.00'),
            stock=Decimal('5'), reorder_level=Decimal('2'), tax_rate=Decimal('5.00'),
        )
        self.main = Location.objects.get(code='MAIN')
        InventoryBalance.objects.create(
            product=self.product, location=self.main, quantity=Decimal('5'), reorder_level=Decimal('2'),
        )
        self.supplier = Supplier.objects.create(name='POS Supplier', mobile='7000000099')
        StoreSettings.objects.create(name='POS Test Store', allow_negative_stock=False)

    def auth(self, user):
        self.client.force_authenticate(user=user)

    def sale_payload(self, items=None, **overrides):
        payload = {
            'items': items or [{'product': self.product.id, 'quantity': '1'}],
            'payments': [{'mode': 'cash', 'amount': '105.00'}],
        }
        payload.update(overrides)
        return payload

    def purchase_payload(self, items=None, **overrides):
        payload = {
            'supplier': self.supplier.id,
            'invoice_reference': 'POS-PUR-1',
            'purchase_date': str(date.today()),
            'idempotency_key': 'pos-purchase-1',
            'items': items or [{'product': self.product.id, 'quantity': '2', 'cost_price': '60.00'}],
        }
        payload.update(overrides)
        return payload

    def test_purchase_confirm_at_selected_location_updates_once_with_movement_and_record(self):
        branch = Location.objects.create(name='Branch Store', code='POS-BRANCH', active=True)
        InventoryBalance.objects.create(
            product=self.product, location=branch, quantity=Decimal('2'), reorder_level=Decimal('2'),
        )
        self.auth(self.admin)
        created = self.client.post(
            '/api/purchases/',
            self.purchase_payload(location=branch.id),
            format='json',
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['location'], branch.id)
        self.assertEqual(created.data['location_name'], branch.name)
        purchase = Purchase.objects.get(pk=created.data['id'])
        self.assertEqual(purchase.location, branch)
        self.assertEqual(purchase.status, 'draft')
        self.assertEqual(purchase.total, Decimal('120.00'))
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=branch).quantity, Decimal('2'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 0)

        confirmed = self.client.post(f'/api/purchases/{purchase.id}/confirm/')
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        purchase.refresh_from_db()
        self.assertEqual(purchase.status, 'confirmed')
        balance = InventoryBalance.objects.get(product=self.product, location=branch)
        self.assertEqual(balance.quantity, Decimal('4'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))
        movements = StockMovement.objects.filter(product=self.product)
        self.assertEqual(movements.count(), 1)
        movement = movements.get()
        self.assertEqual(movement.location, branch)
        self.assertEqual(movement.movement_type, 'purchase')
        self.assertEqual(movement.quantity, Decimal('2'))
        self.assertEqual(movement.before_quantity, Decimal('2'))
        self.assertEqual(movement.after_quantity, Decimal('4'))
        self.assertEqual(movement.reason, 'Purchase POS-PUR-1')

        repeated = self.client.post(f'/api/purchases/{purchase.id}/confirm/')
        self.assertEqual(repeated.status_code, 400)
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=branch).quantity, Decimal('4'))
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)
        self.assertEqual(Purchase.objects.count(), 1)

        products = self.client.get('/api/products/', {'search': 'Rice', 'location': branch.id})
        self.assertEqual(products.status_code, 200)
        row = next(item for item in products.data['results'] if item['id'] == self.product.id)
        self.assertEqual(Decimal(str(row['location_stock'])), Decimal('4'))

    def test_purchase_creation_idempotency_replays_draft_and_conflicts_cross_user(self):
        self.auth(self.admin)
        payload = self.purchase_payload(idempotency_key='purchase-create-once')
        first = self.client.post('/api/purchases/', payload, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        purchase_id = first.data['id']
        self.assertEqual(first.data['idempotency_key'], 'purchase-create-once')
        self.assertEqual(PurchaseItem.objects.filter(purchase_id=purchase_id).count(), 1)

        # A retry after a client-side timeout returns the original draft and does not add lines.
        retry_payload = self.purchase_payload(
            idempotency_key='purchase-create-once',
            invoice_reference='A-different-retry-payload',
            items=[{'product': self.product.id, 'quantity': '9', 'cost_price': '1'}],
        )
        retry = self.client.post('/api/purchases/', retry_payload, format='json')
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data['id'], purchase_id)
        self.assertEqual(Purchase.objects.count(), 1)
        self.assertEqual(PurchaseItem.objects.filter(purchase_id=purchase_id).count(), 1)
        self.assertEqual(PurchaseItem.objects.get(purchase_id=purchase_id).quantity, Decimal('2'))
        self.assertEqual(StockMovement.objects.count(), 0)

        other_admin = User.objects.create_user('other_pos_admin', password='Admin123!', is_staff=True)
        self.auth(other_admin)
        conflict = self.client.post('/api/purchases/', payload, format='json')
        self.assertEqual(conflict.status_code, 409, conflict.data)
        self.assertEqual(conflict.data['detail'], 'Idempotency key is already in use.')
        self.assertNotIn('invoice_reference', conflict.data)
        self.assertEqual(Purchase.objects.count(), 1)
        self.assertEqual(PurchaseItem.objects.count(), 1)

    def test_purchase_creation_rejects_malformed_keys_and_payloads_without_records(self):
        self.auth(self.admin)
        malformed = [
            {'idempotency_key': ''},
            {'idempotency_key': '   '},
            {'idempotency_key': 'x' * 101},
            {'idempotency_key': 123},
            {'idempotency_key': ['not-a-string']},
        ]
        for extra in malformed:
            response = self.client.post('/api/purchases/', {**self.purchase_payload(), **extra}, format='json')
            self.assertEqual(response.status_code, 400, (extra, response.status_code, response.data))

        malformed_payload = self.client.post(
            '/api/purchases/',
            {'idempotency_key': 'valid-key-but-bad-body', 'items': 'not-a-list'},
            format='json',
        )
        self.assertEqual(malformed_payload.status_code, 400, malformed_payload.data)
        self.assertEqual(Purchase.objects.count(), 0)
        self.assertEqual(PurchaseItem.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_pos_sale_at_selected_location_is_server_priced_recorded_once_and_reported(self):
        branch = Location.objects.create(name='Sale Branch', code='POS-SALE-BRANCH', active=True)
        InventoryBalance.objects.create(
            product=self.product, location=branch, quantity=Decimal('5'), reorder_level=Decimal('2'),
        )
        self.auth(self.cashier)
        body = {
            'items': [{'product': self.product.id, 'quantity': '2', 'unit_price': '0.01'}],
            'payments': [{'mode': 'cash', 'amount': '200.00'}],
            'discount': '10',
            'location_id': branch.id,
            'idempotency_key': 'pos-sale-once',
            'subtotal': '0.01',
            'tax': '0.00',
            'total': '0.01',
        }
        first = self.client.post('/api/sales/', body, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        sale = Sale.objects.get()
        self.assertEqual(sale.location, branch)
        self.assertEqual(sale.cashier, self.cashier)
        self.assertEqual(sale.subtotal, Decimal('200.00'))
        self.assertEqual(sale.tax, Decimal('10.00'))
        self.assertEqual(sale.discount, Decimal('10.00'))
        self.assertEqual(sale.total, Decimal('200.00'))
        item = sale.items.get()
        self.assertEqual(item.product, self.product)
        self.assertEqual(item.quantity, Decimal('2'))
        self.assertEqual(item.unit_price, Decimal('100.00'))
        self.assertEqual(item.tax_rate, Decimal('5.00'))
        self.assertEqual(sale.payments.get().amount, Decimal('200.00'))
        balance = InventoryBalance.objects.get(product=self.product, location=branch)
        self.assertEqual(balance.quantity, Decimal('3'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))
        movement = StockMovement.objects.get(product=self.product)
        self.assertEqual(movement.location, branch)
        self.assertEqual(movement.movement_type, 'sale')
        self.assertEqual(movement.quantity, Decimal('-2'))
        self.assertEqual(movement.before_quantity, Decimal('5'))
        self.assertEqual(movement.after_quantity, Decimal('3'))
        self.assertEqual(movement.reason, sale.invoice_number)

        repeated = self.client.post('/api/sales/', body, format='json')
        self.assertEqual(repeated.status_code, 200, repeated.data)
        self.assertEqual(repeated.data['id'], first.data['id'])
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(SaleItem.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=branch).quantity, Decimal('3'))

        products = self.client.get('/api/products/', {'search': 'Rice', 'location': branch.id})
        row = next(item for item in products.data['results'] if item['id'] == self.product.id)
        self.assertEqual(Decimal(str(row['location_stock'])), Decimal('3'))
        inventory = self.client.get(f'/api/inventory/{branch.id}/')
        self.assertEqual(inventory.status_code, 200)
        inventory_row = next(item for item in inventory.data['results'] if item['product'] == self.product.id)
        self.assertEqual(Decimal(str(inventory_row['quantity'])), Decimal('3'))

        dashboard = self.client.get('/api/dashboard/')
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(Decimal(str(dashboard.data['today_sales'])), Decimal('200.00'))
        self.assertEqual(dashboard.data['sales_count'], 1)
        self.auth(self.admin)
        report = self.client.get('/api/reports/sales/')
        self.assertEqual(report.status_code, 200)
        report_row = next(row for row in report.data if row['invoice_number'] == sale.invoice_number)
        self.assertEqual(Decimal(str(report_row['total'])), Decimal('200.00'))
        self.assertEqual(report_row['status'], 'completed')

    def test_pos_sale_at_default_location_updates_legacy_product_stock(self):
        self.auth(self.cashier)
        response = self.client.post('/api/sales/', self.sale_payload(location_id=self.main.id), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('4'))
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('4'))
        products = self.client.get('/api/products/', {'search': 'Rice'})
        row = next(item for item in products.data['results'] if item['id'] == self.product.id)
        self.assertEqual(Decimal(str(row['stock'])), Decimal('4'))
        self.assertEqual(Decimal(str(row['location_stock'])), Decimal('4'))

    def test_pos_sale_duplicate_product_lines_cannot_oversell_and_are_aggregated(self):
        self.auth(self.cashier)
        bad = self.client.post(
            '/api/sales/',
            self.sale_payload(
                items=[
                    {'product': self.product.id, 'quantity': '3'},
                    {'product': self.product.id, 'quantity': '3'},
                ],
                payments=[{'mode': 'cash', 'amount': '630.00'}],
                idempotency_key='duplicate-lines-oversell',
            ),
            format='json',
        )
        self.assertEqual(bad.status_code, 400, bad.data)
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(SaleItem.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('5'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))

        good = self.client.post(
            '/api/sales/',
            self.sale_payload(
                items=[
                    {'product': self.product.id, 'quantity': '2'},
                    {'product': self.product.id, 'quantity': '1'},
                ],
                payments=[{'mode': 'cash', 'amount': '315.00'}],
                idempotency_key='duplicate-lines-ok',
            ),
            format='json',
        )
        self.assertEqual(good.status_code, 201, good.data)
        sale = Sale.objects.get()
        self.assertEqual(sale.items.count(), 1)
        self.assertEqual(sale.items.get().quantity, Decimal('3'))
        self.assertEqual(sale.subtotal, Decimal('300.00'))
        self.assertEqual(sale.total, Decimal('315.00'))
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('2'))
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)

    def test_pos_sale_invalid_inactive_malformed_payloads_do_not_alter_records_or_stock(self):
        self.auth(self.cashier)
        self.product.active = False
        self.product.save(update_fields=['active'])
        inactive = self.client.post('/api/sales/', self.sale_payload(), format='json')
        self.assertEqual(inactive.status_code, 400, inactive.data)
        self.product.active = True
        self.product.save(update_fields=['active'])

        invalid_payloads = [
            ['not-an-object'],
            {'items': 'not-a-list', 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': {'product': self.product.id, 'quantity': '1'}, 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': self.product.id, 'quantity': '1'}, 'bad-row'], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': self.product.id}], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': self.product.id, 'quantity': '0'}], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': self.product.id, 'quantity': '-1'}], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': self.product.id, 'quantity': 'abc'}], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': self.product.id, 'quantity': 'NaN'}], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': self.product.id, 'quantity': 'Infinity'}], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': 999999, 'quantity': '1'}], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'quantity': '1'}], 'payments': [{'mode': 'cash', 'amount': '105'}]},
            {'items': [{'product': self.product.id, 'quantity': '1'}], 'payments': 'cash'},
            {'items': [{'product': self.product.id, 'quantity': '1'}], 'payments': {'mode': 'cash', 'amount': '105'}},
            {'items': [{'product': self.product.id, 'quantity': '1'}], 'payments': ['bad']},
            {'items': [{'product': self.product.id, 'quantity': '1'}], 'payments': [{'mode': 'cash', 'amount': 'abc'}]},
            {'items': [{'product': self.product.id, 'quantity': '1'}], 'payments': [{'mode': 'cash', 'amount': 'NaN'}]},
            {'items': [{'product': self.product.id, 'quantity': '1'}], 'payments': [{'mode': 'cash', 'amount': 'Infinity'}]},
            {'items': [{'product': self.product.id, 'quantity': '1'}], 'payments': [{'mode': 'cash', 'amount': '105'}], 'discount': 'NaN'},
            {'items': [{'product': self.product.id, 'quantity': '1'}], 'payments': [{'mode': 'cash', 'amount': '105'}], 'customer': 999999},
        ]
        for index, payload in enumerate(invalid_payloads):
            response = self.client.post('/api/sales/', payload, format='json')
            self.assertEqual(response.status_code, 400, (index, response.status_code, response.data))
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(SaleItem.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('5'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))

    def test_pos_multi_item_failure_rolls_back_entire_sale(self):
        second = Product.objects.create(
            name='Bread', sku='POS-BREAD', barcode='POS-BREAD', category=self.category,
            selling_price=Decimal('20.00'), cost_price=Decimal('10.00'), stock=Decimal('1'), tax_rate=Decimal('5.00'),
        )
        InventoryBalance.objects.create(
            product=second, location=self.main, quantity=Decimal('1'), reorder_level=Decimal('1'),
        )
        self.auth(self.cashier)
        response = self.client.post(
            '/api/sales/',
            self.sale_payload(
                items=[
                    {'product': self.product.id, 'quantity': '2'},
                    {'product': second.id, 'quantity': '2'},
                ],
                payments=[{'mode': 'cash', 'amount': '315.00'}],
                idempotency_key='multi-item-rollback',
            ),
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(SaleItem.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('5'))
        self.assertEqual(InventoryBalance.objects.get(product=second, location=self.main).quantity, Decimal('1'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))
        self.assertEqual(Product.objects.get(pk=second.pk).stock, Decimal('1'))

    def test_purchase_create_validation_leaves_no_partial_purchase_or_stock(self):
        self.auth(self.admin)
        self.product.active = False
        self.product.save(update_fields=['active'])
        inactive = self.client.post('/api/purchases/', self.purchase_payload(), format='json')
        self.assertEqual(inactive.status_code, 400, inactive.data)
        self.product.active = True
        self.product.save(update_fields=['active'])

        invalid_payloads = [
            ['not-an-object'],
            self.purchase_payload(items='not-a-list'),
            self.purchase_payload(items={'product': self.product.id, 'quantity': '2', 'cost_price': '60'}),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': '2', 'cost_price': '60'}, 'bad-row']),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': '2', 'cost_price': '60'}, {'product': 999999, 'quantity': '1', 'cost_price': '10'}]),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': '0', 'cost_price': '60'}]),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': '-1', 'cost_price': '60'}]),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': 'abc', 'cost_price': '60'}]),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': 'NaN', 'cost_price': '60'}]),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': 'Infinity', 'cost_price': '60'}]),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': '2', 'cost_price': '-1'}]),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': '2', 'cost_price': 'abc'}]),
            self.purchase_payload(items=[{'product': self.product.id, 'quantity': '2', 'cost_price': 'NaN'}]),
            self.purchase_payload(items=[
                {'product': self.product.id, 'quantity': '1', 'cost_price': '60'},
                {'product': self.product.id, 'quantity': '1', 'cost_price': '60'},
            ]),
            self.purchase_payload(supplier=999999),
            self.purchase_payload(purchase_date='not-a-date'),
            self.purchase_payload(invoice_reference=''),
        ]
        for index, payload in enumerate(invalid_payloads):
            response = self.client.post('/api/purchases/', payload, format='json')
            self.assertEqual(response.status_code, 400, (index, response.status_code, response.data))
        self.assertEqual(Purchase.objects.count(), 0)
        self.assertEqual(PurchaseItem.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('5'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))

    def test_purchase_confirm_multi_item_inactive_product_is_atomic(self):
        second = Product.objects.create(
            name='Bread', sku='POS-BREAD-2', barcode='POS-BREAD-2', category=self.category,
            selling_price=Decimal('20.00'), cost_price=Decimal('10.00'), stock=Decimal('1'), tax_rate=Decimal('5.00'),
        )
        InventoryBalance.objects.create(
            product=second, location=self.main, quantity=Decimal('1'), reorder_level=Decimal('1'),
        )
        self.auth(self.admin)
        created = self.client.post(
            '/api/purchases/',
            self.purchase_payload(items=[
                {'product': self.product.id, 'quantity': '2', 'cost_price': '60'},
                {'product': second.id, 'quantity': '3', 'cost_price': '10'},
            ]),
            format='json',
        )
        self.assertEqual(created.status_code, 201, created.data)
        purchase = Purchase.objects.get(pk=created.data['id'])
        second.active = False
        second.save(update_fields=['active'])
        failed = self.client.post(f'/api/purchases/{purchase.id}/confirm/')
        self.assertEqual(failed.status_code, 400, failed.data)
        purchase.refresh_from_db()
        self.assertEqual(purchase.status, 'draft')
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('5'))
        self.assertEqual(InventoryBalance.objects.get(product=second, location=self.main).quantity, Decimal('1'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))
        self.assertEqual(Product.objects.get(pk=second.pk).stock, Decimal('1'))
        self.assertEqual(StockMovement.objects.count(), 0)

        second.active = True
        second.save(update_fields=['active'])
        confirmed = self.client.post(f'/api/purchases/{purchase.id}/confirm/')
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        purchase.refresh_from_db()
        self.assertEqual(purchase.status, 'confirmed')
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('7'))
        self.assertEqual(InventoryBalance.objects.get(product=second, location=self.main).quantity, Decimal('4'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('7'))
        self.assertEqual(Product.objects.get(pk=second.pk).stock, Decimal('4'))
        self.assertEqual(StockMovement.objects.filter(movement_type='purchase').count(), 2)
        repeated = self.client.post(f'/api/purchases/{purchase.id}/confirm/')
        self.assertEqual(repeated.status_code, 400)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('7'))
        self.assertEqual(Product.objects.get(pk=second.pk).stock, Decimal('4'))
        self.assertEqual(StockMovement.objects.filter(movement_type='purchase').count(), 2)

    def test_new_location_without_balance_does_not_inherit_default_product_stock(self):
        branch = Location.objects.create(name='Empty Branch', code='POS-EMPTY', active=True)
        self.auth(self.cashier)
        sale = self.client.post(
            '/api/sales/',
            self.sale_payload(location_id=branch.id),
            format='json',
        )
        self.assertEqual(sale.status_code, 400, sale.data)
        self.assertEqual(Sale.objects.count(), 0)
        balance = InventoryBalance.objects.filter(product=self.product, location=branch).first()
        self.assertTrue(balance is None or balance.quantity == Decimal('0'))
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('5'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))

        self.auth(self.admin)
        created = self.client.post(
            '/api/purchases/',
            self.purchase_payload(location=branch.id, items=[{'product': self.product.id, 'quantity': '2', 'cost_price': '60'}]),
            format='json',
        )
        self.assertEqual(created.status_code, 201, created.data)
        confirmed = self.client.post(f"/api/purchases/{created.data['id']}/confirm/")
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=branch).quantity, Decimal('2'))
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('5'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))
        movement = StockMovement.objects.get(product=self.product, location=branch)
        self.assertEqual(movement.before_quantity, Decimal('0'))
        self.assertEqual(movement.after_quantity, Decimal('2'))

    def test_stock_adjustment_rejects_malformed_or_invalid_payloads_without_changes(self):
        self.auth(self.admin)
        invalid_payloads = [
            ['not-an-object'],
            {'product': self.product.id, 'quantity': 'abc', 'reason': 'bad'},
            {'product': self.product.id, 'quantity': 'NaN', 'reason': 'bad'},
            {'product': 999999, 'quantity': '1', 'reason': 'bad'},
            {'product': self.product.id, 'location': 999999, 'quantity': '-1', 'reason': 'bad'},
            {'product': self.product.id, 'quantity': '1'},
        ]
        for index, payload in enumerate(invalid_payloads):
            response = self.client.post('/api/inventory/adjust/', payload, format='json')
            self.assertEqual(response.status_code, 400, (index, response.status_code, response.data))
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('5'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_permission_matrix_cashier_admin_and_storefront_customer(self):
        self.auth(self.cashier)
        allowed_gets = [
            '/api/auth/me/',
            '/api/products/',
            '/api/categories/',
            '/api/locations/',
            '/api/dashboard/',
            '/api/sales/',
            '/api/sales/hold/',
            '/api/returns/',
            '/api/customers/',
            f'/api/inventory/{self.main.id}/',
            '/api/settings/',
        ]
        for url in allowed_gets:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        for method, url, payload in [
            ('patch', '/api/settings/', {'name': 'Nope'}),
            ('get', '/api/users/', None),
            ('post', '/api/users/', {'username': 'nope'}),
            ('patch', f'/api/users/{self.admin.id}/', {'is_staff': True}),
            ('post', '/api/categories/', {'name': 'Nope'}),
            ('post', '/api/products/', {'name': 'Nope'}),
            ('patch', f'/api/products/{self.product.id}/', {'selling_price': '1.00'}),
            ('delete', f'/api/products/{self.product.id}/', None),
            ('get', '/api/suppliers/', None),
            ('post', '/api/suppliers/', {'name': 'Nope'}),
            ('get', '/api/purchases/', None),
            ('post', '/api/purchases/', self.purchase_payload()),
            ('post', '/api/purchases/999999/confirm/', None),
            ('post', '/api/inventory/adjust/', {'product': self.product.id, 'quantity': '1', 'reason': 'Nope'}),
            ('get', '/api/transfers/', None),
            ('post', '/api/transfers/', {}),
            ('post', '/api/transfers/999999/complete/', None),
            ('get', '/api/reports/sales/', None),
            ('get', '/api/reports/sales/export/', None),
            ('post', '/api/demo/reset/', None),
        ]:
            call = getattr(self.client, method)
            response = call(url, payload, format='json') if payload is not None else call(url)
            self.assertEqual(response.status_code, 403, (method, url, response.status_code))
        self.assertEqual(StoreSettings.objects.get().name, 'POS Test Store')

        customer_user = User.objects.create_user('storefront_customer', password='Customer123!')
        Customer.objects.create(user=customer_user, name='Storefront Customer', mobile='9000000099')
        self.auth(customer_user)
        me = self.client.get('/api/auth/me/')
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.data['role'], 'customer')
        for method, url, payload in [
            ('post', '/api/sales/', self.sale_payload()),
            ('get', '/api/sales/', None),
            ('get', '/api/dashboard/', None),
            ('get', f'/api/inventory/{self.main.id}/', None),
            ('get', '/api/customers/', None),
            ('get', '/api/returns/', None),
            ('get', '/api/sales/hold/', None),
            ('get', '/api/sales/999999/receipt/', None),
            ('patch', '/api/settings/', {'name': 'Nope'}),
            ('post', '/api/products/', {'name': 'Nope'}),
            ('get', '/api/purchases/', None),
            ('get', '/api/reports/sales/', None),
        ]:
            call = getattr(self.client, method)
            response = call(url, payload, format='json') if payload is not None else call(url)
            self.assertEqual(response.status_code, 403, (method, url, response.status_code))
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('5'))

        self.auth(self.admin)
        self.assertEqual(self.client.get('/api/users/').status_code, 200)
        self.assertEqual(self.client.get('/api/purchases/').status_code, 200)
        self.assertEqual(self.client.get('/api/transfers/').status_code, 200)
        self.assertEqual(self.client.get('/api/reports/sales/').status_code, 200)
        before_users = User.objects.count()
        missing_password = self.client.post('/api/users/', {'username': 'missing-password'}, format='json')
        self.assertEqual(missing_password.status_code, 400)
        self.assertIn('password', missing_password.data)
        self.assertEqual(User.objects.count(), before_users)
        created = self.client.post('/api/users/', {'username': 'explicit-password', 'password': 'Explicit123!'}, format='json')
        self.assertEqual(created.status_code, 201)
        self.assertTrue(User.objects.get(username='explicit-password').check_password('Explicit123!'))
        self.assertEqual(self.client.patch('/api/settings/', {'name': 'Admin Store'}, format='json').status_code, 200)
        self.assertEqual(StoreSettings.objects.get().name, 'Admin Store')
