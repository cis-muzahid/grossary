from collections import defaultdict
from decimal import Decimal

from django.apps import apps
from django.db.models import Count


def _decimal(value):
    return Decimal(value or 0)


def diagnostic_report(alias='default'):
    Location = apps.get_model('core', 'Location')
    Product = apps.get_model('core', 'Product')
    Balance = apps.get_model('core', 'InventoryBalance')
    locations = list(Location.objects.using(alias).order_by('id'))
    defaults = [location for location in locations if location.is_default]
    active_defaults = [location for location in defaults if location.active]
    active_locations = [location for location in locations if location.active]
    effective = active_defaults[0] if active_defaults else (active_locations[0] if active_locations else None)
    products = list(Product.objects.using(alias).order_by('id'))
    balances = list(Balance.objects.using(alias).all())
    by_key = defaultdict(list)
    for balance in balances:
        by_key[(balance.product_id, balance.location_id)].append(balance)
    duplicate_rows = list(Balance.objects.using(alias).values('product_id', 'location_id').annotate(count=Count('id')).filter(count__gt=1))
    comparisons = []
    missing = []
    mismatches = []
    negatives = []
    for product in products:
        product_defaults = []
        if product.stock < 0:
            negatives.append({'product_id': product.pk, 'product_name': product.name, 'field': 'Product.stock', 'quantity': str(product.stock)})
        for location in defaults:
            rows = by_key[(product.pk, location.pk)]
            quantity = rows[0].quantity if len(rows) == 1 else None
            comparison = {'product_id': product.pk, 'product_name': product.name, 'location_id': location.pk, 'location_code': location.code, 'product_stock': str(product.stock), 'balance_quantity': str(quantity) if quantity is not None else None, 'missing': not rows, 'duplicate': len(rows) > 1, 'mismatch': quantity is not None and quantity != product.stock}
            product_defaults.append(comparison)
            if not rows:
                missing.append(comparison)
            if comparison['mismatch']:
                mismatches.append(comparison)
        comparisons.append({'product_id': product.pk, 'product_name': product.name, 'comparisons': product_defaults})
    for balance in balances:
        if balance.quantity < 0:
            negatives.append({'product_id': balance.product_id, 'location_id': balance.location_id, 'field': 'InventoryBalance.quantity', 'quantity': str(balance.quantity)})
    blocking = []
    if len(defaults) > 1:
        blocking.append(f'Multiple default locations are marked: {", ".join(location.code for location in defaults)}.')
    if not active_defaults and not effective:
        blocking.append('No active location is available as an effective default.')
    if missing:
        blocking.append(f'{len(missing)} product/default-location balance(s) are missing.')
    if mismatches:
        blocking.append(f'{len(mismatches)} Product.stock/default-location balance mismatch(es) detected.')
    if duplicate_rows:
        blocking.append(f'{len(duplicate_rows)} duplicate product/location balance key(s) detected.')
    if negatives:
        blocking.append(f'{len(negatives)} negative stock/balance value(s) detected.')
    return {'ok': not blocking, 'blocking_errors': blocking, 'locations': [{'id': x.pk, 'code': x.code, 'name': x.name, 'active': x.active, 'is_default': x.is_default} for x in locations], 'default_locations': [{'id': x.pk, 'code': x.code, 'name': x.name, 'active': x.active} for x in defaults], 'effective_default_location': {'id': effective.pk, 'code': effective.code, 'name': effective.name} if effective else None, 'product_comparisons': comparisons, 'missing_balances': missing, 'mismatches': mismatches, 'duplicate_balances': duplicate_rows, 'negative_values': negatives}
