from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from .models import StoreSettings
from .serializers import StoreSettingsSerializer
class MeView(APIView):
    def get(self, request):
        role='admin' if request.user.is_staff else ('customer' if hasattr(request.user,'store_customer') else 'cashier')
        return Response({'id':request.user.id,'username':request.user.username,'email':request.user.email,'is_staff':request.user.is_staff,'role':role})
class StoreSettingsView(APIView):
    permission_classes=[IsAuthenticated]
    def get(self, request):
        obj = StoreSettings.objects.first()
        return Response(StoreSettingsSerializer(obj).data if obj else {})
    def patch(self, request):
        if not request.user.is_staff: return Response({'detail':'Admin access required.'},status=403)
        obj = StoreSettings.objects.first() or StoreSettings.objects.create()
        serializer = StoreSettingsSerializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
