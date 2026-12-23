from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework_simplejwt.tokens import RefreshToken
from .models import Cart, CartItem, CartMerge, Coupon, Customer, CustomerAddress, PaymentMethod, Product, WishlistItem, Order, OrderItem, Location
from .stock import resolve_location, balance_for, adjust_balance

TWOPLACES=Decimal('0.01')
def money(v): return Decimal(str(v)).quantize(TWOPLACES,rounding=ROUND_HALF_UP)
def customer(request):
    if not request.user.is_authenticated or not hasattr(request.user,'store_customer'): return None
    return request.user.store_customer
def order_data(order): return {'id':order.id,'order_number':order.order_number,'status':order.status,'subtotal':order.subtotal,'tax':order.tax,'discount':order.discount,'total':order.total,'payment_method':order.payment_method,'created_at':order.created_at,'address_id':order.address_id,'items':[{'product':x.product_id,'name':x.product.name,'quantity':x.quantity,'unit_price':x.unit_price} for x in order.items.select_related('product').all()]}
DELIVERY_FEE=Decimal('40.00'); FREE_DELIVERY_SUBTOTAL=Decimal('500.00')
SENSITIVE_PAYMENT_FIELDS={'card_number','cardNumber','cvv','cvc','account_number','accountNumber','bank_account','upi_id','upiId'}

def customer_cart(customer):
    cart, _ = Cart.objects.get_or_create(customer=customer)
    return cart

def valid_coupon(coupon, subtotal):
    now=timezone.now()
    if not coupon or not coupon.active or (coupon.starts_at and coupon.starts_at>now) or (coupon.ends_at and coupon.ends_at<now):
        return Decimal('0'), 'Coupon is not active.'
    if subtotal<coupon.minimum_subtotal:return Decimal('0'), f'Minimum subtotal is {coupon.minimum_subtotal}.'
    discount=(subtotal*coupon.percent_off/Decimal('100'))+coupon.amount_off
    return min(subtotal, max(Decimal('0'), discount)), None

def totals(lines, coupon=None):
    subtotal=sum((p.selling_price*q for p,q in lines),Decimal('0'))
    tax=sum((p.selling_price*q*p.tax_rate/Decimal('100') for p,q in lines),Decimal('0'))
    discount, coupon_error=valid_coupon(coupon, subtotal) if coupon else (Decimal('0'), None)
    delivery=Decimal('0') if subtotal>=FREE_DELIVERY_SUBTOTAL or not lines else DELIVERY_FEE
    return {'subtotal':money(subtotal),'tax':money(tax),'delivery':money(delivery),'discount':money(discount),'total':money(subtotal+tax+delivery-discount),'coupon_error':coupon_error}

def cart_data(customer, location_id=None):
    cart=customer_cart(customer)
    lines=[]; item_data=[]
    for item in cart.items.select_related('product').order_by('id'):
        stock=balance_for(item.product, resolve_location(location_id)).quantity if location_id else item.product.stock
        lines.append((item.product,item.quantity))
        item_data.append({'id':item.id,'product':item.product_id,'name':item.product.name,'image':item.product.image,'quantity':item.quantity,'price':item.product.selling_price,'tax_rate':item.product.tax_rate,'available_stock':stock,'active':item.product.active})
    summary=totals(lines,cart.coupon)
    summary.pop('coupon_error',None)
    return {'id':cart.id,'items':item_data,'coupon':cart.coupon.code if cart.coupon else None,**summary}

