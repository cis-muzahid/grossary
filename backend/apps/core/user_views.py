from django.contrib.auth.models import User
from rest_framework import serializers, viewsets
from apps.core.permissions import IsAdmin
from .models import Location
from rest_framework import viewsets
class LocationSerializer(serializers.ModelSerializer):
    class Meta: model=Location; fields=['id','name','code','active','is_default']
class LocationViewSet(viewsets.ReadOnlyModelViewSet):
    queryset=Location.objects.filter(active=True).order_by('-is_default','name'); serializer_class=LocationSerializer; permission_classes=[]
class UserSerializer(serializers.ModelSerializer):
    password=serializers.CharField(write_only=True,required=True)
    class Meta: model=User; fields=['id','username','email','is_staff','is_active','password']
    def create(self,validated):
        password=validated.pop('password',None)
        if not password:
            raise serializers.ValidationError({'password':'A password is required when creating a user.'})
        return User.objects.create_user(password=password,**validated)
    def update(self,obj,validated): password=validated.pop('password',None); [setattr(obj,k,v) for k,v in validated.items()]; obj.set_password(password) if password else None; obj.save(); return obj
class UserViewSet(viewsets.ModelViewSet): queryset=User.objects.all().order_by('username'); serializer_class=UserSerializer; permission_classes=[IsAdmin]
