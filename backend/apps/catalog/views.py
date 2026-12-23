from rest_framework import viewsets, filters
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from django.db.models import F
from apps.core.models import Category, Product, SaleItem, PurchaseItem
from apps.core.serializers import CategorySerializer, ProductSerializer
from apps.core.permissions import IsAdmin, IsCashierOrAdmin
class CategoryViewSet(viewsets.ModelViewSet):
    queryset=Category.objects.all().order_by('name'); serializer_class=CategorySerializer
    def get_permissions(self): return [IsAdmin()] if self.request.method in ['POST','PUT','PATCH','DELETE'] else [AllowAny()]
class ProductViewSet(viewsets.ModelViewSet):
    queryset=Product.objects.select_related('category').all().order_by('name'); serializer_class=ProductSerializer; filter_backends=[filters.SearchFilter]; search_fields=['name','sku','barcode','brand','category__name']
    def get_queryset(self):
        qs=super().get_queryset(); active=self.request.query_params.get('active'); category=self.request.query_params.get('category'); low=self.request.query_params.get('low_stock')
        if active in ('true','false'): qs=qs.filter(active=active=='true')
        if category: qs=qs.filter(category_id=category)
        if low=='true': qs=qs.filter(stock__lte=F('reorder_level'))
        return qs
    def get_permissions(self): return [IsAdmin()] if self.request.method in ['POST','PUT','PATCH','DELETE'] else [AllowAny()]
    def destroy(self,request,*args,**kwargs):
        p=self.get_object()
        if SaleItem.objects.filter(product=p).exists() or PurchaseItem.objects.filter(product=p).exists(): p.active=False; p.save(update_fields=['active']); return Response({'detail':'Product archived.'})
        return super().destroy(request,*args,**kwargs)
