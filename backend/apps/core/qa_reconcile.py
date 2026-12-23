"""Atomic, explicitly approved QA cleanup and stock reconciliation.

This module is deliberately separate from ``qa_audit`` (read-only) and
``cleanup_qa_records`` (legacy cleanup that does not restore stock).  It takes a
passing audit plus operator-supplied expectations, verifies every quantity and
dependency again under a database transaction, restores stock/balances, removes
only the approved QA records, and rolls back completely on any mismatch.
"""

import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.management.base import CommandError
from django.db import connections, transaction
from django.db.models import Q

from .location_integrity import diagnostic_report
from .migration_tools import backup_sqlite, timestamp
from .models import (
    AuditLog,
    Customer,
    CustomerAddress,
    HeldSale,
    InventoryBalance,
    Location,
    Order,
    OrderItem,
    Product,
    Purchase,
    Return,
    Sale,
    StockMovement,
    StockTransfer,
)
from .qa_audit import build_audit, decimal

EXPECT_FORMAT = (
    'product_id,location_id,balance_before,balance_after,'
    'product_stock_before,product_stock_after,movement_ids'
)


class ReconcileError(CommandError):
    """Raised when reconciliation cannot be proven safe."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _decimal(value, field):
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError, TypeError):
        raise ReconcileError(f'{field} must be a decimal value, got {value!r}.')
    if not result.is_finite():
        raise ReconcileError(f'{field} must be a finite decimal value, got {value!r}.')
    return result


def _positive_int(value, field):
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ReconcileError(f'{field} must be an integer, got {value!r}.')
    if result <= 0:
        raise ReconcileError(f'{field} must be positive, got {result}.')
    return result


def parse_expectations(raw_specs):
    """Parse repeatable ``--expect`` values into validated expectation dicts."""
    if not raw_specs:
        raise ReconcileError(
            f'At least one --expect value is required. Format: {EXPECT_FORMAT}.'
        )
    specs = []
    keys = set()
    movement_owner = {}
    for index, raw in enumerate(raw_specs, start=1):
        parts = [part.strip() for part in str(raw).split(',')]
        if len(parts) != 7:
            raise ReconcileError(
                f'--expect #{index} has {len(parts)} field(s); expected 7. Format: {EXPECT_FORMAT}.'
            )
        product_id = _positive_int(parts[0], f'--expect #{index} product_id')
        location_id = _positive_int(parts[1], f'--expect #{index} location_id')
        balance_before = _decimal(parts[2], f'--expect #{index} balance_before')
        balance_after = _decimal(parts[3], f'--expect #{index} balance_after')
        stock_before = _decimal(parts[4], f'--expect #{index} product_stock_before')
        stock_after = _decimal(parts[5], f'--expect #{index} product_stock_after')
        movement_ids = []
        for token in parts[6].replace('|', ',').split(','):
            token = token.strip()
            if token:
                movement_ids.append(_positive_int(token, f'--expect #{index} movement_id'))
        if not movement_ids:
            raise ReconcileError(f'--expect #{index} must include at least one movement id.')
        if len(set(movement_ids)) != len(movement_ids):
            raise ReconcileError(f'--expect #{index} repeats a movement id.')
        key = (product_id, location_id)
        if key in keys:
            raise ReconcileError(
                f'--expect contains duplicate product/location pair {product_id}/{location_id}.'
            )
        keys.add(key)
        for movement_id in movement_ids:
            if movement_id in movement_owner:
                raise ReconcileError(
                    f'Movement id {movement_id} appears in more than one --expect value.'
                )
            movement_owner[movement_id] = key
        specs.append({
            'product_id': product_id,
            'location_id': location_id,
            'balance_before': str(balance_before),
            'balance_after': str(balance_after),
            'product_stock_before': str(stock_before),
            'product_stock_after': str(stock_after),
            'movement_ids': movement_ids,
        })
    return specs


def _movement_ids(specs):
    return {movement_id for spec in specs for movement_id in spec['movement_ids']}


def _audit_refusal(audit):
    cleanup = audit['cleanup']
    if not cleanup['safe_to_delete']:
        details = '; '.join(
            f'[{item["code"]}] {item["message"]}' for item in cleanup['blocking_risks']
        )
        raise ReconcileError('Refusing reconciliation: audit gate failed. ' + details)
    if audit.get('other_customer_orders'):
        numbers = ', '.join(
            f'{order["order_number"]} (id {order["id"]})'
            for order in audit['other_customer_orders']
        )
        raise ReconcileError(
            'Refusing reconciliation: the customer has orders outside the supplied set: '
            f'{numbers}. Supply every order explicitly.'
        )
    if any(item['code'] == 'orders.incomplete_selection' for item in cleanup['blocking_risks']):
        raise ReconcileError('Refusing reconciliation: the selected order set is incomplete.')


def _check_unsupported_relationships(customer, orders, movement_ids):
    """Refuse relationships this command is not allowed to delete or rewrite."""
    customer_sales = Sale.objects.filter(customer=customer)
    if customer_sales.exists():
        raise ReconcileError(
            'Refusing reconciliation: sale/payment/return history references this customer.'
        )
    if HeldSale.objects.filter(customer=customer).exists():
        raise ReconcileError('Refusing reconciliation: held-sale records reference this customer.')

    order_keys = [order.idempotency_key for order in orders if order.idempotency_key]
    collisions = list(Sale.objects.filter(idempotency_key__in=order_keys).values_list('invoice_number', flat=True))
    if collisions:
        raise ReconcileError(
            'Refusing reconciliation: order idempotency key(s) collide with sale(s): '
            + ', '.join(sorted(collisions)) + '.'
        )
    transfer_collisions = list(
        StockTransfer.objects.filter(idempotency_key__in=order_keys).values_list('reference', flat=True)
    )
    if transfer_collisions:
        raise ReconcileError(
            'Refusing reconciliation: order idempotency key(s) collide with transfer(s): '
            + ', '.join(sorted(transfer_collisions)) + '.'
        )

    reference_ids = {
        'Customer': [customer.pk],
        'Order': [order.pk for order in orders],
        'OrderItem': [
            item_id for item_id in OrderItem.objects.filter(order_id__in=[o.pk for o in orders])
            .values_list('pk', flat=True)
        ],
        'StockMovement': sorted(movement_ids),
    }
    query = Q()
    for entity, ids in reference_ids.items():
        if ids:
            query |= Q(entity=entity, entity_id__in=[str(value) for value in ids])
    if query:
        references = list(AuditLog.objects.filter(query).values_list('pk', 'entity', 'entity_id'))
        if references:
            raise ReconcileError(
                'Refusing reconciliation: audit log(s) reference records this command would delete: '
                + ', '.join(f'#{pk} {entity}#{entity_id}' for pk, entity, entity_id in references)
                + '.'
            )


def _user_reference_counts(user, movement_ids):
    return {
        'sales_as_cashier': Sale.objects.filter(cashier=user).count(),
        'purchases_created': Purchase.objects.filter(created_by=user).count(),
        'returns_created': Return.objects.filter(created_by=user).count(),
        'stock_movements_created': StockMovement.objects.filter(created_by=user)
        .exclude(pk__in=movement_ids).count(),
        'audit_logs_created': AuditLog.objects.filter(user=user).count(),
        'held_sales_created': HeldSale.objects.filter(cashier=user).count(),
        'stock_transfers_created': StockTransfer.objects.filter(created_by=user).count(),
    }


def _validate_user_action(customer, movement_ids, delete_user, confirm_delete_user):
    user = customer.user
    if delete_user:
        if not confirm_delete_user:
            raise ReconcileError(
                'Refusing user deletion: --delete-user also requires --confirm-delete-user.'
            )
        if user is None:
            raise ReconcileError('Refusing user deletion: the customer has no linked login user.')
        if user.is_staff or user.is_superuser:
            raise ReconcileError(
                f'Refusing user deletion: {user.username!r} is staff/superuser.'
            )
        references = _user_reference_counts(user, movement_ids)
        active = {key: count for key, count in references.items() if count}
        if active:
            raise ReconcileError(
                'Refusing user deletion: the login still owns records: '
                + ', '.join(f'{key}={value}' for key, value in sorted(active.items()))
                + '. Retain the user or review those records separately.'
            )
        return {'action': 'delete', 'id': user.pk, 'username': user.username,
                'references': references}
    if user is None:
        return {'action': 'none', 'id': None, 'username': None, 'references': {}}
    return {
        'action': 'retain',
        'id': user.pk,
        'username': user.username,
        'references': _user_reference_counts(user, movement_ids),
    }


def _validate_expectation(spec, expected_quantity, order_numbers, lock=False):
    product_id = spec['product_id']
    location_id = spec['location_id']
    movement_ids = spec['movement_ids']
    balance_before = _decimal(spec['balance_before'], 'balance_before')
    balance_after = _decimal(spec['balance_after'], 'balance_after')
    stock_before = _decimal(spec['product_stock_before'], 'product_stock_before')
    stock_after = _decimal(spec['product_stock_after'], 'product_stock_after')
    restore = balance_after - balance_before

    if restore <= 0:
        raise ReconcileError(
            f'Product {product_id}, location {location_id}: balance_after must exceed balance_before.'
        )
    if restore != expected_quantity:
        raise ReconcileError(
            f'Product {product_id}, location {location_id}: expected restore {restore} does not '
            f'match order-item quantity {expected_quantity}.'
        )

    balance_qs = InventoryBalance.objects.all()
    product_qs = Product.objects.all()
    location_qs = Location.objects.all()
    movement_qs = StockMovement.objects.all()
    if lock:
        balance_qs = balance_qs.select_for_update()
        product_qs = product_qs.select_for_update()
        location_qs = location_qs.select_for_update()
        movement_qs = movement_qs.select_for_update()

    balances = list(balance_qs.filter(product_id=product_id, location_id=location_id))
    if len(balances) != 1:
        raise ReconcileError(
            f'Product {product_id}, location {location_id}: expected exactly one inventory '
            f'balance, found {len(balances)}.'
        )
    balance = balances[0]
    if decimal(balance.quantity) != balance_before:
        raise ReconcileError(
            f'Stale stock refusal: product {product_id}, location {location_id} balance is '
            f'{balance.quantity}, expected exactly {balance_before}.'
        )
    if balance_after != balance_before + restore:
        raise ReconcileError('Internal expectation error: balance_after does not equal before + restore.')

    product = product_qs.filter(pk=product_id).first()
    if product is None:
        raise ReconcileError(f'Product {product_id} does not exist.')
    location = location_qs.filter(pk=location_id).first()
    if location is None:
        raise ReconcileError(f'Location {location_id} does not exist.')
    if not location.active:
        raise ReconcileError(f'Location {location_id} is inactive.')

    if location.is_default:
        if decimal(product.stock) != stock_before:
            raise ReconcileError(
                f'Stale stock refusal: product {product_id} Product.stock is {product.stock}, '
                f'expected exactly {stock_before}.'
            )
        if stock_after != stock_before + restore:
            raise ReconcileError(
                f'Product {product_id}: expected Product.stock after {stock_after} does not equal '
                f'{stock_before} + {restore}.'
            )
        if stock_after != balance_after:
            raise ReconcileError(
                f'Product {product_id}: default-location Product.stock after {stock_after} must '
                f'equal balance after {balance_after}.'
            )
    else:
        if stock_before != stock_after:
            raise ReconcileError(
                f'Product {product_id}: non-default location {location_id} must not change '
                'Product.stock, so product_stock_before must equal product_stock_after.'
            )
        if decimal(product.stock) != stock_before:
            raise ReconcileError(
                f'Stale stock refusal: product {product_id} Product.stock is {product.stock}, '
                f'expected exactly {stock_before}.'
            )

    movements = list(movement_qs.filter(pk__in=movement_ids).select_related('product', 'location').order_by('pk'))
    if len(movements) != len(movement_ids):
        missing = sorted(set(movement_ids) - {movement.pk for movement in movements})
        raise ReconcileError(f'Movement id(s) not found: {", ".join(str(value) for value in missing)}.')
    for movement in movements:
        if movement.product_id != product_id or movement.location_id != location_id:
            raise ReconcileError(
                f'Movement {movement.pk} belongs to product {movement.product_id}/location '
                f'{movement.location_id}, not {product_id}/{location_id}.'
            )
        if movement.reason not in order_numbers:
            raise ReconcileError(
                f'Movement {movement.pk} reason {movement.reason!r} is not an approved order number.'
            )
        if movement.movement_type != 'storefront_order':
            raise ReconcileError(
                f'Movement {movement.pk} type is {movement.movement_type!r}, not storefront_order.'
            )
        if decimal(movement.quantity) >= 0:
            raise ReconcileError(f'Movement {movement.pk} is not a stock deduction.')
        if decimal(movement.after_quantity) != decimal(movement.before_quantity) + decimal(movement.quantity):
            raise ReconcileError(
                f'Movement {movement.pk} before/after quantities do not reconcile.'
            )

    if decimal(movements[0].before_quantity) != balance_after:
        raise ReconcileError(
            f'Product {product_id}, location {location_id}: first movement before quantity '
            f'{movements[0].before_quantity} does not equal expected restored balance {balance_after}.'
        )
    if decimal(movements[-1].after_quantity) != balance_before:
        raise ReconcileError(
            f'Product {product_id}, location {location_id}: last movement after quantity '
            f'{movements[-1].after_quantity} does not equal current balance {balance_before}.'
        )
    for previous, current in zip(movements, movements[1:]):
        if decimal(previous.after_quantity) != decimal(current.before_quantity):
            raise ReconcileError(
                f'Movement chain is broken between {previous.pk} and {current.pk}.'
            )
    movement_restore = sum(-decimal(movement.quantity) for movement in movements)
    if movement_restore != restore:
        raise ReconcileError(
            f'Product {product_id}, location {location_id}: movement total {movement_restore} '
            f'does not match expected restore {restore}.'
        )

    return {
        'balance': balance,
        'product': product,
        'location': location,
        'movements': movements,
    }


def _validate_plan_state(plan, lock=False):
    customer_qs = Customer.objects.select_related('user')
    order_qs = Order.objects.select_related('location')
    item_qs = OrderItem.objects.select_related('product')
    address_qs = CustomerAddress.objects.all()
    if lock:
        customer_qs = customer_qs.select_for_update()
        order_qs = order_qs.select_for_update()
        item_qs = item_qs.select_for_update()
        address_qs = address_qs.select_for_update()

    customer = customer_qs.filter(pk=plan['customer']['id']).first()
    if customer is None:
        raise ReconcileError('Customer no longer exists; rerun the audit.')
    if customer.mobile != plan['customer']['mobile']:
        raise ReconcileError('Customer mobile changed since the plan was built; rerun the audit.')

    order_ids = list(plan['deletions']['order_ids'])
    orders = list(order_qs.filter(pk__in=order_ids).order_by('pk'))
    if {order.pk for order in orders} != set(order_ids):
        raise ReconcileError('One or more approved orders no longer exist; rerun the audit.')
    current_order_ids = set(Order.objects.filter(customer=customer).values_list('pk', flat=True))
    if current_order_ids != set(order_ids):
        raise ReconcileError(
            'The customer order set changed after the audit; refusing partial cleanup.'
        )
    order_numbers = {order.order_number for order in orders}

    item_ids = list(plan['deletions']['order_item_ids'])
    items = list(item_qs.filter(pk__in=item_ids).order_by('pk'))
    if {item.pk for item in items} != set(item_ids):
        raise ReconcileError('One or more approved order items no longer exist; rerun the audit.')
    # Reconstruct product/location keys from the approved orders, not the items alone.
    group = defaultdict(lambda: Decimal('0'))
    for order in orders:
        for item in items:
            if item.order_id == order.pk:
                group[(item.product_id, order.location_id)] += decimal(item.quantity)
    if any(item.order_id not in order_ids for item in items):
        raise ReconcileError('An approved order item no longer belongs to an approved order.')
    expected_groups = {
        (item['product_id'], item['location_id']): Decimal(item['quantity'])
        for item in plan['derived_groups']
    }
    if {key: value for key, value in group.items()} != expected_groups:
        raise ReconcileError('Order item quantities changed since the plan was built; rerun the audit.')

    address_ids = list(plan['deletions']['address_ids'])
    addresses = list(address_qs.filter(pk__in=address_ids))
    if {address.pk for address in addresses} != set(address_ids):
        raise ReconcileError('Customer address set changed since the plan was built; rerun the audit.')

    movement_ids = set(plan['deletions']['stock_movement_ids'])
    actual_movement_ids = set(
        StockMovement.objects.filter(reason__in=order_numbers).values_list('pk', flat=True)
    )
    if actual_movement_ids != movement_ids:
        extra = sorted(actual_movement_ids - movement_ids)
        missing = sorted(movement_ids - actual_movement_ids)
        raise ReconcileError(
            'Stock movement set changed since the plan was built. '
            f'Unexpected={extra}; missing={missing}.'
        )

    _check_unsupported_relationships(customer, orders, movement_ids)

    expectations = []
    for spec in plan['expectations']:
        key = (spec['product_id'], spec['location_id'])
        if key not in group:
            raise ReconcileError(f'Expectation {key} no longer matches an order item.')
        expectations.append(
            _validate_expectation(spec, group[key], order_numbers, lock=lock)
        )

    user_action = _validate_user_action(
        customer,
        movement_ids,
        plan['user']['action'] == 'delete',
        plan['user'].get('confirmed', False),
    )
    if user_action['action'] != plan['user']['action']:
        raise ReconcileError('User action changed since the plan was built; rerun the audit.')

    return {
        'customer': customer,
        'orders': orders,
        'items': items,
        'addresses': addresses,
        'expectations': expectations,
        'user_action': user_action,
    }


def build_plan(customer_username, order_ids, movement_ids, expectation_specs,
               approval_reference=None, delete_user=False, confirm_delete_user=False,
               alias='default'):
    username = (customer_username or '').strip()
    if not username:
        raise ReconcileError('--customer-username is required and must be exact.')
    order_ids = [int(value) for value in (order_ids or [])]
    if not order_ids:
        raise ReconcileError('At least one explicit --order-id is required.')
    if len(set(order_ids)) != len(order_ids):
        raise ReconcileError('Refusing reconciliation: duplicate --order-id values were supplied.')
    movement_ids = [int(value) for value in (movement_ids or [])]
    if not movement_ids:
        raise ReconcileError('At least one explicit --movement-id is required.')
    if len(set(movement_ids)) != len(movement_ids):
        raise ReconcileError('Refusing reconciliation: duplicate --movement-id values were supplied.')

    specs = parse_expectations(expectation_specs)
    expected_movement_ids = _movement_ids(specs)
    if set(movement_ids) != expected_movement_ids:
        missing = sorted(expected_movement_ids - set(movement_ids))
        extra = sorted(set(movement_ids) - expected_movement_ids)
        raise ReconcileError(
            '--movement-id must exactly match the movement ids in --expect. '
            f'Missing={missing}; extra={extra}.'
        )

    audit = build_audit(username, sorted(order_ids), alias=alias)
    _audit_refusal(audit)
    audited_order_ids = sorted(audit['cleanup']['plan']['order_ids'])
    if audited_order_ids != sorted(order_ids):
        raise ReconcileError(
            'Refusing reconciliation: the audit did not cover exactly the supplied order ids.'
        )

    customer = Customer.objects.select_related('user').get(pk=audit['customer']['id'])
    orders = list(
        Order.objects.select_related('location').filter(pk__in=order_ids).order_by('pk')
    )
    order_numbers = {order.order_number for order in orders}
    if len(orders) != len(order_ids):
        raise ReconcileError('Refusing reconciliation: one or more orders were not found.')

    derived = defaultdict(lambda: Decimal('0'))
    items = []
    for order in orders:
        if order.location_id is None:
            raise ReconcileError(f'Order {order.order_number} has no inventory location.')
        for item in order.items.select_related('product').order_by('pk'):
            items.append(item)
            derived[(item.product_id, order.location_id)] += decimal(item.quantity)

    spec_keys = {(spec['product_id'], spec['location_id']) for spec in specs}
    if spec_keys != set(derived):
        missing = sorted(set(derived) - spec_keys)
        extra = sorted(spec_keys - set(derived))
        raise ReconcileError(
            '--expect must cover every audited product/location group exactly once. '
            f'Missing={missing}; extra={extra}.'
        )

    _check_unsupported_relationships(customer, orders, set(movement_ids))

    expectations = []
    for spec in specs:
        key = (spec['product_id'], spec['location_id'])
        _validate_expectation(spec, derived[key], order_numbers, lock=False)
        expectations.append(spec)

    user = _validate_user_action(customer, set(movement_ids), delete_user, confirm_delete_user)

    global_report = diagnostic_report(alias)
    plan = {
        'command': 'cleanup_qa_reconcile',
        'generated_at': _now(),
        'status': 'validated',
        'read_only': True,
        'approval': {
            'reference': (approval_reference or '').strip() or None,
            'reconciliation_confirmed': bool(approval_reference),
        },
        'criteria': {
            'customer_username': username,
            'order_ids': sorted(order_ids),
            'movement_ids': sorted(movement_ids),
            'expectations': specs,
        },
        'customer': {
            'id': customer.pk,
            'name': customer.name,
            'mobile': customer.mobile,
            'email': customer.email,
            'loyalty_points': customer.loyalty_points,
            'user_id': customer.user_id,
        },
        'user': {
            **user,
            'confirmed': bool(confirm_delete_user),
            'default_policy': 'retain',
        },
        'orders': [{
            'id': order.pk,
            'order_number': order.order_number,
            'status': order.status,
            'location_id': order.location_id,
            'location_code': order.location.code if order.location else None,
            'idempotency_key': order.idempotency_key,
            'total': str(order.total),
        } for order in orders],
        'order_items': [{
            'id': item.pk,
            'order_id': item.order_id,
            'product_id': item.product_id,
            'product_name': item.product.name,
            'quantity': str(item.quantity),
            'location_id': next(order.location_id for order in orders if order.pk == item.order_id),
        } for item in items],
        'derived_groups': [{
            'product_id': product_id,
            'location_id': location_id,
            'quantity': str(quantity),
        } for (product_id, location_id), quantity in sorted(derived.items())],
        'expectations': expectations,
        'deletions': {
            'customer_ids': [customer.pk],
            'order_ids': sorted(order_ids),
            'order_item_ids': sorted(item.pk for item in items),
            'address_ids': sorted(
                CustomerAddress.objects.filter(customer=customer).values_list('pk', flat=True)
            ),
            'stock_movement_ids': sorted(movement_ids),
            'idempotency_keys': sorted(order.idempotency_key for order in orders),
            'sales_to_delete': [],
            'payments_to_delete': [],
            'returns_to_delete': [],
            'audit_logs_to_delete': [],
            'user_ids_to_delete': [user['id']] if user['action'] == 'delete' else [],
        },
        'retained': {
            'user_ids': [user['id']] if user['action'] == 'retain' else [],
            'note': (
                'Sales, payments, returns, idempotency collisions, audit logs, and related '
                'records are never deleted silently; unsupported relationships abort the run.'
            ),
        },
        'audit': {
            'safe_to_delete': audit['cleanup']['safe_to_delete'],
            'blocking_risks': audit['cleanup']['blocking_risks'],
            'warnings': audit['cleanup']['warnings'],
            'global_integrity': audit['global_integrity'],
        },
        'baseline_global_integrity': audit['global_integrity'],
        'planned_actions': [
            'verify audit gate and complete order set',
            'verify every expectation and movement chain',
            'verify backup and checksum',
            f'restore balances/products: {len(expectations)} group(s)',
            f'delete stock movements: {sorted(movement_ids)}',
            f'delete order items/orders: {sorted(item.pk for item in items)} / {sorted(order_ids)}',
            'delete customer addresses and customer',
            'retain login user' if user['action'] == 'retain' else f'delete login user {user["id"]}',
            'verify post-write balances, product stock, and global integrity',
        ],
    }

    # Re-run the state validation so the plan is only emitted when it is executable.
    _validate_plan_state(plan, lock=False)
    return plan


def _counts(global_report):
    return {
        'ok': bool(global_report.get('ok')),
        'default_locations': len(global_report.get('default_locations') or []),
        'missing_balances': len(global_report.get('missing_balances') or []),
        'mismatches': len(global_report.get('mismatches') or []),
        'duplicate_balances': len(global_report.get('duplicate_balances') or []),
        'negative_values': len(global_report.get('negative_values') or []),
    }


def _verify_global_integrity(plan):
    post = diagnostic_report('default')
    baseline = plan['baseline_global_integrity']
    base_counts = {key: baseline['counts'][key] for key in baseline['counts']}
    post_counts = _counts(post)
    regressions = {
        key: (base_counts[key], post_counts[key])
        for key in base_counts
        if key != 'ok' and post_counts[key] > base_counts[key]
    }
    if regressions:
        raise ReconcileError(
            'Post-write global integrity regressed: '
            + ', '.join(f'{key} {before}->{after}' for key, (before, after) in regressions.items())
            + '.'
        )
    if baseline['ok'] and not post_counts['ok']:
        raise ReconcileError(
            'Post-write global integrity is not ok: '
            + '; '.join(post.get('blocking_errors') or [])
        )
    return post, post_counts


def _verify_applied_state(plan):
    errors = []
    order_ids = plan['deletions']['order_ids']
    if Order.objects.filter(pk__in=order_ids).exists():
        errors.append('approved orders still exist')
    if OrderItem.objects.filter(order_id__in=order_ids).exists():
        errors.append('approved order items still exist')
    if OrderItem.objects.filter(pk__in=plan['deletions']['order_item_ids']).exists():
        errors.append('approved order item ids still exist')
    if Customer.objects.filter(pk__in=plan['deletions']['customer_ids']).exists():
        errors.append('approved customer still exists')
    if CustomerAddress.objects.filter(pk__in=plan['deletions']['address_ids']).exists():
        errors.append('approved customer addresses still exist')
    if StockMovement.objects.filter(pk__in=plan['deletions']['stock_movement_ids']).exists():
        errors.append('approved stock movements still exist')

    for expectation in plan['expectations']:
        product_id = expectation['product_id']
        location_id = expectation['location_id']
        balance = InventoryBalance.objects.filter(product_id=product_id, location_id=location_id).first()
        if balance is None:
            errors.append(f'balance {product_id}/{location_id} is missing')
            continue
        if decimal(balance.quantity) != _decimal(expectation['balance_after'], 'balance_after'):
            errors.append(
                f'balance {product_id}/{location_id} is {balance.quantity}, '
                f'expected {expectation["balance_after"]}'
            )
        product = Product.objects.filter(pk=product_id).first()
        if product is None:
            errors.append(f'product {product_id} is missing')
            continue
        if decimal(product.stock) != _decimal(
            expectation['product_stock_after'], 'product_stock_after'
        ):
            errors.append(
                f'product {product_id} stock is {product.stock}, '
                f'expected {expectation["product_stock_after"]}'
            )

    if plan['user']['action'] == 'delete':
        if User.objects.filter(pk__in=plan['deletions']['user_ids_to_delete']).exists():
            errors.append('login user still exists after explicit deletion')
    elif plan['user']['id'] is not None:
        if not User.objects.filter(pk=plan['user']['id']).exists():
            errors.append('retained login user is missing')

    if errors:
        raise ReconcileError('Post-write verification failed: ' + '; '.join(errors) + '.')

    post_global, post_counts = _verify_global_integrity(plan)
    return post_global, post_counts


def _database_name():
    return str(connections['default'].settings_dict.get('NAME') or '')


def create_verified_backup(backup_dir, run_id):
    """Create and verify a backup before any write.

    File-backed SQLite uses the online backup API.  The in-memory SQLite database
    used by the test runner is dumped logically and replayed into a fresh SQLite
    connection for an integrity check.
    """
    directory = Path(backup_dir).expanduser().resolve() / run_id
    directory.mkdir(parents=True, exist_ok=False)
    name = _database_name()
    if name.startswith('file:') and 'mode=memory' in name:
        dump = '\n'.join(connections['default'].connection.iterdump())
        destination = directory / 'qa-reconcile-testdb.sql'
        destination.write_text(dump, encoding='utf-8')
        verifier = sqlite3.connect(':memory:')
        try:
            verifier.executescript(dump)
            integrity = verifier.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            verifier.close()
        kind = 'sql-dump'
    else:
        source = Path(name).expanduser().resolve()
        if not source.is_file():
            raise ReconcileError(f'SQLite database file not found for backup: {source}')
        destination, checksum, digest = backup_sqlite(source, directory)
        actual = hashlib.sha256(destination.read_bytes()).hexdigest()
        if actual != digest:
            raise ReconcileError('Backup checksum verification failed; no write was attempted.')
        verifier = sqlite3.connect(destination)
        try:
            integrity = verifier.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            verifier.close()
        kind = 'sqlite-backup'
    if integrity != 'ok':
        raise ReconcileError(f'Backup integrity_check failed: {integrity}')

    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    checksum = destination.with_suffix(destination.suffix + '.sha256')
    checksum.write_text(f'{digest}  {destination.name}\n', encoding='utf-8')
    os.chmod(destination, 0o444)
    os.chmod(checksum, 0o444)
    return {
        'kind': kind,
        'path': str(destination),
        'checksum_path': str(checksum),
        'sha256': digest,
        'integrity_check': integrity,
        'verified': True,
    }


def write_immutable_report(report_dir, prefix, payload):
    directory = Path(report_dir).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'{prefix}-{timestamp()}-{uuid4().hex[:8]}.json'
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o444)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, default=str)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    checksum = path.with_suffix(path.suffix + '.sha256')
    checksum.write_text(f'{digest}  {path.name}\n', encoding='utf-8')
    os.chmod(checksum, 0o444)
    return {
        'path': str(path),
        'checksum_path': str(checksum),
        'sha256': digest,
        'immutable_mode': oct(path.stat().st_mode & 0o777),
    }


def _delete(queryset):
    total, detail = queryset.delete()
    return {'count': total, 'detail': detail}


def apply_plan(plan, backup_dir, report_dir):
    run_id = f'{timestamp()}-{uuid4().hex[:8]}'
    backup = create_verified_backup(backup_dir, run_id)
    plan = {**plan, 'read_only': False, 'status': 'approval_pending', 'backup': backup}
    plan_report = write_immutable_report(report_dir, 'qa-reconcile-plan', plan)

    try:
        with transaction.atomic():
            locked = _validate_plan_state(plan, lock=True)

            restored = []
            for expectation, record in zip(plan['expectations'], locked['expectations']):
                balance = record['balance']
                balance.quantity = _decimal(expectation['balance_after'], 'balance_after')
                balance.save(update_fields=['quantity'])
                product = record['product']
                if record['location'].is_default:
                    product.stock = _decimal(
                        expectation['product_stock_after'], 'product_stock_after'
                    )
                    product.save(update_fields=['stock'])
                restored.append({
                    'balance_id': balance.pk,
                    'product_id': product.pk,
                    'product_name': product.name,
                    'location_id': record['location'].pk,
                    'location_code': record['location'].code,
                    'location_is_default': record['location'].is_default,
                    'balance_before': expectation['balance_before'],
                    'balance_after': expectation['balance_after'],
                    'product_stock_before': expectation['product_stock_before'],
                    'product_stock_after': expectation['product_stock_after'],
                    'movement_ids': expectation['movement_ids'],
                })

            deleted = {
                'stock_movements': _delete(
                    StockMovement.objects.filter(
                        pk__in=plan['deletions']['stock_movement_ids']
                    )
                ),
                'order_items': _delete(
                    OrderItem.objects.filter(pk__in=plan['deletions']['order_item_ids'])
                ),
                'orders': _delete(Order.objects.filter(pk__in=plan['deletions']['order_ids'])),
                'addresses': _delete(
                    CustomerAddress.objects.filter(pk__in=plan['deletions']['address_ids'])
                ),
                'customers': _delete(
                    Customer.objects.filter(pk__in=plan['deletions']['customer_ids'])
                ),
            }
            user_result = {
                'action': plan['user']['action'],
                'id': plan['user']['id'],
                'username': plan['user']['username'],
            }
            if plan['user']['action'] == 'delete':
                deleted['users'] = _delete(
                    User.objects.filter(pk__in=plan['deletions']['user_ids_to_delete'])
                )
            else:
                deleted['users'] = {'count': 0, 'detail': {}}

            post_global, post_counts = _verify_applied_state(plan)
            locked = None

        # Re-verify after commit; this is read-only and should be identical.
        post_global, post_counts = _verify_applied_state(plan)
        result = {
            'command': 'cleanup_qa_reconcile',
            'status': 'applied',
            'generated_at': _now(),
            'read_only': False,
            'approval': plan['approval'],
            'criteria': plan['criteria'],
            'customer': plan['customer'],
            'user': {**plan['user'], 'result': user_result},
            'orders': plan['orders'],
            'expectations': plan['expectations'],
            'planned_actions': plan['planned_actions'],
            'deletions': plan['deletions'],
            'restored': restored,
            'deleted': deleted,
            'retained': plan['retained'],
            'audit': plan['audit'],
            'backup': backup,
            'plan_report': plan_report,
            'post_write': {
                'global_integrity': post_global,
                'counts': post_counts,
            },
            'verification': {
                'orders_deleted': not Order.objects.filter(
                    pk__in=plan['deletions']['order_ids']
                ).exists(),
                'movements_deleted': not StockMovement.objects.filter(
                    pk__in=plan['deletions']['stock_movement_ids']
                ).exists(),
                'balances_restored': True,
                'product_stock_restored': True,
                'user_retained': user_result['action'] == 'retain',
                'login_user_preserved': user_result['action'] != 'delete',
            },
        }
    except Exception as exc:
        failure = {
            'command': 'cleanup_qa_reconcile',
            'status': 'rolled_back',
            'generated_at': _now(),
            'approval': plan['approval'],
            'criteria': plan['criteria'],
            'backup': backup,
            'plan_report': plan_report,
            'error': str(exc),
            'note': 'The database transaction was rolled back completely. No cleanup was committed.',
        }
        try:
            failure_report = write_immutable_report(report_dir, 'qa-reconcile-failure', failure)
            failure['failure_report'] = failure_report
        except Exception:
            pass
        raise ReconcileError(str(exc))

    result['result_report'] = write_immutable_report(report_dir, 'qa-reconcile-result', result)
    return result
