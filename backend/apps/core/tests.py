from decimal import Decimal
from datetime import date
from django.contrib.auth.models import User
from django.urls import reverse
from django.core.management import call_command
from unittest.mock import patch
from rest_framework.test import APITestCase, APIClient
from .models import Category, Product, Supplier, Purchase, PurchaseItem, Sale, SaleItem, Payment, Return, StockMovement, ReturnItem, Customer, Order, Location, InventoryBalance, StockTransfer, StoreSettings

class GroceryPilotAPITests(APITestCase):
    def setUp(self):
        self.admin=User.objects.create_user('admin',password='Admin123!',is_staff=True)
        self.cashier=User.objects.create_user('cashier',password='Cashier123!')
        self.cat=Category.objects.create(name='Test')
        self.product=Product.objects.create(name='Rice',sku='R1',barcode='B1',category=self.cat,selling_price=Decimal('100.00'),cost_price=Decimal('70.00'),stock=Decimal('5'),reorder_level=Decimal('2'))
        self.supplier=Supplier.objects.create(name='Supplier')
    def auth(self,user): self.client.force_authenticate(user=user)
    def sale_payload(self,**kwargs): return {'items':[{'product':self.product.id,'quantity':'1'}],'payments':[{'mode':'cash','amount':'105.00'}],**kwargs}
    def test_cashier_cannot_change_catalog_stock_or_settings(self):
        self.auth(self.cashier)
        self.assertEqual(self.client.post('/api/inventory/adjust/',{'product':self.product.id,'quantity':'1','reason':'x'}).status_code,403)
        self.assertEqual(self.client.post('/api/products/',{'name':'Nope'}).status_code,403)
        self.assertEqual(self.client.patch('/api/settings/',{'name':'Nope'}).status_code,403)
    def test_settings_get_and_patch_return_json_fields(self):
        self.auth(self.admin)
        StoreSettings.objects.create(name='Test Store', tax_rate=Decimal('5.00'))
        response=self.client.get('/api/settings/')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data['name'],'Test Store')
        self.assertNotIn('_state',response.data)
        response=self.client.patch('/api/settings/',{'name':'Renamed','tax_rate':'7.50'},format='json')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data['name'],'Renamed')
        self.assertEqual(response.data['tax_rate'],'7.50')
        self.assertEqual(StoreSettings.objects.get().name,'Renamed')
    def test_settings_get_without_record_returns_empty_object(self):
        self.auth(self.admin)
        response=self.client.get('/api/settings/')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data,{})
    def test_checkout_decimal_and_idempotency(self):
        self.auth(self.cashier); payload=self.sale_payload(**{'idempotency_key':'once'})
        first=self.client.post('/api/sales/',payload,format='json'); second=self.client.post('/api/sales/',payload,format='json')
        self.assertEqual(first.status_code,201); self.assertEqual(second.status_code,200); self.assertEqual(Sale.objects.count(),1); self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('4'))
    def test_checkout_uses_requested_location_and_prevents_location_oversell(self):
        other=Location.objects.create(name='Other',code='OTHER'); InventoryBalance.objects.create(product=self.product,location=other,quantity=Decimal('1'),reorder_level=Decimal('1')); self.auth(self.cashier)
        bad=self.client.post('/api/sales/',self.sale_payload(items=[{'product':self.product.id,'quantity':'2'}],location_id=other.id),format='json'); self.assertEqual(bad.status_code,400); self.assertEqual(InventoryBalance.objects.get(product=self.product,location=other).quantity,Decimal('1'))
        good=self.client.post('/api/sales/',self.sale_payload(location_id=other.id),format='json'); self.assertEqual(good.status_code,201); self.assertEqual(InventoryBalance.objects.get(product=self.product,location=other).quantity,Decimal('0')); self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('5'))
    def test_transfer_permissions_completion_and_idempotency(self):
        source=Location.objects.create(name='Source',code='SOURCE'); destination=Location.objects.create(name='Destination',code='DEST'); InventoryBalance.objects.create(product=self.product,location=source,quantity=Decimal('3')); InventoryBalance.objects.create(product=self.product,location=destination,quantity=Decimal('0')); payload={'source_location':source.id,'destination_location':destination.id,'product':self.product.id,'quantity':'2','reason':'Replenishment','idempotency_key':'transfer-1'}
        self.auth(self.cashier); self.assertEqual(self.client.post('/api/transfers/',payload,format='json').status_code,403); self.auth(self.admin); created=self.client.post('/api/transfers/',payload,format='json'); self.assertEqual(created.status_code,201); completed=self.client.post(f"/api/transfers/{created.data['id']}/complete/"); self.assertEqual(completed.status_code,200); duplicate=self.client.post(f"/api/transfers/{created.data['id']}/complete/"); self.assertEqual(duplicate.status_code,200); self.assertEqual(InventoryBalance.objects.get(product=self.product,location=source).quantity,Decimal('1')); self.assertEqual(InventoryBalance.objects.get(product=self.product,location=destination).quantity,Decimal('2')); self.assertEqual(StockTransfer.objects.count(),1)
    def test_transfer_rejects_insufficient_source_and_destination_checkout_works(self):
        source=Location.objects.create(name='Source 2',code='SOURCE2'); destination=Location.objects.create(name='Destination 2',code='DEST2'); InventoryBalance.objects.create(product=self.product,location=source,quantity=Decimal('1')); InventoryBalance.objects.create(product=self.product,location=destination,quantity=Decimal('0')); self.auth(self.admin); created=self.client.post('/api/transfers/',{'source_location':source.id,'destination_location':destination.id,'product':self.product.id,'quantity':'2','reason':'Too much','idempotency_key':'transfer-2'},format='json').data; self.assertEqual(self.client.post(f"/api/transfers/{created['id']}/complete/").status_code,400); transfer=self.client.post('/api/transfers/',{'source_location':source.id,'destination_location':destination.id,'product':self.product.id,'quantity':'1','reason':'Valid','idempotency_key':'transfer-3'},format='json').data; self.assertEqual(self.client.post(f"/api/transfers/{transfer['id']}/complete/").status_code,200); self.auth(self.cashier); sale=self.client.post('/api/sales/',self.sale_payload(location_id=destination.id),format='json'); self.assertEqual(sale.status_code,201)
    def test_transfer_filters_are_admin_only(self):
        source=Location.objects.create(name='Filter Source',code='FILTER-S'); destination=Location.objects.create(name='Filter Destination',code='FILTER-D'); self.auth(self.admin); self.client.post('/api/transfers/',{'source_location':source.id,'destination_location':destination.id,'product':self.product.id,'quantity':'1','reason':'Filter me','idempotency_key':'filter-1'},format='json'); today=date.today().isoformat(); response=self.client.get(f'/api/transfers/?status=pending&source_location={source.id}&search=Filter&date_from={today}&date_to={today}'); self.assertEqual(response.status_code,200); self.assertEqual(len(response.data),1); self.auth(self.cashier); self.assertEqual(self.client.get('/api/transfers/').status_code,403)
    def test_checkout_rolls_back_on_insufficient_stock_and_payment_validation(self):
        self.auth(self.cashier)
        bad=self.client.post('/api/sales/',self.sale_payload(items=[{'product':self.product.id,'quantity':'99'}]),format='json')
        self.assertEqual(bad.status_code,400); self.assertEqual(Sale.objects.count(),0); self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('5'))
        bad=self.client.post('/api/sales/',self.sale_payload(payments=[{'mode':'cash','amount':'1'}]),format='json'); self.assertEqual(bad.status_code,400)
    def test_hold_resume_does_not_change_stock(self):
        self.auth(self.cashier); r=self.client.post('/api/sales/hold/',{'items':[{'product':self.product.id,'quantity':'2'}]},format='json'); self.assertEqual(r.status_code,201); self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('5')); self.assertEqual(self.client.post(f"/api/sales/hold/{r.data['id']}/resume/",format='json').status_code,200)
    def test_purchase_draft_then_confirm(self):
        self.auth(self.admin); r=self.client.post('/api/purchases/',{'supplier':self.supplier.id,'invoice_reference':'P1','purchase_date':str(date.today()),'idempotency_key':'purchase-draft-1','items':[{'product':self.product.id,'quantity':'2','cost_price':'60'}]},format='json'); self.assertEqual(r.status_code,201); self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('5')); r=self.client.post(f"/api/purchases/{r.data['id']}/confirm/"); self.assertEqual(r.status_code,200); self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('7'))
    def test_partial_return_and_over_return(self):
        self.auth(self.cashier); sale=self.client.post('/api/sales/',self.sale_payload(),format='json').data; item=SaleItem.objects.get(sale__invoice_number=sale['invoice_number']); r=self.client.post('/api/returns/',{'invoice_number':sale['invoice_number'],'items':[{'sale_item':item.id,'quantity':'0.5'}]},format='json'); self.assertEqual(r.status_code,201); r=self.client.post('/api/returns/',{'invoice_number':sale['invoice_number'],'items':[{'sale_item':item.id,'quantity':'0.6'}]},format='json'); self.assertEqual(r.status_code,400)
    def test_return_allocates_tax_discount_and_audits(self):
        self.auth(self.cashier); sale=self.client.post('/api/sales/',self.sale_payload(discount='10'),format='json').data; item=SaleItem.objects.get(sale__invoice_number=sale['invoice_number']); r=self.client.post('/api/returns/',{'invoice_number':sale['invoice_number'],'items':[{'sale_item':item.id,'quantity':'1'}]},format='json'); self.assertEqual(r.status_code,201); refund=ReturnItem.objects.get(return_record_id=r.data['id']); self.assertEqual(refund.discount_amount,Decimal('10.00')); self.assertEqual(refund.tax_amount,Decimal('5.00'))
    def test_dashboard_empty_safe_and_csv_endpoint(self):
        self.auth(self.admin); self.assertEqual(self.client.get('/api/dashboard/').status_code,200); self.assertEqual(self.client.get('/api/reports/sales/?start=2030-01-01&end=2030-01-02').status_code,200); self.assertEqual(self.client.get('/api/reports/sales/export/').status_code,200)

