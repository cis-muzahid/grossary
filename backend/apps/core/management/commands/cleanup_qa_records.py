import json
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction

from apps.core.migration_tools import backup_sqlite, timestamp
from apps.core.models import Customer, CustomerAddress, HeldSale, Order, OrderItem


class Command(BaseCommand):
    help = (
        'Preview or delete an explicitly identified local QA customer and all of that customer\'s orders. '
        'Default is dry-run; deletion requires --write --confirm-cleanup. Always creates a SQLite backup, '
        'checksum, and audit report before any write.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--customer-mobile', required=True, help='Exact mobile number of the QA customer.')
        parser.add_argument(
            '--order-number',
            action='append',
            dest='order_numbers',
            required=True,
            help='Exact QA order number; repeat for every order that belongs to the customer.',
        )
        parser.add_argument('--backup-dir', default=str(settings.BASE_DIR / 'qa_cleanup_backups'))
        parser.add_argument('--dry-run', action='store_true', help='Validate and create evidence without deleting.')
        parser.add_argument('--write', action='store_true', help='Permit the transactional deletion.')
        parser.add_argument('--confirm-cleanup', action='store_true', help='Explicitly confirm the requested deletion.')

    def handle(self, *args, **options):
        if 'sqlite' not in connections['default'].settings_dict.get('ENGINE', ''):
            raise CommandError('QA cleanup is restricted to the local SQLite database; do not run it against PostgreSQL.')
        if options['dry_run'] and options['write']:
            raise CommandError('Choose either --dry-run or --write, not both.')
        if options['write'] and not options['confirm_cleanup']:
            raise CommandError('QA cleanup writes require both --write and --confirm-cleanup.')

        mobile = (options['customer_mobile'] or '').strip()
        if not mobile:
            raise CommandError('--customer-mobile must be an exact, non-empty value.')
        order_numbers = [value.strip() for value in (options['order_numbers'] or []) if value.strip()]
        if not order_numbers:
            raise CommandError('At least one explicit --order-number is required.')
        if len(set(order_numbers)) != len(order_numbers):
            raise CommandError('Refusing cleanup: duplicate --order-number values were supplied.')

        customer = self._resolve_customer(mobile)
        orders = self._resolve_orders(customer, order_numbers)
        self._refuse_ambiguous_cleanup(customer, orders, order_numbers)

        backup, checksum, digest = backup_sqlite(
            Path(settings.DATABASES['default']['NAME']),
            options['backup_dir'],
        )
        audit_path = Path(options['backup_dir']).expanduser().resolve() / f'qa-cleanup-{timestamp()}.json'
        audit = {
            'action': 'cleanup_qa_records',
            'created_at': datetime.now(timezone.utc).isoformat(),
            'criteria': {'customer_mobile': mobile, 'order_numbers': order_numbers},
            'dry_run': not options['write'],
            'write_requested': options['write'],
            'database': {
                'engine': connections['default'].settings_dict.get('ENGINE'),
                'name': str(settings.DATABASES['default'].get('NAME')),
            },
            'customer': self._customer_snapshot(customer),
            'orders': [self._order_snapshot(order) for order in orders],
            'related': {
                'addresses': CustomerAddress.objects.filter(customer=customer).count(),
                'sales': customer.sales.count(),
                'held_sales': HeldSale.objects.filter(customer=customer).count(),
            },
            'linked_user': self._user_snapshot(customer),
            'backup': {'path': str(backup), 'checksum': str(checksum), 'sha256': digest},
        }
        audit_path.write_text(json.dumps(audit, indent=2, default=str), encoding='utf-8')
        self.stdout.write(f'Backup: {backup} (sha256={digest})')
        self.stdout.write(f'Audit report: {audit_path}')

        if not options['write']:
            self.stdout.write(self.style.WARNING('DRY RUN: no QA customer or order records were deleted.'))
            return

        with transaction.atomic():
            deleted_orders, _ = Order.objects.filter(pk__in=[order.pk for order in orders]).delete()
            deleted_customers, _ = Customer.objects.filter(pk=customer.pk).delete()
            if Customer.objects.filter(pk=customer.pk).exists():
                raise CommandError('QA cleanup rolled back because the customer still exists.')
            if Order.objects.filter(order_number__in=order_numbers).exists():
                raise CommandError('QA cleanup rolled back because one or more orders still exist.')

        audit['result'] = {
            'completed_at': datetime.now(timezone.utc).isoformat(),
            'deleted_customers': deleted_customers,
            'deleted_orders_and_items': deleted_orders,
            'linked_user_retained': bool(customer.user_id),
        }
        audit_path.write_text(json.dumps(audit, indent=2, default=str), encoding='utf-8')
        self.stdout.write(self.style.SUCCESS(
            f'Deleted QA customer {customer.pk} and {len(orders)} order(s).'
        ))
        if customer.user_id:
            self.stdout.write(
                f'Linked login user {customer.user_id} was intentionally retained; review it separately before production.'
            )
        self.stdout.write('Rollback guidance: stop writes, preserve this audit report, restore the backup, and rerun diagnostics.')

    def _resolve_customer(self, mobile):
        customers = list(Customer.objects.filter(mobile=mobile))
        if not customers:
            raise CommandError(f'Refusing cleanup: no customer has exact mobile {mobile!r}.')
        if len(customers) != 1:
            raise CommandError(f'Refusing cleanup: mobile {mobile!r} is ambiguous ({len(customers)} customers).')
        return customers[0]

    def _resolve_orders(self, customer, order_numbers):
        orders = list(Order.objects.filter(order_number__in=order_numbers).select_related('customer'))
        found = {order.order_number for order in orders}
        missing = sorted(set(order_numbers) - found)
        if missing:
            raise CommandError(f'Refusing cleanup: order number(s) not found: {", ".join(missing)}.')
        wrong = [order.order_number for order in orders if order.customer_id != customer.pk]
        if wrong:
            raise CommandError(
                f'Refusing cleanup: order(s) do not belong to customer {customer.pk}: {", ".join(sorted(wrong))}.'
            )
        return orders

    def _refuse_ambiguous_cleanup(self, customer, orders, order_numbers):
        all_numbers = set(Order.objects.filter(customer=customer).values_list('order_number', flat=True))
        supplied = set(order_numbers)
        if all_numbers != supplied:
            extra = sorted(all_numbers - supplied)
            if extra:
                raise CommandError(
                    'Refusing ambiguous cleanup: customer has additional orders not listed: '
                    f'{", ".join(extra)}. Supply every order number explicitly.'
                )
            raise CommandError('Refusing ambiguous cleanup: supplied order set does not match the customer.')
        if customer.sales.exists():
            raise CommandError('Refusing cleanup: customer has sale records; manual review is required.')
        if HeldSale.objects.filter(customer=customer).exists():
            raise CommandError('Refusing cleanup: customer has held-sale records; manual review is required.')

    def _customer_snapshot(self, customer):
        return {
            'id': customer.pk,
            'name': customer.name,
            'mobile': customer.mobile,
            'email': customer.email,
            'loyalty_points': customer.loyalty_points,
            'user_id': customer.user_id,
        }

    def _order_snapshot(self, order):
        return {
            'id': order.pk,
            'order_number': order.order_number,
            'status': order.status,
            'total': str(order.total),
            'idempotency_key': order.idempotency_key,
            'item_count': OrderItem.objects.filter(order=order).count(),
        }

    def _user_snapshot(self, customer):
        user = customer.user
        if user is None:
            return None
        return {
            'id': user.pk,
            'username': user.username,
            'email': user.email,
            'is_staff': user.is_staff,
            'is_superuser': user.is_superuser,
            'is_active': user.is_active,
            'retained': True,
        }
