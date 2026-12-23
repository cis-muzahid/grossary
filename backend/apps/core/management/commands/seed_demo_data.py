import os
import secrets
import string
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from dotenv import dotenv_values

from apps.core.models import (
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
from apps.core.stock import adjust_balance

PRODUCT_NAMES = [
    'Basmati Rice 5kg', 'Wheat Flour 5kg', 'Toor Dal 1kg', 'Sugar 1kg', 'Salt 1kg',
    'Poha 1kg', 'Chana Dal 1kg', 'Rava 1kg', 'Milk 1L', 'Curd 500g', 'Butter 100g',
    'Paneer 200g', 'Cheese Slices', 'Tea 250g', 'Coffee 100g', 'Cola 750ml',
    'Orange Juice 1L', 'Mineral Water 1L', 'Lemon Soda', 'Energy Drink', 'Potato Chips',
    'Biscuits', 'Chocolate Bar', 'Namkeen Mix', 'Popcorn', 'Apples 1kg', 'Bananas 1kg',
    'Tomatoes 1kg', 'Onions 1kg', 'Mangoes 1kg', 'Dishwash Liquid', 'Laundry Powder',
    'Floor Cleaner', 'Toilet Cleaner', 'Hand Wash', 'Aluminium Foil', 'Tissue Box',
    'Garbage Bags', 'Scrub Pad', 'Mosquito Repellent',
]
CATEGORIES = ['Staples', 'Dairy', 'Beverages', 'Snacks', 'Fruits', 'Household']


class SeedConflict(CommandError):
    """Existing rows make a seed identity ambiguous or would create a duplicate."""


class Command(BaseCommand):
    help = 'Create missing synthetic GroceryPilot demo records without overwriting existing data.'

    def _ensure_migrations(self):
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes('core')
        if executor.migration_plan(leaves):
            raise CommandError('Database migrations are incomplete. Run: python backend/manage.py migrate')

    def _rows(self, model, **lookup):
        return list(model.objects.filter(**lookup).order_by('pk'))

    def _get_one(self, model, group, lookup, defaults=None):
        """Return exactly one matching row, or create it.

        Repeated seed runs must not pick an arbitrary row when a non-unique seed
        key matches more than one record. Report the ambiguity and roll back.
        """
        rows = self._rows(model, **lookup)
        if len(rows) > 1:
            ids = ', '.join(str(row.pk) for row in rows)
            raise SeedConflict(
                f'{model.__name__} lookup {lookup!r} matched {len(rows)} rows (ids {ids}). '
                'Refusing to choose one; reconcile these rows and run the seed again.'
            )
        if rows:
            self.counts[group][1] += 1
            return rows[0], False
        obj = model.objects.create(**lookup, **(defaults or {}))
        self.counts[group][0] += 1
        return obj, True

    def _preflight(self):
        """Detect duplicate display names before writing anything.

        Product identity is the SKU and supplier identity is the seeded mobile.
        If only a same-name row with a different key exists, creating the seed
        row would duplicate customer-facing data, so stop and report instead.
        """
        conflicts, warnings = [], []
        for index, name in enumerate(PRODUCT_NAMES):
            sku = f'DEMO-SKU-{index + 1:03}'
            seeded = self._rows(Product, sku=sku)
            same_name = self._rows(Product, name=name)
            if seeded:
                extras = [row for row in same_name if row.pk != seeded[0].pk]
                if extras:
                    warnings.append(
                        f'Product name {name!r} already has non-seed row(s): '
                        + ', '.join(f'id={row.pk} sku={row.sku!r}' for row in extras)
                        + '. Existing duplicates are not deleted automatically.'
                    )
                continue
            if same_name:
                conflicts.append(
                    f'Product {name!r} already exists with SKU(s) '
                    + ', '.join(repr(row.sku) for row in same_name)
                    + f', but seed SKU {sku!r} is missing. Refusing to create a duplicate product name.'
                )
            barcode = f'DEMO-BAR-{index + 1:03}'
            barcode_rows = self._rows(Product, barcode=barcode)
            if barcode_rows and not seeded:
                conflicts.append(
                    f'Product barcode {barcode!r} already belongs to '
                    + ', '.join(f'id={row.pk} sku={row.sku!r}' for row in barcode_rows)
                    + f', but seed SKU {sku!r} is missing. Refusing to reuse a customer barcode.'
                )
        for index in range(5):
            name = f'Demo Supplier {index + 1}'
            mobile = f'70000000{index:02}'
            if self._rows(Supplier, mobile=mobile):
                continue
            same_name = self._rows(Supplier, name=name)
            if same_name:
                conflicts.append(
                    f'Supplier {name!r} already exists with mobile(s) '
                    + ', '.join(repr(row.mobile) for row in same_name)
                    + f', but seed mobile {mobile!r} is missing. Refusing to create a duplicate supplier name.'
                )
        transfer_key = self._rows(StockTransfer, idempotency_key='demo-transfer-key-001')
        for row in transfer_key:
            if row.reference != 'DEMO-TRANSFER-001':
                conflicts.append(
                    f'StockTransfer idempotency_key {row.idempotency_key!r} already belongs to '
                    f'reference {row.reference!r}; seed reference is {"DEMO-TRANSFER-001"!r}.'
                )
        for index in range(3):
            order_number = f'DEMO-ORDER-{index + 1:03}'
            key = f'demo-order-key-{index + 1}'
            for row in self._rows(Order, idempotency_key=key):
                if row.order_number != order_number:
                    conflicts.append(
                        f'Order idempotency_key {key!r} already belongs to order '
                        f'{row.order_number!r}; seed order is {order_number!r}.'
                    )
        if conflicts:
            raise SeedConflict('Seed conflicts detected; no data was written.\n - ' + '\n - '.join(conflicts))
        for warning in warnings:
            self.stderr.write(self.style.WARNING('Warning: ' + warning))

    @staticmethod
    def _balance_quantities(product, transfer, transfer_created):
        """Initial balances for a new row, including an already-seeded transfer."""
        main_quantity, pickup_quantity = product.stock, Decimal('0')
        if not transfer_created and transfer.product_id == product.id:
            main_quantity -= transfer.quantity
            pickup_quantity += transfer.quantity
        return main_quantity, pickup_quantity

    @staticmethod
    def _demo_password():
        env_file = Path(os.getenv(
            'DEMO_SEED_ENV_FILE',
            Path(settings.BASE_DIR).parent / '.demo-seed.env',
        ))
        existing = env_file.read_text(encoding='utf-8') if env_file.exists() else ''
        file_values = {
            key: value for key, value in dotenv_values(env_file).items()
            if value is not None
        }
        alphabet = string.ascii_letters + string.digits
        keys = {
            'DEMO_ADMIN_USERNAME': 'demo_admin',
            'DEMO_ADMIN_PASSWORD': None,
            'DEMO_CASHIER_USERNAME': 'demo_cashier',
            'DEMO_CASHIER_PASSWORD': None,
            'DEMO_CUSTOMER_USERNAME': 'demo_customer',
            'DEMO_CUSTOMER_PASSWORD': None,
        }
        additions = []
        values = {}
        new_keys = set()
        generated_passwords = set()
        for key, default in keys.items():
            # The local credential file is authoritative; never replace a value
            # already stored there with a process environment value.
            value = file_values.get(key) or os.getenv(key)
            if not value:
                if default:
                    value = default
                else:
                    value = ''.join(secrets.choice(alphabet) for _ in range(24))
                    while value in generated_passwords:
                        value = ''.join(secrets.choice(alphabet) for _ in range(24))
                    generated_passwords.add(value)
            values[key] = value
            os.environ[key] = value
            if key not in file_values:
                additions.append(f'{key}={value}\n')
                new_keys.add(key)
        if additions:
            env_file.parent.mkdir(parents=True, exist_ok=True)
            with env_file.open('a', encoding='utf-8') as handle:
                if existing and not existing.endswith('\n'):
                    handle.write('\n')
                handle.writelines(additions)
        if env_file.exists():
            os.chmod(env_file, 0o600)
        return values, new_keys

    def _ensure_user(self, role, credentials, defaults, new_credential_keys=None):
        username_key = f'DEMO_{role.upper()}_USERNAME'
        password_key = f'DEMO_{role.upper()}_PASSWORD'
        user, created = self._get_one(
            User,
            'users',
            {'username': credentials[username_key]},
            defaults,
        )
        user.email = defaults['email']
        user.is_staff = role == 'admin'
        user.is_superuser = role == 'admin'
        update_fields = ['email', 'is_staff', 'is_superuser']
        if (
            created
            or not user.has_usable_password()
            or password_key in (new_credential_keys or set())
        ):
            user.set_password(credentials[password_key])
            update_fields.append('password')
        user.save(update_fields=update_fields)
        return user, created

    def handle(self, *args, **options):
        credentials, new_credential_keys = self._demo_password()
        for key in ('DEMO_ADMIN_PASSWORD', 'DEMO_CASHIER_PASSWORD', 'DEMO_CUSTOMER_PASSWORD'):
            if len(credentials[key]) < 6:
                raise CommandError(f'{key} must be a 6+ character development-only password.')

        self.counts = {
            key: [0, 0] for key in [
                'users', 'settings', 'locations', 'inventory_balances', 'categories',
                'products', 'suppliers', 'customers', 'sales', 'payments', 'purchases',
                'returns', 'held_sales', 'stock_movements', 'audit_logs', 'orders',
                'order_items', 'transfers',
            ]
        }
        self._ensure_migrations()
        self._preflight()

        with transaction.atomic():
            admin, admin_created = self._ensure_user(
                'admin', credentials, {'email': 'demo_admin@example.test'}, new_credential_keys,
            )
            cashier, cashier_created = self._ensure_user(
                'cashier', credentials, {'email': 'demo_cashier@example.test'}, new_credential_keys,
            )

            self._get_one(
                StoreSettings, 'settings', {'name': 'Demo Grocery Mart'},
                {'address': 'Demo address', 'receipt_footer': 'Demo data only'},
            )
            main_store = Location.objects.filter(code='MAIN').order_by('pk').first()
            if not main_store:
                raise CommandError(
                    'Location MAIN is missing. Apply migrations or restore the default location before seeding.'
                )
            demo_main = self._get_one(
                Location, 'locations', {'code': 'DEMO-MAIN'},
                {'name': 'Demo Main Store', 'active': True, 'is_default': False},
            )[0]
            demo_pickup = self._get_one(
                Location, 'locations', {'code': 'DEMO-PICKUP'},
                {'name': 'Demo Pickup Point', 'active': True, 'is_default': False},
            )[0]

            categories = {
                name: self._get_one(Category, 'categories', {'name': name}, {'active': True})[0]
                for name in CATEGORIES
            }
            products = []
            for index, name in enumerate(PRODUCT_NAMES):
                products.append(self._get_one(
                    Product, 'products', {'sku': f'DEMO-SKU-{index + 1:03}'},
                    {
                        'name': name,
                        'barcode': f'DEMO-BAR-{index + 1:03}',
                        'category': categories[CATEGORIES[index % len(CATEGORIES)]],
                        'selling_price': Decimal(40 + index * 3),
                        'cost_price': Decimal(30 + index * 2),
                        'stock': Decimal(20),
                        'reorder_level': Decimal(5),
                    },
                )[0])

            transfer, transfer_created = self._get_one(
                StockTransfer, 'transfers', {'reference': 'DEMO-TRANSFER-001'},
                {
                    'idempotency_key': 'demo-transfer-key-001',
                    'product': products[0],
                    'source_location': demo_main,
                    'destination_location': demo_pickup,
                    'quantity': Decimal(5),
                    'status': 'completed',
                    'reason': 'Synthetic demo replenishment',
                    'created_by': admin,
                    'completed_at': timezone.now(),
                },
            )

            for product in products:
                demo_main_quantity, demo_pickup_quantity = self._balance_quantities(
                    product, transfer, transfer_created
                )
                self._get_one(
                    InventoryBalance, 'inventory_balances',
                    {'product': product, 'location': main_store},
                    {'quantity': product.stock, 'reorder_level': product.reorder_level},
                )
                self._get_one(
                    InventoryBalance, 'inventory_balances',
                    {'product': product, 'location': demo_main},
                    {'quantity': demo_main_quantity, 'reorder_level': product.reorder_level},
                )
                self._get_one(
                    InventoryBalance, 'inventory_balances',
                    {'product': product, 'location': demo_pickup},
                    {'quantity': demo_pickup_quantity, 'reorder_level': product.reorder_level},
                )

            if transfer_created:
                already_moved = StockMovement.objects.filter(
                    product=transfer.product,
                    location=transfer.source_location,
                    reason=transfer.reference,
                    movement_type='transfer_out',
                ).exists()
                if not already_moved:
                    adjust_balance(
                        transfer.product, transfer.source_location, -transfer.quantity,
                        transfer.reference, admin, 'transfer_out',
                    )
                    adjust_balance(
                        transfer.product, transfer.destination_location, transfer.quantity,
                        transfer.reference, admin, 'transfer_in',
                    )

            suppliers = [
                self._get_one(
                    Supplier, 'suppliers', {'mobile': f'70000000{index:02}'},
                    {'name': f'Demo Supplier {index + 1}'},
                )[0]
                for index in range(5)
            ]
            customers = [
                self._get_one(
                    Customer, 'customers', {'mobile': f'71000000{index:02}'},
                    {'name': f'Demo Customer {index + 1}', 'email': f'customer{index + 1}@example.test'},
                )[0]
                for index in range(15)
            ]
            customer_user, customer_user_created = self._ensure_user(
                'customer', credentials, {'email': 'demo_customer@example.test'}, new_credential_keys,
            )
            demo_customer = customers[0]
            if demo_customer.user_id and demo_customer.user_id != customer_user.id:
                raise SeedConflict('The demo customer record is already linked to another user.')
            if demo_customer.user_id != customer_user.id:
                demo_customer.user = customer_user
                demo_customer.save(update_fields=['user'])

            for index in range(5):
                purchase = self._get_one(
                    Purchase, 'purchases', {'invoice_reference': f'DEMO-PUR-{index + 1:03}'},
                    {
                        'supplier': suppliers[index],
                        'purchase_date': date.today(),
                        'status': 'confirmed',
                        'total': products[index].cost_price * 10,
                        'created_by': admin,
                    },
                )[0]
                self._get_one(
                    PurchaseItem, 'purchases', {'purchase': purchase, 'product': products[index]},
                    {'quantity': Decimal(10), 'cost_price': products[index].cost_price},
                )
                self._get_one(
                    StockMovement, 'stock_movements',
                    {
                        'product': products[index],
                        'reason': purchase.invoice_reference,
                        'movement_type': 'purchase',
                    },
                    {
                        'location': demo_main,
                        'quantity': Decimal(10),
                        'before_quantity': products[index].stock - Decimal(10),
                        'after_quantity': products[index].stock,
                        'created_by': admin,
                    },
                )

            for index in range(5):
                sale = self._get_one(
                    Sale, 'sales', {'invoice_number': f'DEMO-SALE-{index + 1:03}'},
                    {
                        'customer': customers[index],
                        'location': demo_main,
                        'cashier': cashier,
                        'subtotal': products[index].selling_price,
                        'tax': products[index].selling_price * Decimal('.05'),
                        'total': products[index].selling_price * Decimal('1.05'),
                    },
                )[0]
                self._get_one(
                    SaleItem, 'sales', {'sale': sale, 'product': products[index]},
                    {
                        'quantity': Decimal(1),
                        'unit_price': products[index].selling_price,
                        'tax_rate': Decimal(5),
                    },
                )
                if not sale.payments.exists():
                    Payment.objects.create(sale=sale, mode='cash', amount=sale.total)
                    self.counts['payments'][0] += 1
                else:
                    self.counts['payments'][1] += 1

            self._get_one(
                HeldSale, 'held_sales', {'cashier': cashier, 'label': 'Demo held basket'},
                {'payload': {'items': [{'product': products[0].id, 'quantity': '1'}]}},
            )

            for index in range(3):
                order = self._get_one(
                    Order, 'orders', {'order_number': f'DEMO-ORDER-{index + 1:03}'},
                    {
                        'customer': customers[index],
                        'location': demo_main,
                        'subtotal': products[index].selling_price,
                        'tax': products[index].selling_price * Decimal('.05'),
                        'total': products[index].selling_price * Decimal('1.05'),
                        'payment_method': 'demo_payment',
                        'idempotency_key': f'demo-order-key-{index + 1}',
                    },
                )[0]
                self._get_one(
                    OrderItem, 'order_items', {'order': order, 'product': products[index]},
                    {
                        'quantity': Decimal(1),
                        'unit_price': products[index].selling_price,
                        'tax_rate': Decimal(5),
                    },
                )

            self._get_one(
                AuditLog, 'audit_logs',
                {'action': 'seed_demo_data', 'entity': 'Dataset', 'entity_id': 'demo'},
                {'user': admin, 'detail': {'synthetic': True}},
            )

        for name, (created, existing) in self.counts.items():
            self.stdout.write(f'{name}: created={created} already_existed={existing}')
        for role, username, access_level, created in (
            ('admin', credentials['DEMO_ADMIN_USERNAME'], 'staff and superuser', admin_created),
            ('cashier', credentials['DEMO_CASHIER_USERNAME'], 'operational non-customer', cashier_created),
            ('customer', credentials['DEMO_CUSTOMER_USERNAME'], 'linked storefront customer', customer_user_created),
        ):
            status = 'created' if created else 'reused/updated'
            self.stdout.write(
                f'role={role} username={username} access_level={access_level} status={status}'
            )
