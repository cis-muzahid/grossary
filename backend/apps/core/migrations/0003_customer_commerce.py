from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [('core', '0002_bootstrap_main_location')]
    operations = [
        migrations.CreateModel(name='Coupon', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('code', models.CharField(max_length=40, unique=True)), ('active', models.BooleanField(default=True)),
            ('percent_off', models.DecimalField(decimal_places=2, default=0, max_digits=5)),
            ('amount_off', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
            ('minimum_subtotal', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
            ('starts_at', models.DateTimeField(blank=True, null=True)), ('ends_at', models.DateTimeField(blank=True, null=True)),
        ]),
        migrations.CreateModel(name='Cart', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('coupon', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='carts', to='core.coupon')),
            ('customer', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='cart', to='core.customer')),
        ]),
        migrations.CreateModel(name='CartItem', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('quantity', models.DecimalField(decimal_places=3, max_digits=12)),
            ('cart', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='items', to='core.cart')),
            ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='cart_items', to='core.product')),
        ]),
        migrations.CreateModel(name='CartMerge', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('merge_id', models.CharField(max_length=100)), ('created_at', models.DateTimeField(auto_now_add=True)),
            ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='cart_merges', to='core.customer')),
        ]),
        migrations.CreateModel(name='PaymentMethod', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('method_type', models.CharField(choices=[('upi', 'UPI'), ('card', 'Card'), ('debit_card', 'Debit card'), ('credit_card', 'Credit card'), ('net_banking', 'Net banking')], max_length=20)),
            ('display_name', models.CharField(max_length=120)), ('provider_token', models.CharField(max_length=255)), ('last4', models.CharField(blank=True, max_length=4)),
            ('expiry_month', models.PositiveSmallIntegerField(blank=True, null=True)), ('expiry_year', models.PositiveSmallIntegerField(blank=True, null=True)),
            ('is_default', models.BooleanField(default=False)), ('created_at', models.DateTimeField(auto_now_add=True)),
            ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='payment_methods', to='core.customer')),
        ]),
        migrations.CreateModel(name='WishlistItem', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')), ('created_at', models.DateTimeField(auto_now_add=True)),
            ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='wishlist_items', to='core.customer')),
            ('product', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='wishlisted_by', to='core.product')),
        ]),
        migrations.AddConstraint(model_name='cartitem', constraint=models.UniqueConstraint(fields=('cart', 'product'), name='one_cart_line_per_product')),
        migrations.AddConstraint(model_name='cartmerge', constraint=models.UniqueConstraint(fields=('customer', 'merge_id'), name='one_cart_merge_per_customer')),
        migrations.AddConstraint(model_name='paymentmethod', constraint=models.UniqueConstraint(condition=Q(('is_default', True)), fields=('customer', 'is_default'), name='one_default_payment_method')),
        migrations.AddConstraint(model_name='wishlistitem', constraint=models.UniqueConstraint(fields=('customer', 'product'), name='one_wishlist_product_per_customer')),
    ]
