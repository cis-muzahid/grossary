import csv
from datetime import datetime, time
from decimal import Decimal
from django.db.models import Sum, Count, F, ExpressionWrapper, DecimalField
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from apps.core.models import Sale, Product, ReturnItem, Payment, SaleItem
from apps.core.permissions import IsAdmin, IsCashierOrAdmin
def bounds(request):
    start=request.query_params.get('start'); end=request.query_params.get('end'); tz=timezone.get_current_timezone()
    if start: start=timezone.make_aware(datetime.combine(datetime.strptime(start,'%Y-%m-%d').date(),time.min),tz)
    if end: end=timezone.make_aware(datetime.combine(datetime.strptime(end,'%Y-%m-%d').date(),time.max),tz)
    return start,end
class DashboardView(APIView):
    permission_classes=[IsCashierOrAdmin]
    def get(self,request):
        today=timezone.localdate(); sales=Sale.objects.filter(created_at__date=today,status='completed'); gross=sales.aggregate(v=Sum('total'))['v'] or Decimal('0'); refunds=ReturnItem.objects.filter(return_record__created_at__date=today).aggregate(v=Sum('amount'))['v'] or Decimal('0'); net=gross-refunds; count=sales.count()
        payments=list(Payment.objects.filter(sale__in=sales).values('mode').annotate(total=Sum('amount'))); top=list(SaleItem.objects.filter(sale__in=sales).values('product__name').annotate(quantity=Sum('quantity')).order_by('-quantity')[:5])
        return Response({'today_sales':net,'gross_sales':gross,'returns':refunds,'sales_count':count,'average_bill':net/count if count else Decimal('0'),'low_stock':Product.objects.filter(stock__lte=F('reorder_level'),active=True).count(),'stock_value':sum((p.stock*p.cost_price for p in Product.objects.all()),Decimal('0')),'payment_breakdown':payments,'top_products':top})
class SalesReportView(APIView):
    permission_classes=[IsAdmin]
    def get(self,request):
        try:start,end=bounds(request)
        except ValueError:return Response({'detail':'Dates must use YYYY-MM-DD.'},status=400)
        qs=Sale.objects.filter(status='completed');
        if start:qs=qs.filter(created_at__gte=start)
        if end:qs=qs.filter(created_at__lte=end)
        rows=list(qs.values('invoice_number','total','created_at','status').order_by('-created_at')); return Response(rows)
class SalesExportView(SalesReportView):
    def get(self,request):
        response=HttpResponse(content_type='text/csv'); response['Content-Disposition']='attachment; filename="sales.csv"'; writer=csv.writer(response); writer.writerow(['Invoice','Total','Created at','Status'])
        data=super().get(request)
        if data.status_code!=200:return data
        for row in data.data:
            values=[row['invoice_number'],row['total'],row['created_at'],row['status']]; writer.writerow([("'"+str(v)) if str(v).startswith(('=','+','-','@')) else v for v in values])
        return response
