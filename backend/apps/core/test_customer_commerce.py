from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management import call_command
from rest_framework.test import APITestCase

from .models import CartItem, Category, Coupon, Customer, CustomerAddress, InventoryBalance, Location, PaymentMethod, Product, WishlistItem


class CustomerCommerceApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user('commerce-owner', password='unused')
        self.customer = Customer.objects.create(user=self.user, name='Commerce Owner', mobile='9000000201')
        self.other_user = User.objects.create_user('commerce-other', password='unused')
        self.other = Customer.objects.create(user=self.other_user, name='Other', mobile='9000000202')
        category = Category.objects.create(name='Commerce')
        self.product = Product.objects.create(
            name='Commerce Rice', sku='COM-001', barcode='COM-BAR-001', category=category,
            selling_price=Decimal('100'), cost_price=Decimal('60'), stock=Decimal('3'), tax_rate=5,
        )
        self.client.force_authenticate(user=self.user)

    def test_guest_merge_sums_duplicates_caps_stock_and_is_idempotent(self):
        payload = {'merge_id': 'guest-merge-1', 'items': [
            {'product': self.product.id, 'quantity': 2},
            {'product': self.product.id, 'quantity': 4},
        ]}
        first = self.client.post('/api/shop/cart/merge/', payload, format='json')
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(Decimal(str(first.data['items'][0]['quantity'])), Decimal('3'))
        self.assertEqual(CartItem.objects.get(cart__customer=self.customer).quantity, Decimal('3'))
        second = self.client.post('/api/shop/cart/merge/', payload, format='json')
        self.assertEqual(second.status_code, 200)
        self.assertEqual(CartItem.objects.get(cart__customer=self.customer).quantity, Decimal('3'))

    def test_cart_with_location_returns_location_stock_and_rejects_oversell(self):
        location = Location.objects.create(name='Commerce Branch', code='COM-BR', active=True)
        InventoryBalance.objects.create(product=self.product, location=location, quantity=Decimal('2'))
        empty = self.client.get('/api/shop/cart/', {'location_id': location.id})
        self.assertEqual(empty.status_code, 200, empty.data)
        updated = self.client.put(
            f'/api/shop/cart/items/{self.product.id}/',
            {'quantity': 1, 'location_id': location.id}, format='json',
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(Decimal(str(updated.data['items'][0]['available_stock'])), Decimal('2'))
        loaded = self.client.get('/api/shop/cart/', {'location_id': location.id})
        self.assertEqual(loaded.status_code, 200, loaded.data)
        self.assertEqual(Decimal(str(loaded.data['items'][0]['available_stock'])), Decimal('2'))
        oversell = self.client.put(
            f'/api/shop/cart/items/{self.product.id}/',
            {'quantity': 3, 'location_id': location.id}, format='json',
        )
        self.assertEqual(oversell.status_code, 400)

    def test_cart_and_wishlist_are_customer_owned(self):
        created = self.client.post('/api/shop/wishlist/', {'product': self.product.id}, format='json')
        self.assertEqual(created.status_code, 201)
        self.client.force_authenticate(user=self.other_user)
        self.assertEqual(self.client.get('/api/shop/wishlist/').data, [])
        self.assertEqual(self.client.delete(f'/api/shop/wishlist/{self.product.id}/').status_code, 204)
        self.assertTrue(WishlistItem.objects.filter(customer=self.customer, product=self.product).exists())

    def test_payment_methods_reject_raw_credentials_and_do_not_return_provider_token(self):
        rejected = self.client.post('/api/shop/payment-methods/', {
            'method_type': 'card', 'display_name': 'Card', 'provider_token': 'tok_safe', 'card_number': '4111111111111111', 'cvv': '123',
        }, format='json')
        self.assertEqual(rejected.status_code, 400)
        saved = self.client.post('/api/shop/payment-methods/', {
            'method_type': 'upi', 'display_name': 'My UPI', 'provider_token': 'provider-token-placeholder', 'is_default': True,
        }, format='json')
        self.assertEqual(saved.status_code, 201)
        self.assertNotIn('provider_token', saved.data)
        listed = self.client.get('/api/shop/payment-methods/')
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn('provider_token', listed.data[0])
        self.assertTrue(PaymentMethod.objects.filter(customer=self.customer).exists())

    def test_coupon_and_checkout_revalidate_totals_and_clear_server_cart(self):
        Coupon.objects.create(code='SAVE10', percent_off=10, minimum_subtotal=Decimal('50'))
        self.client.put(f'/api/shop/cart/items/{self.product.id}/', {'quantity': 2}, format='json')
        applied = self.client.post('/api/shop/cart/coupon/', {'code': 'SAVE10'}, format='json')
        self.assertEqual(applied.status_code, 200)
        self.assertEqual(Decimal(str(applied.data['discount'])), Decimal('20.00'))
        address = CustomerAddress.objects.create(customer=self.customer, label='Home', recipient_name='Owner', phone='9000000201', line1='Market Road', city='Pune', state='MH', postal_code='411001')
        response = self.client.post('/api/shop/checkout/', {'idempotency_key': 'commerce-checkout-1', 'address_id': address.id}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(CartItem.objects.filter(cart__customer=self.customer).count(), 0)
        repeated = self.client.post('/api/shop/checkout/', {'idempotency_key': 'commerce-checkout-1', 'address_id': address.id}, format='json')
        self.assertEqual(repeated.status_code, 200)

    def test_non_customer_cannot_use_customer_commerce_endpoints(self):
        staff = User.objects.create_user('commerce-staff', password='unused', is_staff=True)
        self.client.force_authenticate(user=staff)
        self.assertEqual(self.client.get('/api/shop/cart/').status_code, 403)
        self.assertEqual(self.client.post('/api/shop/cart/merge/', {'merge_id': 'x', 'items': []}, format='json').status_code, 403)
        self.assertEqual(self.client.get('/api/shop/wishlist/').status_code, 403)
        self.assertEqual(self.client.post('/api/shop/payment-methods/', {}, format='json').status_code, 403)