def apply_cart_lines(customer, rows, location_id=None, merge_id=None):
    with transaction.atomic():
        cart=Cart.objects.select_for_update().get_or_create(customer=customer)[0]
        if merge_id and CartMerge.objects.filter(customer=customer,merge_id=merge_id).exists():return cart_data(customer,location_id)
        quantities={}
        for row in rows:
            try:product_id=int(row.get('product')); quantity=Decimal(str(row.get('quantity')))
            except (TypeError,ValueError,InvalidOperation):raise ValueError('Each cart item needs a valid product and quantity.')
            if quantity<=0:continue
            quantities[product_id]=quantities.get(product_id,Decimal('0'))+quantity
        for product_id, incoming in quantities.items():
            product=Product.objects.select_for_update().get(pk=product_id)
            location=resolve_location(location_id) if location_id else None
            available=balance_for(product,location).quantity if location else product.stock
            if not product.active or available<=0:continue
            line=CartItem.objects.select_for_update().filter(cart=cart,product=product).first()
            quantity=min(available,(line.quantity if line else Decimal('0'))+incoming)
            if line: line.quantity=quantity; line.save(update_fields=['quantity'])
            else: CartItem.objects.create(cart=cart,product=product,quantity=quantity)
        if merge_id:CartMerge.objects.create(customer=customer,merge_id=merge_id)
        return cart_data(customer,location_id)

