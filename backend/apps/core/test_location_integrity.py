from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.exceptions import ValidationError
from django.test import TestCase

from .models import Category, InventoryBalance, Location, Product


class LocationIntegrityWorkflowTests(TestCase):
    def setUp(self):
        category = Category.objects.create(name='Integrity')
        self.product = Product.objects.create(name='Integrity Rice', sku='INTEGRITY-1', barcode='INTEGRITY-1', category=category, selling_price=Decimal('10'), cost_price=Decimal('5'), stock=Decimal('2'))
        self.main = Location.objects.get(code='MAIN')
        self.other = Location.objects.create(name='Other', code='INTEGRITY-OTHER')
        InventoryBalance.objects.create(product=self.product, location=self.main, quantity=Decimal('2'))
        InventoryBalance.objects.create(product=self.product, location=self.other, quantity=Decimal('9'))

    def backup_patch(self, directory):
        backup = Path(directory) / 'source.sqlite3'
        checksum = Path(directory) / 'source.sqlite3.sha256'
        backup.write_bytes(b'test backup')
        checksum.write_text('test checksum')
        return patch('apps.core.management.commands.repair_location_integrity.backup_sqlite', return_value=(backup, checksum, 'test-digest'))

    def test_model_rejects_a_second_default(self):
        duplicate = Location(name='Duplicate', code='INTEGRITY-DUP', is_default=True)
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

    def test_repair_dry_run_and_confirmation_do_not_write(self):
        with TemporaryDirectory() as directory:
            with self.backup_patch(directory):
                call_command('repair_location_integrity', location_id=self.other.id, backup_dir=directory, dry_run=True)
            self.assertTrue(Location.objects.get(pk=self.main.pk).is_default)
            self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('2'))
            with self.assertRaises(CommandError):
                with self.backup_patch(directory):
                    call_command('repair_location_integrity', location_id=self.other.id, backup_dir=directory, write=True)

    def test_repair_selects_location_and_rebuilds_product_stock(self):
        with TemporaryDirectory() as directory:
            with self.backup_patch(directory):
                call_command('repair_location_integrity', location_id=self.other.id, backup_dir=directory, write=True, confirm_repair=True)
        self.assertFalse(Location.objects.get(pk=self.main.pk).is_default)
        self.assertTrue(Location.objects.get(pk=self.other.pk).is_default)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('9'))
        self.assertEqual(InventoryBalance.objects.get(product=self.product, location=self.main).quantity, Decimal('2'))

    def test_repair_rolls_back_when_selected_balance_is_negative(self):
        InventoryBalance.objects.filter(product=self.product, location=self.other).update(quantity=Decimal('-1'))
        with TemporaryDirectory() as directory:
            with self.assertRaises(CommandError):
                with self.backup_patch(directory):
                    call_command('repair_location_integrity', location_id=self.other.id, backup_dir=directory, write=True, confirm_repair=True)
        self.assertTrue(Location.objects.get(pk=self.main.pk).is_default)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock, Decimal('2'))
