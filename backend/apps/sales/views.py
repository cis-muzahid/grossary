from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import viewsets, status, mixins
from rest_framework.response import Response
from rest_framework.views import APIView
from apps.core.models import Sale, SaleItem, Payment, Product, StockMovement, Return, ReturnItem, StoreSettings, AuditLog, HeldSale, Location, Customer
from apps.core.stock import resolve_location, balance_for, adjust_balance
from apps.core.serializers import SaleSerializer, ReturnSerializer
from apps.core.permissions import IsAdmin, IsCashierOrAdmin

TWOPLACES=Decimal('0.01')
def dec(value, field='amount'):
    try: number=Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError): raise ValueError(f'Invalid {field}.')
    if not number.is_finite(): raise ValueError(f'Invalid {field}.')
    return number
def money(value): return value.quantize(TWOPLACES, rounding=ROUND_HALF_UP)
def movement(product, change, reason, user, kind):
    before=product.stock; product.stock=before+change; product.save(update_fields=['stock']); StockMovement.objects.create(product=product,movement_type=kind,quantity=change,before_quantity=before,after_quantity=product.stock,reason=reason,created_by=user)

class SaleViewSet(mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset=Sale.objects.prefetch_related('items','payments').all().order_by('-created_at'); serializer_class=SaleSerializer; permission_classes=[IsCashierOrAdmin]
    @transaction.atomic
    def create(self, request):
        if not isinstance(request.data,dict): return Response({'detail':'Request body must be an object.'},status=400)
        key_value=request.headers.get('Idempotency-Key') or request.data.get('idempotency_key')
        key=str(key_value).strip() if key_value not in (None,'') else ''
        if len(key)>100: return Response({'detail':'Idempotency key is too long.'},status=400)
        key=key or None
        if key:
            prior=Sale.objects.filter(idempotency_key=key).first()
            if prior:return Response(SaleSerializer(prior).data,status=200)
        try:
            rows=request.data.get('items',[])
            if not isinstance(rows,list) or not rows: raise ValueError('Items are required.')
            settings=StoreSettings.objects.first(); allow_negative=bool(settings and settings.allow_negative_stock)
            location=resolve_location(request.data.get('location_id')); discount=dec(request.data.get('discount',0),'discount')
            if discount<0: raise ValueError('A non-negative discount is required.')
            quantities={}; locked=[]
            for row in rows:
                if not isinstance(row,dict): raise ValueError('Each sale item must be an object.')
                if 'product' not in row: raise ValueError('Each sale item requires a product.')
                q=dec(row.get('quantity'),'quantity')
                if q<=0: raise ValueError('Quantity must be greater than zero.')
                product_id=row['product']; quantities[product_id]=quantities.get(product_id,Decimal('0'))+q
            subtotal=Decimal('0'); tax=Decimal('0')
            for product_id,q in quantities.items():
                p=Product.objects.select_for_update().get(pk=product_id)
                if not p.active: raise ValueError(f'{p.name} is inactive.')
                balance=balance_for(p,location)
                if not allow_negative and balance.quantity<q: raise ValueError(f'Insufficient stock for {p.name} at {location.name}.')
                line=p.selling_price*q; subtotal+=line; tax+=line*p.tax_rate/Decimal('100'); locked.append((p,q))
            discount=min(discount,subtotal+tax); total=money(subtotal+tax-discount)
            payments=request.data.get('payments',[]); valid={'cash','card','upi','split'}
            if not isinstance(payments,list) or not payments or any(not isinstance(x,dict) or x.get('mode') not in valid for x in payments): raise ValueError('Invalid payment mode.')
            amounts=[money(dec(x.get('amount'),'payment amount')) for x in payments]
            if any(x<0 for x in amounts): raise ValueError('Payment amount cannot be negative.')
            if any(x['mode']=='cash' for x in payments):
                cash=sum(a for x,a in zip(payments,amounts) if x['mode']=='cash')
                if cash<total and len(payments)==1: raise ValueError('Cash payment is less than total.')
            if sum(amounts)!=total and not (len(payments)==1 and payments[0]['mode']=='cash' and sum(amounts)>=total): raise ValueError('Payment total must equal invoice total.')
            customer_id=request.data.get('customer'); customer=None
            if customer_id not in (None,''):
                try: customer=Customer.objects.get(pk=customer_id)
                except (Customer.DoesNotExist,ValueError,TypeError): raise ValueError('Customer was not found.')
        except (ValueError,InvalidOperation,TypeError,KeyError,Product.DoesNotExist,Location.DoesNotExist) as exc:
            return Response({'detail':str(exc)},status=400)
        defaults={'customer':customer,'location':location,'invoice_number':'GP-'+timezone.now().strftime('%Y%m%d%H%M%S%f')[-12:],'subtotal':money(subtotal),'discount':money(discount),'tax':money(tax),'total':total,'cashier':request.user,'status':'completed'}
        if key:
            sale,created=Sale.objects.get_or_create(idempotency_key=key,defaults=defaults)
            if not created: return Response(SaleSerializer(sale).data,status=200)
        else:
            sale=Sale.objects.create(idempotency_key=None,**defaults)
        for p,q in locked:
            SaleItem.objects.create(sale=sale,product=p,quantity=q,unit_price=p.selling_price,tax_rate=p.tax_rate); adjust_balance(p,location,-q,sale.invoice_number,request.user,'sale')
        for pay,amount in zip(payments,amounts): Payment.objects.create(sale=sale,mode=pay['mode'],amount=amount)
        return Response(SaleSerializer(sale).data,status=201)

class HoldSaleView(APIView):
    permission_classes=[IsCashierOrAdmin]
    def post(self,request): return Response({'id':HeldSale.objects.create(cashier=request.user,customer_id=request.data.get('customer'),payload=request.data,label=request.data.get('label','')).id},status=201)
    def get(self,request): return Response([{'id':x.id,'label':x.label,'payload':x.payload,'created_at':x.created_at} for x in HeldSale.objects.filter(cashier=request.user)])
class ResumeSaleView(APIView):
    permission_classes=[IsCashierOrAdmin]
    def post(self,request,pk):
        try: h=HeldSale.objects.get(pk=pk,cashier=request.user)
        except HeldSale.DoesNotExist:return Response({'detail':'Held sale not found.'},status=404)
        h.delete(); return Response(h.payload)

class ReturnViewSet(viewsets.ModelViewSet):
    queryset=Return.objects.prefetch_related('items').all().order_by('-created_at'); serializer_class=ReturnSerializer; http_method_names=['get','post']; permission_classes=[IsCashierOrAdmin]
    @transaction.atomic
    def create(self,request):
        try:
            sale=Sale.objects.select_for_update().get(invoice_number=request.data['invoice_number'],status='completed'); rows=[]; total=Decimal('0')
            for row in request.data.get('items',[]):
                item=SaleItem.objects.select_for_update().select_related('product').get(pk=row['sale_item'],sale=sale); q=dec(row.get('quantity'),'quantity')
                if q<=0 or q>item.quantity-item.returned_quantity: raise ValueError('Return quantity exceeds remaining sold quantity.')
                gross=q*item.unit_price; sale_subtotal=item.sale.subtotal or Decimal('0'); discount=money((item.sale.discount*gross/sale_subtotal) if sale_subtotal else 0); tax=money(gross*item.tax_rate/Decimal('100')); amount=money(gross-discount+tax); total+=amount; rows.append((item,q,discount,tax,amount))
            if not rows: raise ValueError('At least one return item is required.')
            record=Return.objects.create(sale=sale,refund_mode=request.data.get('refund_mode','cash'),total=money(total),created_by=request.user)
            for item,q,discount,tax,amount in rows:
                ReturnItem.objects.create(return_record=record,sale_item=item,quantity=q,discount_amount=discount,tax_amount=tax,amount=amount); item.returned_quantity+=q; item.save(update_fields=['returned_quantity']); adjust_balance(item.product,sale.location or resolve_location(),q,'Return '+sale.invoice_number,request.user,'return'); AuditLog.objects.create(user=request.user,action='sale_return',entity='Return',entity_id=record.pk,detail={'sale':sale.invoice_number,'product':item.product_id,'quantity':str(q),'amount':str(amount)})
            return Response(ReturnSerializer(record).data,status=201)
        except (ValueError,Sale.DoesNotExist,SaleItem.DoesNotExist) as exc:return Response({'detail':str(exc)},status=400)
class SaleReceiptView(APIView):
    permission_classes=[IsCashierOrAdmin]
    def get(self,request,pk):
        try:sale=Sale.objects.prefetch_related('items','payments').get(pk=pk)
        except Sale.DoesNotExist:return Response({'detail':'Sale not found.'},status=404)
        settings=StoreSettings.objects.first(); return Response({'store':settings.name if settings else 'GroceryPilot','address':settings.address if settings else '','gstin':settings.gstin if settings else '','footer':settings.receipt_footer if settings else '','simulated_payment':True,'sale':SaleSerializer(sale).data})
class ReturnReceiptView(APIView):
    permission_classes=[IsCashierOrAdmin]
    def get(self,request,pk):
        try:record=Return.objects.select_related('sale').prefetch_related('items__sale_item__product').get(pk=pk)
        except Return.DoesNotExist:return Response({'detail':'Return not found.'},status=404)
        return Response({'return':ReturnSerializer(record).data,'invoice_number':record.sale.invoice_number,'simulated_payment':True})