class CartView(APIView):
    permission_classes=[IsAuthenticated]
    def get(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        return Response(cart_data(c,request.query_params.get('location_id')))

class CartMergeView(APIView):
    permission_classes=[IsAuthenticated]
    def post(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        rows=request.data.get('items',[]); merge_id=str(request.data.get('merge_id','')).strip()
        if not merge_id or not isinstance(rows,list):return Response({'detail':'A merge_id and items list are required.'},status=400)
        try:return Response(apply_cart_lines(c,rows,request.data.get('location_id'),merge_id))
        except (ValueError,Product.DoesNotExist) as exc:return Response({'detail':str(exc)},status=400)

class CartItemView(APIView):
    permission_classes=[IsAuthenticated]
    def patch(self,request,product_id):return self.save(request,product_id)
    def put(self,request,product_id):return self.save(request,product_id)
    def save(self,request,product_id):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        try:q=Decimal(str(request.data.get('quantity'))); product=Product.objects.get(pk=product_id)
        except (ValueError,InvalidOperation,Product.DoesNotExist):return Response({'detail':'Invalid product or quantity.'},status=400)
        if q<0:return Response({'detail':'Quantity cannot be negative.'},status=400)
        cart=customer_cart(c); line=CartItem.objects.filter(cart=cart,product=product).first()
        if q==0:
            if line:line.delete()
        else:
            available=balance_for(product,resolve_location(request.data.get('location_id'))).quantity if request.data.get('location_id') else product.stock
            if not product.active or q>available:return Response({'detail':f'Only {available} available.'},status=400)
            if line:line.quantity=q;line.save(update_fields=['quantity'])
            else:CartItem.objects.create(cart=cart,product=product,quantity=q)
        return Response(cart_data(c,request.data.get('location_id')))
    def delete(self,request,product_id):return self.save(request,product_id) if False else self._delete(request,product_id)
    def _delete(self,request,product_id):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        CartItem.objects.filter(cart=customer_cart(c),product_id=product_id).delete()
        return Response(cart_data(c,request.query_params.get('location_id')))

class CartCouponView(APIView):
    permission_classes=[IsAuthenticated]
    def post(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        cart=customer_cart(c); coupon=Coupon.objects.filter(code=str(request.data.get('code','')).strip().upper()).first()
        lines=[(x.product,x.quantity) for x in cart.items.select_related('product')]; summary=totals(lines,coupon)
        if summary['coupon_error']:return Response({'detail':summary['coupon_error']},status=400)
        cart.coupon=coupon;cart.save(update_fields=['coupon','updated_at']);return Response(cart_data(c))
    def delete(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        cart=customer_cart(c);cart.coupon=None;cart.save(update_fields=['coupon','updated_at']);return Response(cart_data(c))

class WishlistView(APIView):
    permission_classes=[IsAuthenticated]
    def get(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        return Response([{'id':x.id,'product':x.product_id,'name':x.product.name,'price':x.product.selling_price,'stock':x.product.stock,'image':x.product.image} for x in c.wishlist_items.select_related('product').order_by('-created_at')])
    def post(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        try:product=Product.objects.get(pk=request.data.get('product'))
        except Product.DoesNotExist:return Response({'detail':'Product not found.'},status=404)
        item,_=WishlistItem.objects.get_or_create(customer=c,product=product);return Response({'id':item.id,'product':product.id},status=201)

class WishlistItemView(APIView):
    permission_classes=[IsAuthenticated]
    def delete(self,request,product_id):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        WishlistItem.objects.filter(customer=c,product_id=product_id).delete();return Response(status=204)
    def post(self,request,product_id):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        item=WishlistItem.objects.filter(customer=c,product_id=product_id).first()
        if item:item.delete();return Response({'saved':False})
        try:product=Product.objects.get(pk=product_id)
        except Product.DoesNotExist:return Response({'detail':'Product not found.'},status=404)
        WishlistItem.objects.create(customer=c,product=product);return Response({'saved':True})

class PaymentMethodsView(APIView):
    permission_classes=[IsAuthenticated]
    def get(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        return Response([{'id':x.id,'method_type':x.method_type,'display_name':x.display_name,'last4':x.last4,'expiry_month':x.expiry_month,'expiry_year':x.expiry_year,'is_default':x.is_default} for x in c.payment_methods.order_by('-is_default','-id')])
    def post(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        if SENSITIVE_PAYMENT_FIELDS.intersection(request.data):return Response({'detail':'Raw payment credentials are not accepted. Use a provider token.'},status=400)
        token=str(request.data.get('provider_token','')).strip(); method_type=str(request.data.get('method_type','')).strip()
        if not token or method_type not in dict(PaymentMethod.TYPES):return Response({'detail':'method_type and provider_token are required.'},status=400)
        with transaction.atomic():
            if request.data.get('is_default'):c.payment_methods.update(is_default=False)
            method=PaymentMethod.objects.create(customer=c,method_type=method_type,provider_token=token,display_name=str(request.data.get('display_name','Saved payment')),last4=str(request.data.get('last4',''))[-4:],expiry_month=request.data.get('expiry_month'),expiry_year=request.data.get('expiry_year'),is_default=bool(request.data.get('is_default')))
        return Response({'id':method.id,'method_type':method.method_type,'display_name':method.display_name,'last4':method.last4,'is_default':method.is_default},status=201)

class PaymentMethodDetailView(APIView):
    permission_classes=[IsAuthenticated]
    def delete(self,request,pk):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        deleted,_=PaymentMethod.objects.filter(customer=c,pk=pk).delete()
        return Response(status=204 if deleted else 404)
class SignupView(APIView):
    permission_classes=[AllowAny]
    @transaction.atomic
    def post(self,request):
        username=str(request.data.get('username','')).strip(); password=str(request.data.get('password','')); name=str(request.data.get('name','')).strip(); mobile=str(request.data.get('mobile','')).strip()
        if not username or len(password)<8 or not name or not mobile:return Response({'detail':'Name, mobile, username and an 8-character password are required.'},status=400)
        if User.objects.filter(username=username).exists() or Customer.objects.filter(mobile=mobile).exists():return Response({'detail':'Username or mobile is already registered.'},status=400)
        user=User.objects.create_user(username=username,password=password); c=Customer.objects.create(user=user,name=name,mobile=mobile,email=request.data.get('email','')); token=RefreshToken.for_user(user); return Response({'access':str(token.access_token),'refresh':str(token),'customer':{'id':c.id,'name':c.name}},status=201)
class ProfileView(APIView):
    permission_classes=[IsAuthenticated]
    def get(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        return Response({'id':c.id,'name':c.name,'mobile':c.mobile,'email':c.email,'address':c.address,'addresses':list(c.addresses.values())})
    def patch(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        for field in ['name','email','address']:
            if field in request.data:setattr(c,field,request.data[field])
        c.save(); return Response({'id':c.id,'name':c.name,'mobile':c.mobile,'email':c.email,'address':c.address})
class AddressView(APIView):
    permission_classes=[IsAuthenticated]
    def get(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        return Response([self.data(address) for address in c.addresses.order_by('-is_default','id')])
    def post(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        values,error=self.values(request)
        if error:return Response({'detail':error},status=400)
        with transaction.atomic():
            if values['is_default']:c.addresses.update(is_default=False)
            a=CustomerAddress.objects.create(customer=c,**values)
        return Response(self.data(a),status=201)
    @staticmethod
    def data(address):
        return {'id':address.id,'label':address.label,'recipient_name':address.recipient_name,'phone':address.phone,'address':address.line1,'line1':address.line1,'city':address.city,'state':address.state,'postal_code':address.postal_code,'is_default':address.is_default}
    @staticmethod
    def values(request,partial=False):
        fields={}
        for key in ('label','recipient_name','phone','city','state','postal_code','is_default'):
            if key in request.data:fields[key]=request.data[key]
        if 'address' in request.data:fields['line1']=request.data['address']
        elif 'line1' in request.data:fields['line1']=request.data['line1']
        if not partial:
            required={'label':'Address label','recipient_name':'Recipient name','phone':'Phone','line1':'Full address','city':'City','state':'State','postal_code':'Postal code'}
            missing=[label for key,label in required.items() if not str(fields.get(key) or '').strip()]
            if missing:return None,f'{", ".join(missing)} are required.'
        else:
            labels={'label':'Address label','recipient_name':'Recipient name','phone':'Phone','line1':'Full address','city':'City','state':'State','postal_code':'Postal code'}
            blank=[labels[key] for key in labels if key in fields and not str(fields[key] or '').strip()]
            if blank:return None,f'{", ".join(blank)} cannot be blank.'
        for key in ('label','recipient_name','phone','line1','city','state','postal_code'):
            if key in fields:fields[key]=str(fields[key] or '').strip()
        if 'is_default' in fields:fields['is_default']=bool(fields['is_default'])
        return fields,None
class AddressDetailView(APIView):
    permission_classes=[IsAuthenticated]
    def _address(self,request,pk):
        c=customer(request)
        if not c:return None,None,Response({'detail':'Customer account required.'},status=403)
        try:return c,CustomerAddress.objects.get(pk=pk,customer=c),None
        except CustomerAddress.DoesNotExist:return c,None,Response({'detail':'Address not found.'},status=404)
    def patch(self,request,pk):
        c,address,error=self._address(request,pk)
        if error:return error
        values,validation=AddressView.values(request,partial=True)
        if validation:return Response({'detail':validation},status=400)
        with transaction.atomic():
            if values.get('is_default'):c.addresses.update(is_default=False)
            for key,value in values.items():setattr(address,key,value)
            address.save()
        return Response(AddressView.data(address))
    def delete(self,request,pk):
        c,address,error=self._address(request,pk)
        if error:return error
        with transaction.atomic():
            was_default=address.is_default
            address.delete()
            if was_default:
                replacement=c.addresses.order_by('id').first()
                if replacement:
                    replacement.is_default=True; replacement.save(update_fields=['is_default'])
        return Response(status=204)
class OrderListView(APIView):
    permission_classes=[IsAuthenticated]
    def get(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        return Response([order_data(o) for o in c.orders.prefetch_related('items__product').order_by('-created_at')])
class OrderDetailView(APIView):
    permission_classes=[IsAuthenticated]
    def get(self,request,pk):
        c=customer(request)
        try:o=Order.objects.prefetch_related('items__product').get(pk=pk,customer=c)
        except Order.DoesNotExist:return Response({'detail':'Order not found.'},status=404)
        return Response(order_data(o))
class StorefrontCheckoutView(APIView):
    permission_classes=[IsAuthenticated]
    @transaction.atomic
    def post(self,request):
        c=customer(request)
        if not c:return Response({'detail':'Customer account required.'},status=403)
        if not isinstance(request.data,dict):return Response({'detail':'Request body must be an object.'},status=400)
        key=str(request.data.get('idempotency_key','')).strip()
        if not key:return Response({'detail':'Idempotency key is required.'},status=400)
        prior=Order.objects.filter(customer=c,idempotency_key=key).first()
        if prior:return Response(order_data(prior),status=200)
        if Order.objects.filter(idempotency_key=key).exists():return Response({'detail':'Idempotency key has already been used.'},status=409)
        rows=request.data.get('items')
        cart=customer_cart(c)
        if rows is None:
            rows=[{'product':item.product_id,'quantity':item.quantity} for item in cart.items.all()]
        if not isinstance(rows,list):return Response({'detail':'Items must be a list.'},status=400)
        if not rows:return Response({'detail':'Cart cannot be empty.'},status=400)
        subtotal=Decimal('0'); tax=Decimal('0'); quantities={}; locked=[]
        try:
            location=resolve_location(request.data.get('location_id'))
            for row in rows:
                if not isinstance(row,dict):raise ValueError('Each cart item must be an object.')
                q=Decimal(str(row.get('quantity')))
                if q<=0:raise ValueError('Quantities must be positive.')
                product_id=row['product']
                quantities[product_id]=quantities.get(product_id,Decimal('0'))+q
            for product_id,q in quantities.items():
                p=Product.objects.select_for_update().get(pk=product_id)
                if not p.active:raise ValueError(f'{p.name} is unavailable.')
                balance=balance_for(p,location)
                if balance.quantity<q:raise ValueError(f'Insufficient stock for {p.name} at {location.name}.')
                line=p.selling_price*q; subtotal+=line; tax+=line*p.tax_rate/Decimal('100'); locked.append((p,q))
        except (ValueError,InvalidOperation,Product.DoesNotExist,Location.DoesNotExist,KeyError,TypeError) as exc:return Response({'detail':str(exc)},status=400)
        coupon=cart.coupon if request.data.get('items') is None else None
        summary=totals([(p,q) for p,q in locked],coupon)
        if request.data.get('items') is not None:
            summary['delivery']=Decimal('0')
            summary['total']=money(summary['subtotal']+summary['tax']-summary['discount'])
        address=None
        if request.data.get('address_id'):
            try:address=CustomerAddress.objects.get(pk=request.data['address_id'],customer=c)
            except CustomerAddress.DoesNotExist:return Response({'detail':'Selected address was not found.'},status=400)
        payment_method='demo_payment'
        payment_id=request.data.get('payment_method_id')
        if payment_id:
            method=PaymentMethod.objects.filter(pk=payment_id,customer=c).first()
            if not method:return Response({'detail':'Payment method not found.'},status=400)
            payment_method=method.method_type
        order,created=Order.objects.get_or_create(idempotency_key=key,defaults={'customer':c,'location':location,'order_number':'WEB-'+timezone.now().strftime('%Y%m%d%H%M%S%f')[-12:],'subtotal':summary['subtotal'],'tax':summary['tax'],'discount':summary['discount'],'total':summary['total'],'payment_method':payment_method,'address':address})
        if not created:
            if order.customer_id!=c.id:return Response({'detail':'Idempotency key has already been used.'},status=409)
            return Response(order_data(order),status=200)
        for p,q in locked:OrderItem.objects.create(order=order,product=p,quantity=q,unit_price=p.selling_price,tax_rate=p.tax_rate);adjust_balance(p,location,-q,order.order_number,request.user,'storefront_order')
        if request.data.get('items') is None:cart.items.all().delete();cart.coupon=None;cart.save(update_fields=['coupon','updated_at'])
        return Response(order_data(order),status=201)
