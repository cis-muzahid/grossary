from decimal import Decimal, InvalidOperation
from django.db import transaction, IntegrityError
from django.utils import timezone
from rest_framework import viewsets, mixins
from rest_framework.views import APIView
from rest_framework.response import Response
from django.db.models import Q
from django.utils.dateparse import parse_date
from apps.core.models import Supplier, Purchase, PurchaseItem, Product, StockMovement, AuditLog, Location, InventoryBalance, StockTransfer
from apps.core.stock import resolve_location, balance_for, adjust_balance
from apps.core.serializers import SupplierSerializer, PurchaseSerializer
from apps.core.permissions import IsAdmin, IsCashierOrAdmin
def dec(value, field='value'):
    try: number=Decimal(str(value))
    except (InvalidOperation,TypeError,ValueError): raise ValueError(f'Invalid {field}.')
    if not number.is_finite(): raise ValueError(f'Invalid {field}.')
    return number
class SupplierViewSet(viewsets.ModelViewSet): queryset=Supplier.objects.all().order_by('name'); serializer_class=SupplierSerializer; permission_classes=[IsAdmin]
class PurchaseViewSet(viewsets.ModelViewSet):
    queryset=Purchase.objects.prefetch_related('items').all().order_by('-id'); serializer_class=PurchaseSerializer; permission_classes=[IsAdmin]
    @transaction.atomic
    def create(self,request,*args,**kwargs):
        if not isinstance(request.data,dict): return Response({'detail':'Request body must be an object.'},status=400)
        raw_key=request.headers.get('Idempotency-Key', request.data.get('idempotency_key'))
        if not isinstance(raw_key,str): return Response({'detail':'Idempotency key must be a string.'},status=400)
        idempotency_key=raw_key.strip()
        if not idempotency_key or len(idempotency_key)>100: return Response({'detail':'Idempotency key must be 1 to 100 characters.'},status=400)
        try:
            data=request.data; items=data.get('items',[])
            if not isinstance(items,list) or not items: raise ValueError('Purchase requires items.')
            if data.get('supplier') in (None,''): raise ValueError('Supplier is required.')
            invoice_reference=str(data.get('invoice_reference') or '').strip()
            if not invoice_reference: raise ValueError('Invoice reference is required.')
            purchase_date=parse_date(str(data.get('purchase_date') or '').strip())
            if not purchase_date: raise ValueError('Purchase date must use YYYY-MM-DD.')
            try: supplier=Supplier.objects.get(pk=data['supplier'])
            except (Supplier.DoesNotExist,ValueError,TypeError): raise ValueError('Supplier was not found.')
            location=resolve_location(data.get('location'))
            seen=set(); parsed=[]
            for item in items:
                if not isinstance(item,dict): raise ValueError('Each purchase item must be an object.')
                if 'product' not in item or 'quantity' not in item or 'cost_price' not in item: raise ValueError('Each purchase item requires product, quantity and cost price.')
                product_id=item['product']
                if product_id in seen: raise ValueError('Duplicate product lines are not allowed.')
                seen.add(product_id)
                q=dec(item.get('quantity'),'quantity'); cost=dec(item.get('cost_price'),'cost price')
                if q<=0 or cost<0: raise ValueError('Quantity and cost must be positive.')
                try: product=Product.objects.get(pk=product_id)
                except (Product.DoesNotExist,ValueError,TypeError): raise ValueError('Product was not found.')
                if not product.active: raise ValueError(f'{product.name} is inactive.')
                parsed.append((product,q,cost))
        except (ValueError,InvalidOperation,KeyError,TypeError,Location.DoesNotExist) as exc:
            return Response({'detail':str(exc)},status=400)
        existing=Purchase.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            if existing.created_by_id != request.user.id:
                return Response({'detail':'Idempotency key is already in use.'},status=409)
            return Response(PurchaseSerializer(existing).data,status=200)
        try:
            with transaction.atomic():
                purchase=Purchase.objects.create(supplier=supplier,location=location,invoice_reference=invoice_reference,purchase_date=purchase_date,created_by=request.user,status='draft',idempotency_key=idempotency_key)
        except IntegrityError:
            existing=Purchase.objects.filter(idempotency_key=idempotency_key).first()
            if existing and existing.created_by_id == request.user.id:
                return Response(PurchaseSerializer(existing).data,status=200)
            return Response({'detail':'Idempotency key is already in use.'},status=409)
        total=Decimal('0')
        for product,q,cost in parsed:
            PurchaseItem.objects.create(purchase=purchase,product=product,quantity=q,cost_price=cost); total+=q*cost
        purchase.total=total; purchase.save(update_fields=['total'])
        return Response(PurchaseSerializer(purchase).data,status=201)
