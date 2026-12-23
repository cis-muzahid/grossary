import json
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management.base import CommandError
from django.db.models import Q

from .location_integrity import diagnostic_report
from .models import (
    AuditLog,
    Customer,
    CustomerAddress,
    HeldSale,
    InventoryBalance,
    Order,
    Purchase,
    Return,
    Sale,
    StockMovement,
    StockTransfer,
)

TWOPLACES = Decimal('0.01')


def decimal(value):
    return Decimal(value or 0)


def same_money(left, right):
    return abs(decimal(left) - decimal(right)) <= TWOPLACES


def money_text(value):
    return str(decimal(value))


def risk(code, message):
    return {'code': code, 'message': message}


def resolve_customer(customer_username=None, order_ids=None):
    username = (customer_username or '').strip()
    order_ids = [int(value) for value in (order_ids or [])]
    if not username and not order_ids:
        raise CommandError('Provide an exact --customer-username and/or at least one --order-id; broad matching is refused.')

    if username:
        users = list(User.objects.filter(username=username))
        if len(users) != 1:
            raise CommandError(f'No unique Django user has the exact username {username!r}.')
        customer = Customer.objects.select_related('user').filter(user=users[0]).first()
        if not customer:
            raise CommandError(f'User {username!r} is not linked to a storefront customer.')
        if order_ids:
            found = set(Order.objects.filter(pk__in=order_ids).values_list('pk', flat=True))
            missing = sorted(set(order_ids) - found)
            if missing:
                raise CommandError(f'Order id(s) not found: {", ".join(str(value) for value in missing)}.')
            wrong = list(Order.objects.filter(pk__in=order_ids).exclude(customer=customer)
                         .values_list('order_number', flat=True))
            if wrong:
                raise CommandError(f'Order(s) do not belong to customer {username!r}: {", ".join(sorted(wrong))}.')
        return customer, order_ids

    orders = list(Order.objects.select_related('customer', 'customer__user').filter(pk__in=order_ids))
    found = {order.pk for order in orders}
    missing = sorted(set(order_ids) - found)
    if missing:
        raise CommandError(f'Order id(s) not found: {", ".join(str(value) for value in missing)}.')
    customer_ids = {order.customer_id for order in orders}
    if len(customer_ids) != 1:
        raise CommandError('Order ids resolve to multiple customers; provide one exact customer username or one customer\'s orders.')
    customer = orders[0].customer
    return customer, order_ids


def _order_snapshot(order):
    return {
        'id': order.pk,
        'order_number': order.order_number,
        'status': order.status,
        'customer_id': order.customer_id,
        'location': {
            'id': order.location_id,
            'code': order.location.code if order.location else None,
            'name': order.location.name if order.location else None,
            'is_default': order.location.is_default if order.location else None,
        },
        'address_id': order.address_id,
        'subtotal': money_text(order.subtotal),
        'tax': money_text(order.tax),
        'discount': money_text(order.discount),
        'total': money_text(order.total),
        'payment_method': order.payment_method,
        'idempotency_key': order.idempotency_key,
        'created_at': order.created_at.isoformat() if order.created_at else None,
    }


def _item_snapshot(item):
    line_subtotal = decimal(item.quantity) * decimal(item.unit_price)
    line_tax = line_subtotal * decimal(item.tax_rate) / Decimal('100')
    return {
        'id': item.pk,
        'order_id': item.order_id,
        'product_id': item.product_id,
        'product_name': item.product.name,
        'product_sku': item.product.sku,
        'quantity': money_text(item.quantity),
        'unit_price': money_text(item.unit_price),
        'tax_rate': money_text(item.tax_rate),
        'line_subtotal': money_text(line_subtotal),
        'line_tax': money_text(line_tax),
        'line_total': money_text(line_subtotal + line_tax),
    }


def _movement_snapshot(movement):
    return {
        'id': movement.pk,
        'product_id': movement.product_id,
        'product_name': movement.product.name if movement.product else None,
        'location_id': movement.location_id,
        'location_code': movement.location.code if movement.location else None,
        'movement_type': movement.movement_type,
        'quantity': money_text(movement.quantity),
        'before_quantity': money_text(movement.before_quantity),
        'after_quantity': money_text(movement.after_quantity),
        'reason': movement.reason,
        'created_by_id': movement.created_by_id,
        'created_at': movement.created_at.isoformat() if movement.created_at else None,
    }


