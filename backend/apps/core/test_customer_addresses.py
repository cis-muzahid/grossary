from django.contrib.auth.models import User
from rest_framework.test import APITestCase
from unittest.mock import patch

from .models import Customer, CustomerAddress


class CustomerAddressApiTests(APITestCase):
    def setUp(self):
        self.user=User.objects.create_user('address-owner',password='Address123!')
        self.customer=Customer.objects.create(user=self.user,name='Address Owner',mobile='9000000101')
        self.other_user=User.objects.create_user('other-owner',password='Address123!')
        self.other=Customer.objects.create(user=self.other_user,name='Other Owner',mobile='9000000102')
        self.payload={'label':'Home','recipient_name':'Address Owner','phone':'9000000101','address':'12 Market Road','city':'Pune','state':'Maharashtra','postal_code':'411001','is_default':True}
        self.client.force_authenticate(user=self.user)

    def create(self, payload=None):
        return self.client.post('/api/shop/addresses/',payload or self.payload,format='json')

    def test_customer_can_list_create_update_and_delete_own_addresses(self):
        created=self.create()
        self.assertEqual(created.status_code,201)
        address_id=created.data['id']
        listed=self.client.get('/api/shop/addresses/')
        self.assertEqual(listed.status_code,200)
        self.assertEqual([item['id'] for item in listed.data],[address_id])
        updated=self.client.patch(f'/api/shop/addresses/{address_id}/',{'label':'Work','city':'Mumbai'},format='json')
        self.assertEqual(updated.status_code,200)
        self.assertEqual(updated.data['label'],'Work')
        self.assertEqual(updated.data['city'],'Mumbai')
        self.assertEqual(self.client.delete(f'/api/shop/addresses/{address_id}/').status_code,204)
        self.assertFalse(CustomerAddress.objects.filter(pk=address_id).exists())

    def test_default_switching_and_default_deletion_selects_another_address(self):
        first=self.create().data
        second_payload={**self.payload,'label':'Work','is_default':False}
        second=self.create(second_payload).data
        self.assertTrue(CustomerAddress.objects.get(pk=first['id']).is_default)
        switched=self.client.patch(f'/api/shop/addresses/{second["id"]}/',{'is_default':True},format='json')
        self.assertEqual(switched.status_code,200)
        self.assertFalse(CustomerAddress.objects.get(pk=first['id']).is_default)
        self.assertTrue(CustomerAddress.objects.get(pk=second['id']).is_default)
        self.assertEqual(self.client.delete(f'/api/shop/addresses/{second["id"]}/').status_code,204)
        self.assertTrue(CustomerAddress.objects.get(pk=first['id']).is_default)
        self.assertEqual(self.client.delete(f'/api/shop/addresses/{first["id"]}/').status_code,204)
        self.assertEqual(CustomerAddress.objects.filter(customer=self.customer).count(),0)

    def test_multiple_non_default_addresses_are_allowed(self):
        first=self.create({'label':'Home','recipient_name':'Address Owner','phone':'9000000101','address':'12 Market Road','city':'Pune','state':'Maharashtra','postal_code':'411001','is_default':False})
        second=self.create({'label':'Work','recipient_name':'Address Owner','phone':'9000000101','address':'20 Office Road','city':'Pune','state':'Maharashtra','postal_code':'411002','is_default':False})
        self.assertEqual(first.status_code,201)
        self.assertEqual(second.status_code,201)
        self.assertEqual(CustomerAddress.objects.filter(customer=self.customer,is_default=False).count(),2)
        self.assertEqual(CustomerAddress.objects.filter(customer=self.customer,is_default=True).count(),0)

    def test_failed_default_creation_rolls_back_default_switch(self):
        first=self.create().data
        replacement={**self.payload,'label':'Work','is_default':True}
        with patch('apps.core.storefront_views.CustomerAddress.objects.create',side_effect=RuntimeError('test failure')):
            with self.assertRaises(RuntimeError):self.create(replacement)
        self.assertTrue(CustomerAddress.objects.get(pk=first['id']).is_default)
        self.assertEqual(CustomerAddress.objects.filter(customer=self.customer,is_default=True).count(),1)

    def test_customer_cannot_read_update_or_delete_another_customers_address(self):
        foreign=CustomerAddress.objects.create(customer=self.other,label='Other',recipient_name='Other Owner',phone='9000000102',line1='Other Road',city='Pune',state='Maharashtra',postal_code='411002')
        self.assertEqual(self.client.patch(f'/api/shop/addresses/{foreign.id}/',{'label':'Nope'},format='json').status_code,404)
        self.assertEqual(self.client.delete(f'/api/shop/addresses/{foreign.id}/').status_code,404)
        self.assertEqual(self.client.get('/api/shop/addresses/').data,[])

    def test_create_and_update_validate_required_fields(self):
        missing=self.create({'label':'Home','recipient_name':'','phone':'','address':'','city':'','state':'','postal_code':''})
        self.assertEqual(missing.status_code,400)
        self.assertIn('required', missing.data['detail'])
        address=self.create().data
        blank=self.client.patch(f'/api/shop/addresses/{address["id"]}/',{'city':' '},format='json')
        self.assertEqual(blank.status_code,400)
        self.assertIn('cannot be blank',blank.data['detail'])

    def test_non_customer_cannot_manage_addresses(self):
        self.client.force_authenticate(user=self.other_user)
        self.assertEqual(self.client.get('/api/shop/addresses/').status_code,200)
        self.client.force_authenticate(user=User.objects.create_user('staff-address',password='Address123!',is_staff=True))
        self.assertEqual(self.client.get('/api/shop/addresses/').status_code,403)
