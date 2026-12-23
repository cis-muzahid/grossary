import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from apps.core.qa_reconcile import (
    EXPECT_FORMAT,
    apply_plan,
    build_plan,
    write_immutable_report,
)


class Command(BaseCommand):
    help = (
        'Atomically clean up explicitly approved QA orders and restore their stock. '
        'Requires a passing audit_qa_records result, complete order ids, exact movement ids, '
        'and exact expected balance/Product.stock quantities. Default is dry-run; writes '
        'require --write --confirm-reconciliation plus --approval-reference. Never deletes '
        'sales, payments, returns, audit logs, or unsupported relationships. Rolls back on '
        'any mismatch.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--customer-username', required=True,
                            help='Exact Django username linked to the QA customer.')
        parser.add_argument('--order-id', action='append', dest='order_ids', type=int,
                            help='Exact order database id; repeat for every customer order.')
        parser.add_argument('--movement-id', action='append', dest='movement_ids', type=int,
                            help='Exact StockMovement id to delete; repeat for every movement.')
        parser.add_argument('--expect', action='append', dest='expectations',
                            help=f'Expected reconciliation: {EXPECT_FORMAT}. Repeat per product/location.')
        parser.add_argument('--approval-reference',
                            help='Operator approval/change reference required for --write.')
        parser.add_argument('--backup-dir', default=None,
                            help='Backup directory (default: qa_reconciliation_backups).')
        parser.add_argument('--report-dir', default=None,
                            help='Immutable report directory (default: qa_reconciliation_reports).')
        parser.add_argument('--dry-run', action='store_true',
                            help='Validate and write a plan report only; this is the default.')
        parser.add_argument('--write', action='store_true',
                            help='Permit the single atomic cleanup/reconciliation.')
        parser.add_argument('--confirm-reconciliation', action='store_true',
                            help='Explicitly confirm the approved reconciliation.')
        parser.add_argument('--delete-user', action='store_true',
                            help='Separately requested deletion of the linked login user.')
        parser.add_argument('--confirm-delete-user', action='store_true',
                            help='Second confirmation needed with --delete-user.')
        parser.add_argument('--json', action='store_true', dest='as_json',
                            help='Print machine-readable JSON.')

    def handle(self, *args, **options):
        engine = connections['default'].settings_dict.get('ENGINE', '')
        if 'sqlite' not in engine:
            raise CommandError(
                'QA reconciliation is restricted to the local SQLite database; '
                'do not run it against PostgreSQL.'
            )

        write = bool(options['write'])
        if options['dry_run'] and write:
            raise CommandError('Choose either --dry-run or --write, not both.')
        if write and not options['confirm_reconciliation']:
            raise CommandError('Writes require both --write and --confirm-reconciliation.')
        approval = (options.get('approval_reference') or '').strip()
        if write and not approval:
            raise CommandError('Writes require a non-empty --approval-reference.')
        if not write and options['confirm_reconciliation']:
            raise CommandError('--confirm-reconciliation is only valid with --write.')
        if options['delete_user'] and not options['confirm_delete_user']:
            raise CommandError('--delete-user also requires --confirm-delete-user.')
        if options['confirm_delete_user'] and not options['delete_user']:
            raise CommandError('--confirm-delete-user is only valid with --delete-user.')

        backup_dir = options.get('backup_dir') or str(
            settings.BASE_DIR / 'qa_reconciliation_backups'
        )
        report_dir = options.get('report_dir') or str(
            settings.BASE_DIR / 'qa_reconciliation_reports'
        )

        try:
            plan = build_plan(
                options.get('customer_username'),
                options.get('order_ids'),
                options.get('movement_ids'),
                options.get('expectations'),
                approval_reference=approval,
                delete_user=options['delete_user'],
                confirm_delete_user=options['confirm_delete_user'],
            )
        except CommandError as exc:
            self._emit_error(exc, options['as_json'])
            raise

        if not write:
            plan['status'] = 'dry_run'
            plan['read_only'] = True
            plan['dry_run_report'] = write_immutable_report(
                report_dir, 'qa-reconcile-dry-run', plan
            )
            self._emit(plan, options['as_json'])
            return

        try:
            result = apply_plan(plan, backup_dir, report_dir)
        except CommandError as exc:
            self._emit_error(exc, options['as_json'])
            raise
        self._emit(result, options['as_json'])

    def _emit_error(self, exc, as_json):
        if as_json:
            self.stdout.write(json.dumps({
                'command': 'cleanup_qa_reconcile',
                'status': 'refused',
                'error': str(exc),
            }, indent=2, sort_keys=True))
        else:
            self.stderr.write(self.style.ERROR(f'QA reconciliation refused: {exc}'))

    def _emit(self, payload, as_json):
        if as_json:
            self.stdout.write(json.dumps(payload, indent=2, sort_keys=True, default=str))
            return
        self._write_text(payload)

    def _write_text(self, payload):
        status = payload.get('status')
        if status == 'applied':
            self.stdout.write(self.style.SUCCESS('QA reconciliation: APPLIED'))
        elif status == 'dry_run':
            self.stdout.write(self.style.SUCCESS('QA reconciliation: DRY RUN VALIDATED'))
        else:
            self.stdout.write(self.style.WARNING(f'QA reconciliation: {status}'))
        self.stdout.write(f'Read-only: {payload.get("read_only", status == "dry_run")}')
        approval = payload.get('approval') or {}
        self.stdout.write(f'Approval reference: {approval.get("reference") or "(dry-run only)"}')
        customer = payload.get('customer') or {}
        self.stdout.write(
            f'Customer: {customer.get("id")} {customer.get("name")} ({customer.get("mobile")})'
        )
        user = payload.get('user') or {}
        self.stdout.write(
            f'Login user: {user.get("username")} action={user.get("action")} '
            f'(default policy: retain)'
        )
        audit = payload.get('audit') or {}
        self.stdout.write(
            f'Audit gate: safe_to_delete={audit.get("safe_to_delete")} '
            f'blockers={len(audit.get("blocking_risks") or [])} '
            f'warnings={len(audit.get("warnings") or [])}'
        )
        for warning in audit.get('warnings') or []:
            self.stdout.write(self.style.WARNING(f'  warning [{warning["code"]}] {warning["message"]}'))

        self._section('APPROVED ORDERS', [
            f'Order {order["order_number"]} (id {order["id"]}, status={order["status"]}, '
            f'location={order["location_code"]})'
            for order in payload.get('orders') or []
        ])
        self._section('EXPECTED RECONCILIATION', [
            f'Product {item["product_id"]} at location {item["location_id"]}: '
            f'balance {item["balance_before"]} -> {item["balance_after"]}, '
            f'Product.stock {item["product_stock_before"]} -> {item["product_stock_after"]}, '
            f'movements={item["movement_ids"]}'
            for item in payload.get('expectations') or []
        ])
        self._section('PLANNED ACTIONS', payload.get('planned_actions') or [])
        self._section('DELETIONS', [
            f'{key}: {value}' for key, value in (payload.get('deletions') or {}).items()
        ])

        if payload.get('restored'):
            self._section('STOCK RESTORED', [
                f'Balance {item["balance_id"]} product {item["product_id"]} '
                f'location {item["location_code"]}: {item["balance_before"]} -> '
                f'{item["balance_after"]}; Product.stock {item["product_stock_before"]} -> '
                f'{item["product_stock_after"]}'
                for item in payload['restored']
            ])
        if payload.get('deleted'):
            self._section('DELETED RECORDS', [
                f'{key}: count={value["count"]} detail={value["detail"]}'
                for key, value in payload['deleted'].items()
            ])

        backup = payload.get('backup')
        if backup:
            self._section('VERIFIED BACKUP', [
                f'path={backup["path"]}',
                f'sha256={backup["sha256"]}',
                f'integrity_check={backup["integrity_check"]} verified={backup["verified"]}',
                f'checksum={backup["checksum_path"]}',
            ])
        for key in ('dry_run_report', 'plan_report', 'failure_report', 'result_report'):
            report = payload.get(key)
            if report:
                self._section(key.upper(), [
                    f'path={report["path"]}',
                    f'sha256={report["sha256"]} mode={report["immutable_mode"]}',
                    f'checksum={report["checksum_path"]}',
                ])
        if payload.get('post_write'):
            post = payload['post_write']['global_integrity']
            self._section('POST-WRITE GLOBAL INTEGRITY', [
                f'ok={post["ok"]}',
                f'blocking_errors={post["blocking_errors"]}',
                f'counts={payload["post_write"]["counts"]}',
            ])
        if payload.get('verification'):
            self._section('POST-WRITE VERIFICATION', [
                f'{key}={value}' for key, value in payload['verification'].items()
            ])
        self.stdout.write('')

    def _section(self, title, rows):
        self.stdout.write(title)
        if not rows:
            self.stdout.write('  (none)')
        for row in rows:
            self.stdout.write(f'  - {row}')
