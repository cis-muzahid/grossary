from django.db import migrations


def bootstrap_main_location(apps, schema_editor):
    Location = apps.get_model('core', 'Location')
    InventoryBalance = apps.get_model('core', 'InventoryBalance')
    Product = apps.get_model('core', 'Product')
    StockMovement = apps.get_model('core', 'StockMovement')
    Sale = apps.get_model('core', 'Sale')
    Purchase = apps.get_model('core', 'Purchase')
    Order = apps.get_model('core', 'Order')

    default_exists = Location.objects.filter(is_default=True).exists()
    location, created = Location.objects.get_or_create(
        code='MAIN',
        defaults={
            'name': 'Main Store',
            'active': True,
            'is_default': not default_exists,
        },
    )
    if not default_exists and not location.is_default:
        location.is_default = True
        location.save(update_fields=['is_default'])

    for product in Product.objects.all():
        InventoryBalance.objects.get_or_create(
            product_id=product.id,
            location_id=location.id,
            defaults={
                'quantity': product.stock,
                'reorder_level': product.reorder_level,
            },
        )

    StockMovement.objects.filter(location__isnull=True).update(location_id=location.id)
    Sale.objects.filter(location__isnull=True).update(location_id=location.id)
    Purchase.objects.filter(location__isnull=True).update(location_id=location.id)
    Order.objects.filter(location__isnull=True).update(location_id=location.id)


class Migration(migrations.Migration):
    dependencies = [('core', '0001_initial')]

    operations = [migrations.RunPython(bootstrap_main_location, migrations.RunPython.noop)]
