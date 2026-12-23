from rest_framework import serializers
from .models import Product, Category, Supplier, Customer, Purchase, PurchaseItem, Sale, SaleItem, Payment, Return, InventoryBalance, StoreSettings

class StoreSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = StoreSettings
        fields = ['id','name','address','gstin','receipt_footer','tax_rate','allow_negative_stock']
        read_only_fields = ['id','allow_negative_stock']

class ProductSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    location_stock = serializers.SerializerMethodField(); location_reorder_level = serializers.SerializerMethodField()
    def get_location_stock(self,obj):
        request=self.context.get('request'); location_id=request.query_params.get('location') if request else None
        if not location_id:return obj.stock
        balance=InventoryBalance.objects.filter(product=obj,location_id=location_id).first(); return balance.quantity if balance else 0
    def get_location_reorder_level(self,obj):
        request=self.context.get('request'); location_id=request.query_params.get('location') if request else None
        if not location_id:return obj.reorder_level
        balance=InventoryBalance.objects.filter(product=obj,location_id=location_id).first(); return balance.reorder_level if balance else obj.reorder_level
    class Meta: model = Product; fields = ['id','name','barcode','sku','category','category_name','brand','unit','tax_rate','selling_price','cost_price','stock','reorder_level','active','image','location_stock','location_reorder_level']
class CategorySerializer(serializers.ModelSerializer):
    class Meta: model = Category; fields = '__all__'
class SupplierSerializer(serializers.ModelSerializer):
    class Meta: model = Supplier; fields = '__all__'
class CustomerSerializer(serializers.ModelSerializer):
    class Meta: model = Customer; fields = '__all__'
class PurchaseItemSerializer(serializers.ModelSerializer):
    class Meta: model = PurchaseItem; fields = '__all__'
class PurchaseSerializer(serializers.ModelSerializer):
    items = PurchaseItemSerializer(many=True)
    location_name = serializers.SerializerMethodField()
    def get_location_name(self,obj): return obj.location.name if obj.location else None
    class Meta: model = Purchase; fields = ['id','supplier','invoice_reference','purchase_date','status','total','created_by','location','location_name','idempotency_key','items']
class SaleItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)
    class Meta: model = SaleItem; fields = ['id','sale','product','quantity','unit_price','tax_rate','returned_quantity','product_name']
class PaymentSerializer(serializers.ModelSerializer):
    class Meta: model = Payment; fields = '__all__'
class SaleSerializer(serializers.ModelSerializer):
    items = SaleItemSerializer(many=True, read_only=True); payments = PaymentSerializer(many=True, read_only=True)
    class Meta: model = Sale; fields = ['id','invoice_number','customer','cashier','status','subtotal','discount','tax','total','created_at','items','payments']
class ReturnSerializer(serializers.ModelSerializer):
    class Meta: model = Return; fields = '__all__'
