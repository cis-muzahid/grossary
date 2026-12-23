from decimal import Decimal
from django.db import connection
from .models import Location, InventoryBalance, StockMovement
def default_location():
    return Location.objects.filter(active=True,is_default=True).first() or Location.objects.filter(active=True).order_by('id').first()
def resolve_location(location_id=None):
    if location_id:
        return Location.objects.get(pk=location_id,active=True)
    location=default_location()
    if not location: raise ValueError('No active inventory location is configured.')
    return location
def balance_for(product,location):
    initial_quantity=product.stock if location.is_default else Decimal('0')
    queryset=InventoryBalance.objects
    if connection.in_atomic_block:
        queryset=queryset.select_for_update()
    balance,created=queryset.get_or_create(product=product,location=location,defaults={'quantity':initial_quantity,'reorder_level':product.reorder_level})
    return balance
def adjust_balance(product,location,change,reason,user,kind):
    balance=balance_for(product,location); before=balance.quantity; after=before+change
    balance.quantity=after; balance.save(update_fields=['quantity']);
    if location.is_default:
        product.stock=after; product.save(update_fields=['stock'])
    StockMovement.objects.create(product=product,location=location,movement_type=kind,quantity=change,before_quantity=before,after_quantity=after,reason=reason,created_by=user)
    return balance