class ConfirmPurchaseView(APIView):
    permission_classes=[IsAdmin]
    @transaction.atomic
    def post(self,request,pk):
        try: purchase=Purchase.objects.select_for_update().prefetch_related('items__product').get(pk=pk)
        except Purchase.DoesNotExist:return Response({'detail':'Purchase not found.'},status=404)
        if purchase.status!='draft':return Response({'detail':'Purchase is already confirmed.'},status=400)
        items=list(purchase.items.all())
        if not items: return Response({'detail':'Purchase has no items.'},status=400)
        try: location=purchase.location or resolve_location()
        except (Location.DoesNotExist,ValueError) as exc: return Response({'detail':str(exc)},status=400)
        if not location.active: return Response({'detail':f'{location.name} is inactive.'},status=400)
        locked=[]
        for item in items:
            try: p=Product.objects.select_for_update().get(pk=item.product_id)
            except (Product.DoesNotExist,ValueError,TypeError): return Response({'detail':'Product was not found.'},status=400)
            if not p.active: return Response({'detail':f'{p.name} is inactive.'},status=400)
            locked.append((item,p))
        for item,p in locked:
            p.cost_price=item.cost_price; p.save(update_fields=['cost_price']); adjust_balance(p,location,item.quantity,'Purchase '+purchase.invoice_reference,request.user,'purchase')
        purchase.status='confirmed'; purchase.save(update_fields=['status']); return Response(PurchaseSerializer(purchase).data)
class StockAdjustmentView(APIView):
    permission_classes=[IsAdmin]
    @transaction.atomic
    def post(self,request):
        if not isinstance(request.data,dict): return Response({'detail':'Request body must be an object.'},status=400)
        reason=str(request.data.get('reason','')).strip()
        if not reason:return Response({'detail':'Reason is required.'},status=400)
        try:q=dec(request.data.get('quantity'),'quantity')
        except (KeyError,InvalidOperation,ValueError,TypeError):return Response({'detail':'Quantity must be a valid decimal.'},status=400)
        try: p=Product.objects.select_for_update().get(pk=request.data['product'])
        except (KeyError,Product.DoesNotExist,ValueError,TypeError): return Response({'detail':'Product was not found.'},status=400)
        try: location=resolve_location(request.data.get('location'))
        except (Location.DoesNotExist,ValueError): return Response({'detail':'Location was not found.'},status=400)
        balance=balance_for(p,location); before=balance.quantity
        if before+q<0:return Response({'detail':'Stock cannot be negative.'},status=400)
        after=adjust_balance(p,location,q,reason,request.user,'adjustment').quantity; AuditLog.objects.create(user=request.user,action='stock_adjustment',entity='Product',entity_id=p.pk,detail={'location':location.code,'before':str(before),'after':str(after),'reason':reason}); return Response({'location':location.id,'stock':after})

class LocationInventoryView(APIView):
    permission_classes=[IsCashierOrAdmin]
    def get(self,request,location_id):
        try: location=Location.objects.get(pk=location_id,active=True)
        except Location.DoesNotExist:return Response({'detail':'Location not found.'},status=404)
        rows=InventoryBalance.objects.filter(location=location,product__active=True).select_related('product').order_by('product__name')
        return Response({'location':{'id':location.id,'name':location.name,'code':location.code},'results':[{'product':x.product_id,'name':x.product.name,'sku':x.product.sku,'quantity':x.quantity,'reorder_level':x.reorder_level,'low_stock':x.quantity<=x.reorder_level} for x in rows]})

def transfer_data(t):
    return {'id':t.id,'reference':t.reference,'product':t.product_id,'product_name':t.product.name,'source_location':t.source_location_id,'source_name':t.source_location.name,'destination_location':t.destination_location_id,'destination_name':t.destination_location.name,'quantity':t.quantity,'status':t.status,'reason':t.reason,'created_by':t.created_by_id,'created_at':t.created_at,'completed_at':t.completed_at}