class StorefrontTests(APITestCase):
    def setUp(self):
        self.cat=Category.objects.create(name='Storefront')
        self.product=Product.objects.create(name='Milk',sku='WEB1',barcode='WEB1',category=self.cat,selling_price=Decimal('10.00'),cost_price=Decimal('7.00'),stock=Decimal('3'),tax_rate=5)
    def customer_user(self,username='shopper',mobile='9000000001'):
        user=User.objects.create_user(username,password='Password123!')
        Customer.objects.create(user=user,name=username,mobile=mobile)
        return user
    def checkout(self,key,items,**extra):
        body={'items':items,'idempotency_key':key}; body.update(extra)
        return self.client.post('/api/shop/checkout/',body,format='json')
    def default_location(self): return Location.objects.get(is_default=True)
    def test_checkout_calculates_prices_and_totals_server_side(self):
        self.client.force_authenticate(user=self.customer_user())
        response=self.checkout('server-price',[{'product':self.product.id,'quantity':'2','unit_price':'0.01','selling_price':'0.01','tax_rate':'0'}],subtotal='0.01',tax='0.00',total='0.01',discount='999')
        self.assertEqual(response.status_code,201)
        order=Order.objects.get()
        self.assertEqual(order.subtotal,Decimal('20.00'))
        self.assertEqual(order.tax,Decimal('1.00'))
        self.assertEqual(order.discount,Decimal('0.00'))
        self.assertEqual(order.total,Decimal('21.00'))
        item=order.items.get()
        self.assertEqual(item.unit_price,Decimal('10.00'))
        self.assertEqual(item.tax_rate,Decimal('5.00'))
    def test_duplicate_checkout_submission_reduces_stock_once(self):
        self.client.force_authenticate(user=self.customer_user())
        items=[{'product':self.product.id,'quantity':'2'}]
        first=self.checkout('web-idempotent',items); second=self.checkout('web-idempotent',items)
        self.assertEqual(first.status_code,201); self.assertEqual(second.status_code,200)
        self.assertEqual(first.data['id'],second.data['id'])
        self.assertEqual(Order.objects.count(),1)
        self.assertEqual(Order.objects.get().items.count(),1)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('1'))
        self.assertEqual(InventoryBalance.objects.get(product=self.product,location=self.default_location()).quantity,Decimal('1'))
        self.assertEqual(StockMovement.objects.filter(product=self.product,movement_type='storefront_order').count(),1)
    def test_idempotency_key_cannot_return_another_customers_order(self):
        first_user=self.customer_user('shopper-a','9000000001')
        second_user=self.customer_user('shopper-b','9000000002')
        self.client.force_authenticate(user=first_user)
        first=self.checkout('shared-key',[{'product':self.product.id,'quantity':'1'}])
        self.assertEqual(first.status_code,201)
        self.client.force_authenticate(user=second_user)
        second=self.checkout('shared-key',[{'product':self.product.id,'quantity':'1'}])
        self.assertEqual(second.status_code,409)
        self.assertNotEqual(second.data.get('order_number'),first.data['order_number'])
        self.assertEqual(Order.objects.count(),1)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('2'))
        third=self.checkout('shopper-b-key',[{'product':self.product.id,'quantity':'1'}])
        self.assertEqual(third.status_code,201)
        self.assertEqual(Order.objects.count(),2)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('1'))
    def test_duplicate_product_lines_are_aggregated_and_cannot_oversell(self):
        self.client.force_authenticate(user=self.customer_user())
        response=self.checkout('duplicate-oversell',[{'product':self.product.id,'quantity':'2'},{'product':self.product.id,'quantity':'2'}])
        self.assertEqual(response.status_code,400)
        self.assertEqual(Order.objects.count(),0)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('3'))
        self.assertEqual(StockMovement.objects.filter(product=self.product,movement_type='storefront_order').count(),0)
        response=self.checkout('duplicate-ok',[{'product':self.product.id,'quantity':'1'},{'product':self.product.id,'quantity':'1'}])
        self.assertEqual(response.status_code,201)
        order=Order.objects.get()
        self.assertEqual(order.items.count(),1)
        self.assertEqual(order.items.get().quantity,Decimal('2'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('1'))
        self.assertEqual(StockMovement.objects.filter(product=self.product,movement_type='storefront_order').count(),1)
    def test_invalid_quantities_and_inactive_products_do_not_create_orders(self):
        self.client.force_authenticate(user=self.customer_user())
        for name,quantity in [('zero','0'),('negative','-1'),('text','abc'),('empty',''),('missing',None)]:
            item={'product':self.product.id}
            if quantity is not None:item['quantity']=quantity
            response=self.checkout('invalid-'+name,[item])
            self.assertEqual(response.status_code,400,(name,response.data))
        self.product.active=False; self.product.save(update_fields=['active'])
        response=self.checkout('inactive',[{'product':self.product.id,'quantity':'1'}])
        self.assertEqual(response.status_code,400)
        self.assertEqual(Order.objects.count(),0)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('3'))
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(),0)
    def test_malformed_cart_payload_returns_400(self):
        self.client.force_authenticate(user=self.customer_user())
        for key,items in [('items-string','not-a-list'),('items-object',{'product':self.product.id,'quantity':'1'}),('row-string',[{'product':self.product.id,'quantity':'1'},'bad'])]:
            response=self.checkout(key,items)
            self.assertEqual(response.status_code,400,(key,response.data))
        response=self.client.post('/api/shop/checkout/',[],format='json')
        self.assertEqual(response.status_code,400,response.data)
        self.assertEqual(Order.objects.count(),0)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('3'))
    def test_insufficient_stock_on_one_line_rolls_back_entire_order(self):
        second_product=Product.objects.create(name='Bread',sku='WEB2',barcode='WEB2',category=self.cat,selling_price=Decimal('20.00'),cost_price=Decimal('10.00'),stock=Decimal('1'),tax_rate=5)
        self.client.force_authenticate(user=self.customer_user())
        response=self.checkout('atomic-rollback',[{'product':self.product.id,'quantity':'2'},{'product':second_product.id,'quantity':'2'}])
        self.assertEqual(response.status_code,400)
        self.assertEqual(Order.objects.count(),0)
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('3'))
        self.assertEqual(Product.objects.get(pk=second_product.pk).stock,Decimal('1'))
        self.assertEqual(StockMovement.objects.filter(product__in=[self.product,second_product]).count(),0)
    def test_checkout_uses_selected_location_stock_and_reduces_only_that_balance(self):
        other=Location.objects.create(name='Other Store',code='OTHER-WEB')
        InventoryBalance.objects.create(product=self.product,location=other,quantity=Decimal('1'),reorder_level=Decimal('1'))
        self.client.force_authenticate(user=self.customer_user())
        bad=self.checkout('other-too-many',[{'product':self.product.id,'quantity':'2'}],location_id=other.id)
        self.assertEqual(bad.status_code,400)
        self.assertEqual(InventoryBalance.objects.get(product=self.product,location=other).quantity,Decimal('1'))
        good=self.checkout('other-ok',[{'product':self.product.id,'quantity':'1'}],location_id=other.id)
        self.assertEqual(good.status_code,201)
        self.assertEqual(InventoryBalance.objects.get(product=self.product,location=other).quantity,Decimal('0'))
        main_balance=InventoryBalance.objects.filter(product=self.product,location=self.default_location()).first()
        self.assertTrue(main_balance is None or main_balance.quantity==Decimal('3'))
        self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('3'))
        self.assertEqual(Order.objects.get().location,other)
    def test_signup_and_customer_checkout(self):
        signup=self.client.post('/api/shop/signup/',{'username':'shopper','password':'Shopper123!','name':'Shopper','mobile':'9999999999'},format='json'); self.assertEqual(signup.status_code,201); self.client.credentials(HTTP_AUTHORIZATION='Bearer '+signup.data['access']); r=self.client.post('/api/shop/checkout/',{'items':[{'product':self.product.id,'quantity':'2'}],'idempotency_key':'web-once'},format='json'); self.assertEqual(r.status_code,201); self.assertEqual(Order.objects.count(),1); self.assertEqual(Product.objects.get(pk=self.product.pk).stock,Decimal('1')); self.assertEqual(self.client.get('/api/shop/orders/').status_code,200)
    def test_storefront_requires_customer_and_rejects_oversell(self):
        user=User.objects.create_user('adminshop',password='Password123!'); self.client.force_authenticate(user=user); self.assertEqual(self.client.post('/api/shop/checkout/',{'items':[{'product':self.product.id,'quantity':'1'}],'idempotency_key':'x'},format='json').status_code,403); user=User.objects.create_user('shopper2',password='Password123!'); Customer.objects.create(user=user,name='S',mobile='8888888888'); self.client.force_authenticate(user=user); r=self.client.post('/api/shop/checkout/',{'items':[{'product':self.product.id,'quantity':'4'}],'idempotency_key':'y'},format='json'); self.assertEqual(r.status_code,400)

class DemoSeedTests(APITestCase):
    def test_seed_demo_data_is_repeatable_and_preserves_existing_records(self):
        existing=Category.objects.create(name='Existing'); product=Product.objects.create(name='Keep me',sku='KEEP-1',category=existing,selling_price=Decimal('9'),cost_price=Decimal('4'),stock=Decimal('7'))
        with patch.dict('os.environ',{'DEMO_PASSWORD':'demo-password-123'}):
            call_command('seed_demo_data'); counts={m.__name__:m.objects.count() for m in [User,Category,Product,Customer,Sale,Order]}; original=Product.objects.get(pk=product.pk).stock; call_command('seed_demo_data')
        self.assertEqual(counts,{m.__name__:m.objects.count() for m in [User,Category,Product,Customer,Sale,Order]}); self.assertEqual(Product.objects.get(pk=product.pk).stock,original); self.assertTrue(User.objects.filter(username='demo_admin').exists())
