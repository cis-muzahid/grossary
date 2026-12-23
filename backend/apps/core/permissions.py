from rest_framework.permissions import BasePermission
class IsAdmin(BasePermission):
    def has_permission(self, request, view): return bool(request.user and request.user.is_authenticated and request.user.is_staff)
class IsCashierOrAdmin(BasePermission):
    def has_permission(self, request, view):
        user=request.user
        if not (user and user.is_authenticated): return False
        if user.is_staff: return True
        return not hasattr(user,'store_customer')
