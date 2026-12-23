from rest_framework import viewsets, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from apps.core.models import Customer, Return
from apps.core.serializers import CustomerSerializer
from apps.core.permissions import IsCashierOrAdmin
class CustomerViewSet(viewsets.ModelViewSet):
    queryset=Customer.objects.all().order_by('name'); serializer_class=CustomerSerializer; filter_backends=[filters.SearchFilter]; search_fields=['name','mobile','email']; permission_classes=[IsCashierOrAdmin]
    def destroy(self,request,*args,**kwargs):
        if self.get_object().sales.exists(): return Response({'detail':'Customer has sales and cannot be deleted.'},status=400)
        return super().destroy(request,*args,**kwargs)
    @action(detail=True,methods=['get'])
    def history(self,request,pk=None):
        customer=self.get_object(); return Response({'sales':list(customer.sales.filter(status='completed').values('id','invoice_number','total','created_at')),'returns':list(Return.objects.filter(sale__customer=customer).values('id','sale__invoice_number','total','created_at'))})
