import json
import secrets
import shutil
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.models import Count
from django.test import TestCase
from rest_framework.test import APIClient

from .location_integrity import diagnostic_report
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
    Purchase,
    PurchaseItem,
    Sale,
    SaleItem,
    StockMovement,
    StockTransfer,
    StoreSettings,
    Supplier,
)

ROLE_CREDENTIALS = {
    'DEMO_ADMIN_USERNAME': 'demo_admin',
    'DEMO_ADMIN_PASSWORD': secrets.token_urlsafe(18),
    'DEMO_CASHIER_USERNAME': 'demo_cashier',
    'DEMO_CASHIER_PASSWORD': secrets.token_urlsafe(18),
    'DEMO_CUSTOMER_USERNAME': 'demo_customer',
    'DEMO_CUSTOMER_PASSWORD': secrets.token_urlsafe(18),
}
SEEDED_MODELS = [
    User, StoreSettings, Location, Category, Product, Supplier, Customer,
    Purchase, PurchaseItem, Sale, SaleItem, Payment, HeldSale, StockTransfer,
    StockMovement, AuditLog, Order, OrderItem, InventoryBalance,
]


class SeedCommandTests(TestCase):
    def setUp(self):
        self.seed_directory = tempfile.mkdtemp()
        self.seed_env_file = Path(self.seed_directory) / '.demo-seed.env'

    def tearDown(self):
        shutil.rmtree(self.seed_directory)

    def run_seed(self, name='seed_demo_data'):
        output = StringIO()
        with patch.dict(
            'os.environ',
            {**ROLE_CREDENTIALS, 'DEMO_SEED_ENV_FILE': str(self.seed_env_file)},
        ):
            call_command(name, stdout=output)
        return output.getvalue()

    def seed_counts(self):
        return {model.__name__: model.objects.count() for model in SEEDED_MODELS}

    def test_missing_demo_password_generates_ignored_file_and_seeds(self):
        output = StringIO()
        missing = {key: '' for key in ROLE_CREDENTIALS}
        with patch.dict(
            'os.environ', {**missing, 'DEMO_SEED_ENV_FILE': str(self.seed_env_file)},
        ):
            call_command('seed_demo_data', stdout=output)
        values = dict(
            line.split('=', 1)
            for line in self.seed_env_file.read_text(encoding='utf-8').splitlines()
            if '=' in line
        )
        for key in ('DEMO_ADMIN_PASSWORD', 'DEMO_CASHIER_PASSWORD', 'DEMO_CUSTOMER_PASSWORD'):
            self.assertGreaterEqual(len(values[key]), 6)
            self.assertNotIn(values[key], output.getvalue())
        self.assertTrue(User.objects.filter(username='demo_admin').exists())

    def test_five_character_demo_password_fails_before_seeding(self):
        credentials = {**ROLE_CREDENTIALS, 'DEMO_ADMIN_PASSWORD': 'x' * 5}
        with patch.dict(
            'os.environ', {**credentials, 'DEMO_SEED_ENV_FILE': str(self.seed_env_file)}, clear=True,
        ):
            with self.assertRaisesMessage(
                CommandError,
                'DEMO_ADMIN_PASSWORD must be a 6+ character development-only password.',
            ):
                call_command('seed_demo_data')
        self.assertFalse(User.objects.filter(username='demo_admin').exists())

    def test_six_character_demo_password_allows_seeding(self):
        credentials = {
            **ROLE_CREDENTIALS,
            'DEMO_ADMIN_PASSWORD': 'x' * 6,
            'DEMO_CASHIER_PASSWORD': 'y' * 6,
            'DEMO_CUSTOMER_PASSWORD': 'z' * 6,
        }
        with patch.dict(
            'os.environ', {**credentials, 'DEMO_SEED_ENV_FILE': str(self.seed_env_file)}, clear=True,
        ):
            call_command('seed_demo_data')
        self.assertEqual(Product.objects.filter(sku__startswith='DEMO-SKU-').count(), 40)

    def test_test_database_is_isolated(self):
        name = str(connection.settings_dict['NAME'])
        self.assertNotIn('backend/db.sqlite3', name)

    def test_first_seed_creates_expected_rows_and_relationships(self):
        self.run_seed()

        self.assertEqual(Product.objects.filter(sku__startswith='DEMO-SKU-').count(), 40)
        self.assertFalse(Product.objects.filter(sku__startswith='SKU').exists())
        self.assertEqual(Category.objects.count(), 6)
        self.assertEqual(Location.objects.filter(code='DEMO-MAIN').count(), 1)
        self.assertEqual(Location.objects.filter(code='DEMO-PICKUP').count(), 1)

        product = Product.objects.get(sku='DEMO-SKU-001')
        self.assertEqual(product.name, 'Basmati Rice 5kg')
        self.assertEqual(product.category.name, 'Staples')
        self.assertEqual(product.stock, Decimal('20'))
        self.assertEqual(
            InventoryBalance.objects.get(product=product, location__code='MAIN').quantity,
            Decimal('20'),
        )
        self.assertEqual(
            InventoryBalance.objects.get(product=product, location__code='DEMO-MAIN').quantity,
            Decimal('15'),
        )
        self.assertEqual(
            InventoryBalance.objects.get(product=product, location__code='DEMO-PICKUP').quantity,
            Decimal('5'),
        )
        self.assertEqual(InventoryBalance.objects.count(), 120)

        purchase = Purchase.objects.get(invoice_reference='DEMO-PUR-001')
        self.assertEqual(purchase.items.get().product, product)
        self.assertEqual(purchase.supplier, Supplier.objects.get(mobile='7000000000'))

        sale = Sale.objects.get(invoice_number='DEMO-SALE-001')
        self.assertEqual(sale.items.get().product, product)
        self.assertEqual(sale.customer, Customer.objects.get(mobile='7100000000'))
        self.assertTrue(sale.payments.filter(mode='cash').exists())

        order = Order.objects.get(order_number='DEMO-ORDER-001')
        self.assertEqual(order.items.get().product, product)
        self.assertEqual(order.customer, Customer.objects.get(mobile='7100000000'))

        transfer = StockTransfer.objects.get(reference='DEMO-TRANSFER-001')
        self.assertEqual(transfer.product, product)
        self.assertEqual(transfer.source_location.code, 'DEMO-MAIN')
        self.assertEqual(transfer.destination_location.code, 'DEMO-PICKUP')
        self.assertTrue(diagnostic_report()['ok'])

    def test_second_seed_creates_no_duplicates_and_preserves_edits(self):
        self.run_seed()
        before = self.seed_counts()

        product = Product.objects.get(sku='DEMO-SKU-001')
        product.name = 'User-edited Basmati Rice'
        product.selling_price = Decimal('99.99')
        product.save()
        customer = Customer.objects.get(mobile='7100000000')
        customer.name = 'User-edited Customer'
        customer.save()
        supplier = Supplier.objects.get(mobile='7000000000')
        supplier.name = 'User-edited Supplier'
        supplier.save()
        category = Category.objects.get(name='Staples')
        category.active = False
        category.save()
        admin = User.objects.get(username='demo_admin')
        preserved_password = secrets.token_urlsafe(18)
        admin.set_password(preserved_password)
        admin.save()

        self.run_seed()

        self.assertEqual(self.seed_counts(), before)
        product.refresh_from_db()
        customer.refresh_from_db()
        supplier.refresh_from_db()
        category.refresh_from_db()
        self.assertEqual(product.name, 'User-edited Basmati Rice')
        self.assertEqual(product.selling_price, Decimal('99.99'))
        self.assertEqual(customer.name, 'User-edited Customer')
        self.assertEqual(supplier.name, 'User-edited Supplier')
        self.assertFalse(category.active)
        self.assertTrue(User.objects.get(username='demo_admin').check_password(preserved_password))
        self.assertFalse(
            Product.objects.values('name').annotate(total=Count('id')).filter(total__gt=1).exists()
        )

    def test_missing_seed_rows_are_recreated_with_intended_links(self):
        self.run_seed()

        InventoryBalance.objects.get(
            product__sku='DEMO-SKU-002', location__code='DEMO-MAIN'
        ).delete()
        InventoryBalance.objects.get(
            product__sku='DEMO-SKU-003', location__code='MAIN'
        ).delete()
        HeldSale.objects.filter(label='Demo held basket').delete()
        OrderItem.objects.filter(order__order_number='DEMO-ORDER-001').delete()

        self.run_seed()

        balance = InventoryBalance.objects.get(
            product__sku='DEMO-SKU-002', location__code='DEMO-MAIN'
        )
        self.assertEqual(balance.quantity, Decimal('20'))
        self.assertEqual(balance.location.code, 'DEMO-MAIN')
        main_balance = InventoryBalance.objects.get(
            product__sku='DEMO-SKU-003', location__code='MAIN'
        )
        self.assertEqual(main_balance.quantity, Decimal('20'))
        self.assertEqual(main_balance.location.code, 'MAIN')
        self.assertEqual(HeldSale.objects.filter(label='Demo held basket').count(), 1)
        recreated_item = OrderItem.objects.get(order__order_number='DEMO-ORDER-001')
        self.assertEqual(recreated_item.product.sku, 'DEMO-SKU-001')
        self.assertEqual(recreated_item.order.items.count(), 1)

    def test_seeded_demo_users_can_log_in_with_demo_password(self):
        self.run_seed()

        for username_key, password_key in (
            ('DEMO_ADMIN_USERNAME', 'DEMO_ADMIN_PASSWORD'),
            ('DEMO_CASHIER_USERNAME', 'DEMO_CASHIER_PASSWORD'),
            ('DEMO_CUSTOMER_USERNAME', 'DEMO_CUSTOMER_PASSWORD'),
        ):
            username = ROLE_CREDENTIALS[username_key]
            password = ROLE_CREDENTIALS[password_key]
            user = User.objects.get(username=username)
            self.assertTrue(user.password)
            self.assertTrue(user.check_password(password))
            response = self.client.post(
                '/api/auth/token/',
                {'username': username, 'password': password},
                content_type='application/json',
            )
            self.assertEqual(response.status_code, 200, response.content)
            self.assertIn('access', response.json())

    def test_each_demo_role_has_only_its_intended_permissions(self):
        self.run_seed()

        def authenticated_client(username_key, password_key):
            client = APIClient()
            response = client.post(
                '/api/auth/token/',
                {
                    'username': ROLE_CREDENTIALS[username_key],
                    'password': ROLE_CREDENTIALS[password_key],
                },
                format='json',
            )
            self.assertEqual(response.status_code, 200, response.content)
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}")
            return client

        admin = authenticated_client('DEMO_ADMIN_USERNAME', 'DEMO_ADMIN_PASSWORD')
        cashier = authenticated_client('DEMO_CASHIER_USERNAME', 'DEMO_CASHIER_PASSWORD')
        customer = authenticated_client('DEMO_CUSTOMER_USERNAME', 'DEMO_CUSTOMER_PASSWORD')

        self.assertEqual(admin.get('/api/users/').status_code, 200)
        self.assertEqual(cashier.get('/api/users/').status_code, 403)
        self.assertEqual(customer.get('/api/users/').status_code, 403)

        self.assertEqual(cashier.get('/api/sales/').status_code, 200)
        self.assertEqual(customer.get('/api/sales/').status_code, 403)
        self.assertEqual(customer.get('/api/shop/profile/').status_code, 200)
        self.assertEqual(admin.get('/api/shop/profile/').status_code, 403)

        demo_customer = Customer.objects.get(user__username=ROLE_CREDENTIALS['DEMO_CUSTOMER_USERNAME'])
        self.assertEqual(demo_customer.user.is_staff, False)
        self.assertEqual(demo_customer.user.is_superuser, False)

    def test_legacy_command_is_an_additive_alias_and_cannot_duplicate_products(self):
        self.run_seed('seed_demo')
        self.assertEqual(Product.objects.filter(sku__startswith='DEMO-SKU-').count(), 40)
        self.assertFalse(Product.objects.filter(sku__startswith='SKU').exists())

        self.run_seed('seed_demo_data')

        self.assertEqual(Product.objects.count(), 40)
        self.assertFalse(
            Product.objects.values('name').annotate(total=Count('id')).filter(total__gt=1).exists()
        )

        response = self.client.get('/api/products/', {'active': 'true', 'search': 'Basmati Rice 5kg'})
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        rows = payload.get('results', payload) if isinstance(payload, dict) else payload
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['name'], 'Basmati Rice 5kg')

    def test_legacy_product_name_conflict_is_reported_before_writing(self):
        category = Category.objects.create(name='Staples')
        Product.objects.create(
            name='Basmati Rice 5kg',
            sku='SKU001',
            barcode='LEGACY-BAR-001',
            category=category,
            selling_price=Decimal('40'),
            cost_price=Decimal('30'),
            stock=Decimal('2'),
        )

        with self.assertRaises(CommandError) as context:
            self.run_seed()

        self.assertIn('Refusing to create a duplicate product name', str(context.exception))
        self.assertFalse(Product.objects.filter(sku='DEMO-SKU-001').exists())
        self.assertFalse(User.objects.filter(username='demo_admin').exists())

    def test_ambiguous_supplier_key_is_reported_and_rolled_back(self):
        Supplier.objects.create(name='First', mobile='7000000000')
        Supplier.objects.create(name='Second', mobile='7000000000')

        with self.assertRaises(CommandError) as context:
            self.run_seed()

        self.assertIn('matched 2 rows', str(context.exception))
        self.assertFalse(User.objects.filter(username='demo_admin').exists())

    def test_destructive_reset_entry_points_are_disabled(self):
        with patch.dict('os.environ', {'ALLOW_LEGACY_DEMO_RESET': 'true'}):
            with self.assertRaises(CommandError):
                call_command('seed_demo', reset=True)

        with self.assertRaises(CommandError):
            call_command('reset_demo')

        self.assertFalse(Product.objects.exists())
        self.assertFalse(Customer.objects.exists())
