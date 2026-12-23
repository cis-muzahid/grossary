from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [('core', '0008_purchase_idempotency_key')]

    operations = [
        migrations.AddField(
            model_name='customeraddress',
            name='phone',
            field=models.CharField(blank=True, max_length=30),
        ),
        migrations.AddField(
            model_name='customeraddress',
            name='recipient_name',
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name='customeraddress',
            name='state',
            field=models.CharField(blank=True, max_length=80),
        ),
        migrations.AddConstraint(
            model_name='customeraddress',
            constraint=models.UniqueConstraint(
                condition=Q(is_default=True),
                fields=('customer', 'is_default'),
                name='one_default_customer_address',
            ),
        ),
    ]
