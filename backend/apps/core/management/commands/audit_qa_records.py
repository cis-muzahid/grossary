import json

from django.core.management.base import BaseCommand, CommandError

from apps.core.qa_audit import build_audit


class Command(BaseCommand):
    help = (
        'Read-only reconciliation audit for explicitly named QA customers/orders. '
        'Reports related records, stock effects, risks, and a proposed cleanup plan. '
        'Never deletes, updates, restores stock, migrates, or writes files.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--customer-username', help='Exact Django username of the QA customer.')
        parser.add_argument(
            '--order-id',
            action='append',
            dest='order_ids',
            type=int,
            help='Exact order database id; repeat for every order that must be audited.',
        )
        parser.add_argument('--json', action='store_true', dest='as_json', help='Print machine-readable JSON.')

    def handle(self, *args, **options):
        report = build_audit(options.get('customer_username'), options.get('order_ids'))
        if options['as_json']:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True, default=str))
        else:
            self._write_text(report)
        if not report['cleanup']['safe_to_delete']:
            raise CommandError(
                f'QA cleanup cannot be approved: {len(report["cleanup"]["blocking_risks"])} blocking risk(s).'
            )

    def _write_text(self, report):
        cleanup = report['cleanup']
        safe = cleanup['safe_to_delete']
        style = self.style.SUCCESS if safe else self.style.ERROR
        verdict = 'SAFE TO APPROVE WITH PLAN' if safe and cleanup['requires_operator_reconciliation'] else (
            'SAFE' if safe else 'BLOCKED'
        )
        self.stdout.write(style(f'QA audit: {verdict}'))
        self.stdout.write(f'Read-only: {report["read_only"]}')
        self.stdout.write(f'Customer: {report["customer"]["id"]} {report["customer"]["name"]} ({report["customer"]["mobile"]})')
        user = report['user']
        self.stdout.write(f'Linked user: {user["username"] if user else "none"} (retained={bool(user)})')
        self.stdout.write('')

        self._section('ORDERS AND ITEMS', [
            f'Order {order["order_number"]} (id {order["id"]}, status={order["status"]}, '
            f'total={order["total"]}, location={order["location"]["code"]})'
            for order in report['orders']
        ])
        for order in report['orders']:
            for item in order['items']:
                self.stdout.write(
                    f'    item {item["id"]}: product {item["product_id"]} {item["product_name"]} '
                    f'qty={item["quantity"]} unit={item["unit_price"]} tax={item["tax_rate"]}%'
                )
            if order['movements']:
                for movement in order['movements']:
                    self.stdout.write(
                        f'    movement {movement["id"]}: {movement["movement_type"]} '
                        f'{movement["quantity"]} ({movement["before_quantity"]} -> {movement["after_quantity"]}) '
                        f'location={movement["location_code"]}'
                    )
        if report['other_customer_orders']:
            self._section('OTHER CUSTOMER ORDERS', [
                f'Order {order["order_number"]} (id {order["id"]}, status={order["status"]}, total={order["total"]})'
                for order in report['other_customer_orders']
            ])

        self._section('SALES / PAYMENTS / RETURNS', [
            f'Sale {sale["invoice_number"]} (id {sale["id"]}, total={sale["total"]}, '
            f'payments={len(sale["payments"])}, returns={len(sale["returns"])})'
            for sale in report['sales']
        ] + [
            f'Payment {payment["id"]}: sale={payment["id"]}, mode={payment["mode"]}, amount={payment["amount"]}'
            for payment in report['payments']
        ] + [
            f'Return {record["id"]}: refund_mode={record["refund_mode"]}, total={record["total"]}'
            for record in report['returns']
        ])

        self._section('AUDIT LOGS', [
            f'AuditLog {log["id"]}: {log["action"]} {log["entity"]}#{log["entity_id"]} '
            f'(matched_by={log["matched_by"]})'
            for log in report['audit_logs']
        ] + [
            f'AuditLog {log["id"]}: user activity by retained login (not linked to an audited record)'
            for log in report['user_activity_audit_logs']
        ])

        self._section('IDEMPOTENCY', [
            f'Order key: {key}' for key in report['idempotency']['order_keys']
        ] + [
            f'Sale collision: {sale["invoice_number"]} key={sale["idempotency_key"]}'
            for sale in report['idempotency']['sale_collisions']
        ] + [
            f'Transfer collision: {transfer["reference"]} key={transfer["idempotency_key"]}'
            for transfer in report['idempotency']['transfer_collisions']
        ])

        self._section('STOCK RESTORATION PLAN (NOT EXECUTED)', [
            f'Product {plan["product_id"]} {plan["product_name"]} at {plan["location_code"]}: '
            f'add {plan["quantity_to_restore"]}; balance {plan["balance_current"]} -> '
            f'{plan["balance_expected_after"]}; Product.stock {plan["product_stock_current"]} -> '
            f'{plan["product_stock_expected_after"]}; movement_ids={plan["movement_ids"]}'
            for plan in cleanup['plan']['inventory_restoration']
        ])

        self._section('GLOBAL INTEGRITY', [
            f'ok={report["global_integrity"]["ok"]}',
            f'blocking_errors={report["global_integrity"]["blocking_errors"]}',
            f'counts={report["global_integrity"]["counts"]}',
        ])

        self._section('BLOCKING RISKS', [
            f'[{item["code"]}] {item["message"]}' for item in cleanup['blocking_risks']
        ], self.style.ERROR)
        self._section('WARNINGS', [
            f'[{item["code"]}] {item["message"]}' for item in cleanup['warnings']
        ], self.style.WARNING)

        self._section('PROPOSED CLEANUP PLAN (NOT EXECUTED)', [
            f'customers={cleanup["plan"]["customer_ids"]}',
            f'orders={cleanup["plan"]["order_ids"]}',
            f'order_items={cleanup["plan"]["order_item_ids"]}',
            f'addresses={cleanup["plan"]["address_ids"]}',
            f'stock_movements={cleanup["plan"]["stock_movement_ids"]}',
            f'sales_to_delete={cleanup["plan"]["sales_to_delete"]}',
            f'user_to_delete={cleanup["plan"]["user_to_delete"]}',
            f'audit_log_ids_to_retain={cleanup["plan"]["audit_log_ids_to_retain"]}',
            f'safe_to_delete={cleanup["safe_to_delete"]}',
            f'safe_to_run_cleanup_command_alone={cleanup["safe_to_run_cleanup_command_alone"]}',
            f'requires_operator_reconciliation={cleanup["requires_operator_reconciliation"]}',
            cleanup['tooling_note'],
        ])
        self.stdout.write('')

    def _section(self, title, rows, style=None):
        self.stdout.write(title)
        if not rows:
            self.stdout.write('  (none)')
        for row in rows:
            self.stdout.write(style(f'  - {row}') if style else f'  - {row}')
