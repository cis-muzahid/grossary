import json
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction

from apps.core.location_integrity import diagnostic_report
from apps.core.migration_tools import backup_sqlite, timestamp
from apps.core.models import InventoryBalance, Location, Product


class Command(BaseCommand):
    help = 'Safely select one default location and rebuild Product.stock from its balances.'

    def add_arguments(self, parser):
        parser.add_argument('--location-id', type=int, required=True, help='Operator-selected location that should become the only default.')
        parser.add_argument('--backup-dir', default=str(settings.BASE_DIR / 'integrity_repairs'))
        parser.add_argument('--dry-run', action='store_true', help='Validate and create evidence without writing.')
        parser.add_argument('--write', action='store_true', help='Permit the transactional repair.')
        parser.add_argument('--confirm-repair', action='store_true', help='Explicitly confirm the repair write.')

    def handle(self, *args, **options):
        confirmed = options['confirm_repair'] or os.getenv('INVENTORY_REPAIR_CONFIRM') == 'I_UNDERSTAND_INVENTORY_REPAIR'
        if options['dry_run'] and options['write']:
            raise CommandError('Choose either --dry-run or --write, not both.')
        if options['write'] and not confirmed:
            raise CommandError('Repair writes require --confirm-repair or INVENTORY_REPAIR_CONFIRM=I_UNDERSTAND_INVENTORY_REPAIR.')
        if 'sqlite' not in connections['default'].settings_dict.get('ENGINE', ''):
            raise CommandError('This repair command is restricted to the SQLite local source database; do not run it against PostgreSQL.')
        selected = Location.objects.filter(pk=options['location_id'], active=True).first()
        if not selected:
            raise CommandError('The selected location does not exist or is not active.')
        report = diagnostic_report()
        defaults = report['default_locations']
        if len(defaults) > 1:
            self.stdout.write(f'Operator selected location {selected.code} from {len(defaults)} existing defaults.')
        products = list(Product.objects.order_by('id'))
        balances = {balance.product_id: balance for balance in InventoryBalance.objects.filter(location=selected)}
        missing = [product for product in products if product.pk not in balances]
        negative = [balance for balance in balances.values() if balance.quantity < 0]
        all_negative = report['negative_values']
        if missing:
            raise CommandError(f'Repair refused: {len(missing)} products have no balance at selected location {selected.code}.')
        if negative or all_negative:
            raise CommandError('Repair refused: negative stock/balance values must be reviewed; repair never creates or normalizes negative inventory.')
        backup, checksum, digest = backup_sqlite(Path(settings.DATABASES['default']['NAME']), options['backup_dir'])
        audit_path = Path(options['backup_dir']).expanduser().resolve() / f'integrity-repair-{timestamp()}.json'
        audit = {'action': 'repair_location_integrity', 'selected_location': {'id': selected.pk, 'code': selected.code, 'name': selected.name}, 'before': report, 'backup': {'path': str(backup), 'checksum': str(checksum), 'sha256': digest}, 'write_requested': options['write']}
        audit_path.write_text(json.dumps(audit, indent=2, default=str), encoding='utf-8')
        self.stdout.write(f'Backup: {backup} (sha256={digest})')
        self.stdout.write(f'Audit report: {audit_path}')
        if not options['write']:
            self.stdout.write(self.style.WARNING('DRY RUN: no location or Product.stock writes were made.'))
            return
        with transaction.atomic():
            Location.objects.filter(is_default=True).update(is_default=False)
            Location.objects.filter(pk=selected.pk).update(is_default=True)
            for product in products:
                Product.objects.filter(pk=product.pk).update(stock=balances[product.pk].quantity)
            after = diagnostic_report()
            if not after['ok']:
                raise CommandError('Repair rolled back because post-repair diagnostics failed: ' + '; '.join(after['blocking_errors']))
        self.stdout.write(self.style.SUCCESS(f'Repaired default location to {selected.code}; rebuilt Product.stock for {len(products)} products.'))
        self.stdout.write('Rollback guidance: stop writes, preserve this backup and audit report, restore the SQLite backup, then rerun diagnostics.')