class StockTransferViewSet(mixins.CreateModelMixin,mixins.ListModelMixin,mixins.RetrieveModelMixin,viewsets.GenericViewSet):
    queryset=StockTransfer.objects.select_related('product','source_location','destination_location','created_by').order_by('-created_at'); permission_classes=[IsAdmin]
    def get_queryset(self):
        qs=super().get_queryset(); params=self.request.query_params
        if params.get('status'): qs=qs.filter(status=params['status'])
        if params.get('source_location'): qs=qs.filter(source_location_id=params['source_location'])
        if params.get('destination_location'): qs=qs.filter(destination_location_id=params['destination_location'])
        if params.get('date_from'): qs=qs.filter(created_at__date__gte=params['date_from'])
        if params.get('date_to'): qs=qs.filter(created_at__date__lte=params['date_to'])
        if params.get('search'):
            term=params['search']; qs=qs.filter(Q(reference__icontains=term)|Q(reason__icontains=term)|Q(product__name__icontains=term)|Q(product__sku__icontains=term))
        return qs
    def list(self,request,*args,**kwargs): return Response([transfer_data(x) for x in self.get_queryset()])
    def retrieve(self,request,*args,**kwargs):
        try:return Response(transfer_data(self.get_object()))
        except StockTransfer.DoesNotExist:return Response({'detail':'Transfer not found.'},status=404)
    @transaction.atomic
    def create(self,request,*args,**kwargs):
        key=str(request.data.get('idempotency_key','')).strip()
        if not key:return Response({'detail':'Idempotency key is required.'},status=400)
        prior=StockTransfer.objects.filter(idempotency_key=key).first()
        if prior:return Response(transfer_data(prior),status=200)
        try:
            source=Location.objects.get(pk=request.data['source_location'],active=True); destination=Location.objects.get(pk=request.data['destination_location'],active=True); product=Product.objects.get(pk=request.data['product'],active=True); quantity=Decimal(str(request.data['quantity']))
            if source.id==destination.id:raise ValueError('Source and destination must differ.')
            if quantity<=0:raise ValueError('Transfer quantity must be positive.')
            reason=str(request.data.get('reason','')).strip()
            if not reason:raise ValueError('Transfer reason is required.')
            try:
                with transaction.atomic(): transfer=StockTransfer.objects.create(reference='TR-'+timezone.now().strftime('%Y%m%d%H%M%S%f')[-12:],idempotency_key=key,product=product,source_location=source,destination_location=destination,quantity=quantity,reason=reason,created_by=request.user)
            except IntegrityError:
                transfer=StockTransfer.objects.get(idempotency_key=key)
                return Response(transfer_data(transfer),status=200)
            return Response(transfer_data(transfer),status=201)
        except (KeyError,ValueError,InvalidOperation,Location.DoesNotExist,Product.DoesNotExist) as exc:return Response({'detail':str(exc)},status=400)
class CompleteTransferView(APIView):
    permission_classes=[IsAdmin]
    @transaction.atomic
    def post(self,request,pk):
        try:t=StockTransfer.objects.select_for_update().select_related('product','source_location','destination_location').get(pk=pk)
        except StockTransfer.DoesNotExist:return Response({'detail':'Transfer not found.'},status=404)
        if t.status=='completed':return Response(transfer_data(t),status=200)
        if t.status!='pending':return Response({'detail':'Only pending transfers can be completed.'},status=400)
        first,second=sorted([t.source_location,t.destination_location],key=lambda x:x.id); balance_for(t.product,first); balance_for(t.product,second); source=balance_for(t.product,t.source_location)
        if source.quantity<t.quantity:return Response({'detail':'Insufficient source-location stock.'},status=400)
        adjust_balance(t.product,t.source_location,-t.quantity,'Transfer '+t.reference,request.user,'transfer_out'); adjust_balance(t.product,t.destination_location,t.quantity,'Transfer '+t.reference,request.user,'transfer_in'); t.status='completed'; t.completed_at=timezone.now(); t.save(update_fields=['status','completed_at']); AuditLog.objects.create(user=request.user,action='stock_transfer_completed',entity='StockTransfer',entity_id=t.pk,detail={'reference':t.reference,'source':t.source_location.code,'destination':t.destination_location.code,'quantity':str(t.quantity)}); return Response(transfer_data(t),status=200)
