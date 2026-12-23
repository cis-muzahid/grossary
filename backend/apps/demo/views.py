from rest_framework.views import APIView
from rest_framework.response import Response
from django.core.management import call_command
from rest_framework.permissions import IsAdminUser
class DemoResetView(APIView):
    permission_classes=[IsAdminUser]
    def post(self,request): call_command('seed_demo_data'); return Response({'detail':'Demo data verified/seeded additively.'})
