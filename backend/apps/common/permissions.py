from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.accounts.models import Role


class IsStudent(BasePermission):
    message = "Only student accounts can do this."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.role == Role.STUDENT)


class IsPlatformAdmin(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_platform_admin)


class ReadOnlyOrPlatformAdmin(BasePermission):
    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return request.method in SAFE_METHODS or request.user.is_platform_admin


class IsEmployer(BasePermission):
    message = "Only employer accounts can do this."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.role == Role.EMPLOYER)
