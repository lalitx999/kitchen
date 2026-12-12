"""
สิทธิ์ของ API ไรเดอร์ (เทียบเท่า @role_required(Role.RIDER) ของหน้าเว็บ)
TokenAuthentication ตรวจ is_active ให้แล้ว แต่ตรวจซ้ำที่นี่อีกชั้นตามหลัก zero trust
"""
from rest_framework.permissions import BasePermission

from apps.accounts.models import Role


class IsActiveRider(BasePermission):
    message = 'บัญชีนี้ไม่ใช่ไรเดอร์ หรือถูกปิดการใช้งาน'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and getattr(user, 'role', None) == Role.RIDER)