def _sale_snapshot(sale):
    items = list(sale.items.select_related('product').order_by('pk'))
    payments = list(sale.payments.order_by('pk'))
    returns = list(Return.objects.filter(sale=sale).prefetch_related('items__sale_item__product').order_by('pk'))
    item_total = sum(decimal(item.quantity) * decimal(item.unit_price) for item in items)
    tax_total = sum(decimal(item.quantity) * decimal(item.unit_price) * decimal(item.tax_rate) / Decimal('100')
                    for item in items)
    payment_total = sum(decimal(payment.amount) for payment in payments)
    issues = []
    if not same_money(item_total, sale.subtotal):
        issues.append(f'Sale {sale.invoice_number} item subtotal {item_total} != sale subtotal {sale.subtotal}.')
    if not same_money(tax_total, sale.tax):
        issues.append(f'Sale {sale.invoice_number} item tax {tax_total} != sale tax {sale.tax}.')
    if not same_money(payment_total, sale.total):
        issues.append(f'Sale {sale.invoice_number} payments {payment_total} != sale total {sale.total}.')
    return {
        'id': sale.pk,
        'invoice_number': sale.invoice_number,
        'idempotency_key': sale.idempotency_key,
        'customer_id': sale.customer_id,
        'location_id': sale.location_id,
        'cashier_id': sale.cashier_id,
        'status': sale.status,
        'subtotal': money_text(sale.subtotal),
        'discount': money_text(sale.discount),
        'tax': money_text(sale.tax),
        'total': money_text(sale.total),
        'created_at': sale.created_at.isoformat() if sale.created_at else None,
        'items': [{
            'id': item.pk,
            'product_id': item.product_id,
            'product_name': item.product.name,
            'quantity': money_text(item.quantity),
            'unit_price': money_text(item.unit_price),
            'tax_rate': money_text(item.tax_rate),
            'returned_quantity': money_text(item.returned_quantity),
        } for item in items],
        'payments': [{
            'id': payment.pk,
            'mode': payment.mode,
            'amount': money_text(payment.amount),
        } for payment in payments],
        'returns': [{
            'id': record.pk,
            'refund_mode': record.refund_mode,
            'total': money_text(record.total),
            'created_by_id': record.created_by_id,
            'created_at': record.created_at.isoformat() if record.created_at else None,
            'items': [{
                'id': item.pk,
                'sale_item_id': item.sale_item_id,
                'product_id': item.sale_item.product_id,
                'product_name': item.sale_item.product.name,
                'quantity': money_text(item.quantity),
                'amount': money_text(item.amount),
            } for item in record.items.all()],
        } for record in returns],
        'financial_issues': issues,
    }


def _audit_log_snapshot(log, reason):
    return {
        'id': log.pk,
        'user_id': log.user_id,
        'username': log.user.username if log.user else None,
        'action': log.action,
        'entity': log.entity,
        'entity_id': log.entity_id,
        'detail': log.detail,
        'created_at': log.created_at.isoformat() if log.created_at else None,
        'matched_by': reason,
    }


def build_audit(customer_username=None, order_ids=None, alias='default'):
    customer, requested_order_ids = resolve_customer(customer_username, order_ids)
    blocking, warnings = [], []

    def block(code, message):
        blocking.append(risk(code, message))

    def warn(code, message):
        warnings.append(risk(code, message))

    customer_orders = list(Order.objects.filter(customer=customer)
                           .select_related('location', 'address').order_by('pk'))
    if requested_order_ids:
        selected_orders = [order for order in customer_orders if order.pk in set(requested_order_ids)]
        missing = sorted(set(requested_order_ids) - {order.pk for order in selected_orders})
        if missing:
            raise CommandError(f'Order id(s) do not belong to the selected customer: {", ".join(str(value) for value in missing)}.')
    else:
        selected_orders = customer_orders

    extra_orders = [order for order in customer_orders if order.pk not in {item.pk for item in selected_orders}]
    if extra_orders:
        block(
            'orders.incomplete_selection',
            'The customer has additional orders not included in the audit: '
            + ', '.join(f'{order.order_number} (id {order.pk})' for order in extra_orders)
            + '. Cleanup of the customer cannot be approved from a partial order set.',
        )

    addresses = list(CustomerAddress.objects.filter(customer=customer).order_by('pk'))
    address_ids = {address.pk for address in addresses}

    user = customer.user
    user_snapshot = None
    if user is None:
        warn('user.missing', 'Customer has no linked Django login user.')
    else:
        related = {
            'sales_as_cashier': Sale.objects.filter(cashier=user).count(),
            'audit_logs': AuditLog.objects.filter(user=user).count(),
            'stock_movements': StockMovement.objects.filter(created_by=user).count(),
            'purchases': Purchase.objects.filter(created_by=user).count(),
            'returns': Return.objects.filter(created_by=user).count(),
            'held_sales': HeldSale.objects.filter(cashier=user).count(),
            'stock_transfers': StockTransfer.objects.filter(created_by=user).count(),
        }
        user_snapshot = {
            'id': user.pk,
            'username': user.username,
            'email': user.email,
            'is_staff': user.is_staff,
            'is_superuser': user.is_superuser,
            'is_active': user.is_active,
            'retained_by_cleanup': True,
            'related_records': related,
        }
        if user.is_staff or user.is_superuser:
            warn('user.privileged', f'Customer login {user.username!r} is staff/superuser; review separately.')
        if any(related.values()):
            warn(
                'user.related_records',
                'The linked login user still owns related records; deleting the customer leaves the user and those records in place.',
            )
        warn(
            'user.orphaned_by_cleanup',
            f'Cleanup deletes the customer but retains login user {user.username!r}; the login becomes an orphaned account.',
        )

    customer_sales = list(Sale.objects.filter(customer=customer)
                          .select_related('location', 'cashier')
                          .prefetch_related('items__product', 'payments').order_by('pk'))
    order_keys = [order.idempotency_key for order in selected_orders]
    sale_key_collisions = list(Sale.objects.filter(idempotency_key__in=[key for key in order_keys if key])
                               .exclude(pk__in=[sale.pk for sale in customer_sales]).order_by('pk'))
    transfer_key_collisions = list(StockTransfer.objects.filter(idempotency_key__in=[key for key in order_keys if key])
                                   .select_related('product', 'source_location', 'destination_location',
                                                   'created_by').order_by('pk'))

    if customer_sales:
        block('sales.present', f'{len(customer_sales)} sale record(s) reference this customer; cleanup would orphan or conflict with financial history.')
    if HeldSale.objects.filter(customer=customer).exists():
        block('held_sales.present', 'Held-sale record(s) reference this customer; cleanup would leave them without a customer.')
    if sale_key_collisions:
        block('idempotency.sale_collision', 'Order idempotency key(s) are also used by Sale record(s).')
    if transfer_key_collisions:
        block('idempotency.transfer_collision', 'Order idempotency key(s) are also used by StockTransfer record(s).')

    for key in order_keys:
        if not key:
            block('idempotency.missing', 'One or more audited orders have an empty idempotency key.')
    if len(set(order_keys)) != len(order_keys):
        block('idempotency.duplicate', 'Audited orders share an idempotency key.')
    if order_keys:
        warn(
            'idempotency.released',
            'Cleanup releases the audited order idempotency key(s); a later retry can create a new order unless the key is retired in the approved plan.',
        )

    global_report = diagnostic_report(alias)
    global_integrity = {
        'ok': bool(global_report.get('ok')),
        'blocking_errors': list(global_report.get('blocking_errors') or []),
        'counts': {
            'default_locations': len(global_report.get('default_locations') or []),
            'missing_balances': len(global_report.get('missing_balances') or []),
            'mismatches': len(global_report.get('mismatches') or []),
            'duplicate_balances': len(global_report.get('duplicate_balances') or []),
            'negative_values': len(global_report.get('negative_values') or []),
        },
    }
    if not global_integrity['ok']:
        details = '; '.join(message.rstrip('.') for message in global_integrity['blocking_errors'])
        warn(
            'integrity.global',
            'Global location/stock diagnostics are not clean: '
            + details
            + '. The approved reconciliation plan must cover these global issues before cutover.',
        )

    orders_payload = []
    restoration = {}
    all_movements = []
    for order in selected_orders:
        order_issues = []
        items = list(order.items.select_related('product').order_by('pk'))
        order_movements = list(StockMovement.objects.filter(reason=order.order_number)
                               .select_related('product', 'location', 'created_by').order_by('pk'))
        all_movements.extend(order_movements)
        variant_movements = list(StockMovement.objects.filter(reason__icontains=order.order_number)
                                 .exclude(reason=order.order_number)
                                 .select_related('product', 'location', 'created_by').order_by('pk'))

        if not items:
            block('order.no_items', f'Order {order.order_number} has no order items.')
        if order.location_id is None:
            block('order.location_missing', f'Order {order.order_number} has no inventory location.')
        if order.status != 'confirmed':
            block('order.status_unexpected', f'Order {order.order_number} has status {order.status!r}; expected confirmed.')
        if order.address_id and order.address_id not in address_ids:
            block('order.address_mismatch', f'Order {order.order_number} references address {order.address_id} outside this customer.')

        expected_subtotal = sum(decimal(item.quantity) * decimal(item.unit_price) for item in items)
        expected_tax = sum(decimal(item.quantity) * decimal(item.unit_price) * decimal(item.tax_rate) / Decimal('100')
                           for item in items)
        expected_total = expected_subtotal + expected_tax - decimal(order.discount)
        financial_ok = (
            same_money(expected_subtotal, order.subtotal)
            and same_money(expected_tax, order.tax)
            and same_money(expected_total, order.total)
        )
        if not financial_ok:
            block('order.financial_mismatch', f'Order {order.order_number} totals do not reconcile with its items.')
        if decimal(order.discount) < 0:
            block('order.negative_discount', f'Order {order.order_number} has a negative discount.')

        expected = defaultdict(lambda: {'items': [], 'quantity': Decimal('0')})
        for item in items:
            if decimal(item.quantity) <= 0:
                block('order.non_positive_quantity', f'Order item {item.pk} has non-positive quantity.')
                continue
            if order.location_id:
                expected[(item.product_id, order.location_id)]['items'].append(item)
                expected[(item.product_id, order.location_id)]['quantity'] += decimal(item.quantity)

        actual = defaultdict(list)
        for movement in order_movements:
            actual[(movement.product_id, movement.location_id)].append(movement)
            if movement.movement_type != 'storefront_order':
                block('movement.unexpected_type', f'Movement {movement.pk} has type {movement.movement_type!r}, not storefront_order.')
            if decimal(movement.quantity) >= 0:
                block('movement.non_deduction', f'Movement {movement.pk} is not a stock deduction.')
            if decimal(movement.after_quantity) != decimal(movement.before_quantity) + decimal(movement.quantity):
                block('movement.arithmetic', f'Movement {movement.pk} before/after quantities do not reconcile.')
            if user and movement.created_by_id != user.pk:
                warn('movement.creator_mismatch', f'Movement {movement.pk} was created by user {movement.created_by_id}, not the audited customer user {user.pk}.')

        if variant_movements:
            block(
                'movement.reason_variant',
                f'Order {order.order_number} has {len(variant_movements)} movement(s) with a related but non-exact reason; manual review is required.',
            )

        for key, expected_group in expected.items():
            product_id, location_id = key
            movements = actual.get(key, [])
            expected_quantity = expected_group['quantity']
            actual_quantity = sum(decimal(movement.quantity) for movement in movements)
            if len(movements) != len(expected_group['items']):
                block(
                    'movement.count_mismatch',
                    f'Order {order.order_number}, product {product_id}, location {location_id}: '
                    f'{len(movements)} movement(s) for {len(expected_group["items"])} item(s).',
                )
            if not same_money(actual_quantity, -expected_quantity):
                block(
                    'movement.quantity_mismatch',
                    f'Order {order.order_number}, product {product_id}, location {location_id}: '
                    f'movement total {actual_quantity} does not equal -{expected_quantity}.',
                )
            balance_rows = list(InventoryBalance.objects.filter(product_id=product_id, location_id=location_id))
            if len(balance_rows) != 1:
                block(
                    'balance.missing_or_duplicate',
                    f'Product {product_id}, location {location_id}: expected exactly one inventory balance, found {len(balance_rows)}.',
                )
                continue
            balance = balance_rows[0]
            if decimal(balance.quantity) < 0:
                block('balance.negative', f'Product {product_id}, location {location_id}: balance is negative.')
            product = expected_group['items'][0].product
            if order.location and order.location.is_default and not same_money(product.stock, balance.quantity):
                block(
                    'stock.default_mismatch',
                    f'Product {product_id}: Product.stock {product.stock} does not match default-location balance {balance.quantity}.',
                )
            aggregate = restoration.setdefault((product_id, location_id), {
                'product_id': product_id,
                'product_name': product.name,
                'location_id': location_id,
                'location_code': order.location.code if order.location else None,
                'location_is_default': bool(order.location and order.location.is_default),
                'quantity_to_restore': Decimal('0'),
                'movement_ids': [],
                'order_ids': [],
            })
            aggregate['quantity_to_restore'] += expected_quantity
            aggregate['movement_ids'].extend(movement.pk for movement in movements)
            if order.pk not in aggregate['order_ids']:
                aggregate['order_ids'].append(order.pk)

        for key, movements in actual.items():
            if key not in expected:
                block(
                    'movement.unrelated',
                    f'Order {order.order_number} has movement(s) for product {key[0]}, location {key[1]} without a matching order item.',
                )

        orders_payload.append({
            **_order_snapshot(order),
            'items': [_item_snapshot(item) for item in items],
            'movements': [_movement_snapshot(movement) for movement in order_movements],
            'variant_movements': [_movement_snapshot(movement) for movement in variant_movements],
            'financial': {
                'expected_subtotal': money_text(expected_subtotal),
                'expected_tax': money_text(expected_tax),
                'expected_total': money_text(expected_total),
                'ok': financial_ok,
            },
        })

    restoration_plan = []
    for key, aggregate in sorted(restoration.items()):
        product_id, location_id = key
        balance = InventoryBalance.objects.filter(product_id=product_id, location_id=location_id).first()
        product = balance.product if balance else None
        if balance:
            aggregate['balance_id'] = balance.pk
            aggregate['balance_current'] = money_text(balance.quantity)
            aggregate['balance_expected_after'] = money_text(decimal(balance.quantity) + aggregate['quantity_to_restore'])
        else:
            aggregate['balance_id'] = None
            aggregate['balance_current'] = None
            aggregate['balance_expected_after'] = None
        if aggregate['location_is_default'] and product:
            aggregate['product_stock_current'] = money_text(product.stock)
            aggregate['product_stock_expected_after'] = money_text(
                decimal(product.stock) + aggregate['quantity_to_restore']
            )
        else:
            aggregate['product_stock_current'] = None
            aggregate['product_stock_expected_after'] = None
        aggregate['quantity_to_restore'] = money_text(aggregate['quantity_to_restore'])
        aggregate['safe'] = bool(
            balance
            and aggregate['balance_expected_after'] is not None
            and not any(item['code'].startswith(('balance.', 'movement.', 'stock.')) for item in blocking)
        )
        restoration_plan.append(aggregate)

    sales_payload = [_sale_snapshot(sale) for sale in customer_sales]
    for sale in sales_payload:
        for issue in sale['financial_issues']:
            block('sale.financial_mismatch', issue)
        for record in sale['returns']:
            block('returns.present', f'Return {record["id"]} references sale {sale["invoice_number"]}; cleanup would orphan return history.')
        for payment in sale['payments']:
            block('payments.present', f'Payment {payment["id"]} references sale {sale["invoice_number"]}; cleanup would orphan payment history.')

    reference_entity_ids = {
        'Customer': [str(customer.pk)],
        'Order': [str(order.pk) for order in selected_orders],
        'Sale': [str(sale.pk) for sale in customer_sales],
    }
    entity_query = Q()
    for entity, ids in reference_entity_ids.items():
        if ids:
            entity_query |= Q(entity=entity, entity_id__in=ids)
    audit_logs = []
    seen_log_ids = set()
    if entity_query:
        for log in AuditLog.objects.filter(entity_query).select_related('user').order_by('pk'):
            if log.pk not in seen_log_ids:
                seen_log_ids.add(log.pk)
                audit_logs.append(_audit_log_snapshot(log, 'entity_reference'))
    detail_tokens = {order.order_number for order in selected_orders}
    detail_tokens.update(sale.invoice_number for sale in customer_sales)
    if detail_tokens:
        for log in AuditLog.objects.select_related('user').order_by('pk').iterator():
            if log.pk in seen_log_ids:
                continue
            detail_text = json.dumps(log.detail, default=str)
            if any(token in detail_text for token in detail_tokens):
                seen_log_ids.add(log.pk)
                audit_logs.append(_audit_log_snapshot(log, 'detail_reference'))
    if audit_logs:
        block(
            'audit_logs.references',
            f'{len(audit_logs)} audit log(s) reference the audited customer, order, or sale; cleanup would leave dangling audit history.',
        )
    user_activity_logs = []
    if user:
        user_activity_logs = list(AuditLog.objects.filter(user=user).exclude(pk__in=seen_log_ids)
                                  .select_related('user').order_by('pk'))
        if user_activity_logs:
            warn(
                'user.activity_logs',
                f'{len(user_activity_logs)} additional audit log(s) were created by the retained login user; they are not deleted.',
            )

    if restoration_plan:
        warn(
            'cleanup.tooling_gap',
            'cleanup_qa_records does not restore stock or delete StockMovement rows. '
            'Use cleanup_qa_reconcile with the approved reconciliation plan, or apply the '
            'plan separately before cutover.',
        )

    cleanup_plan = {
        'customer_ids': [customer.pk],
        'order_ids': [order.pk for order in selected_orders],
        'order_item_ids': [item.pk for order in selected_orders for item in order.items.all()],
        'address_ids': [address.pk for address in addresses],
        'stock_movement_ids': [movement.pk for movement in all_movements],
        'inventory_restoration': restoration_plan,
        'sales_to_delete': [],
        'user_to_delete': None,
        'audit_log_ids_to_retain': [log['id'] for log in audit_logs],
    }

    safe_to_delete = not blocking
    return {
        'command': 'audit_qa_records',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'read_only': True,
        'criteria': {
            'customer_username': (customer_username or '').strip() or None,
            'order_ids': requested_order_ids,
        },
        'customer': {
            'id': customer.pk,
            'name': customer.name,
            'mobile': customer.mobile,
            'email': customer.email,
            'loyalty_points': customer.loyalty_points,
            'user_id': customer.user_id,
        },
        'user': user_snapshot,
        'orders': orders_payload,
        'other_customer_orders': [{
            'id': order.pk,
            'order_number': order.order_number,
            'status': order.status,
            'total': money_text(order.total),
        } for order in extra_orders],
        'addresses': [{
            'id': address.pk,
            'label': address.label,
            'line1': address.line1,
            'city': address.city,
            'postal_code': address.postal_code,
            'is_default': address.is_default,
        } for address in addresses],
        'sales': sales_payload,
        'payments': [payment for sale in sales_payload for payment in sale['payments']],
        'returns': [record for sale in sales_payload for record in sale['returns']],
        'audit_logs': audit_logs,
        'user_activity_audit_logs': [_audit_log_snapshot(log, 'user_activity') for log in user_activity_logs],
        'idempotency': {
            'order_keys': order_keys,
            'sale_collisions': [{
                'id': sale.pk,
                'invoice_number': sale.invoice_number,
                'idempotency_key': sale.idempotency_key,
            } for sale in sale_key_collisions],
            'transfer_collisions': [{
                'id': transfer.pk,
                'reference': transfer.reference,
                'idempotency_key': transfer.idempotency_key,
            } for transfer in transfer_key_collisions],
            'released_keys': [key for key in order_keys if key],
        },
        'global_integrity': global_integrity,
        'cleanup': {
            'safe_to_delete': safe_to_delete,
            'requires_operator_reconciliation': bool(restoration_plan or warnings or blocking),
            'safe_to_run_cleanup_command_alone': bool(safe_to_delete and not restoration_plan),
            'blocking_risks': blocking,
            'warnings': warnings,
            'plan': cleanup_plan,
            'tooling_note': (
                'cleanup_qa_records does not restore inventory or remove StockMovement rows; '
                'use cleanup_qa_reconcile with the approved reconciliation plan.'
            ),
        },
    }
