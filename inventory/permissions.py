from rest_framework.permissions import SAFE_METHODS, BasePermission


def linked_employee(user):
    """The Employee linked to this user, or None (also for anonymous users)."""
    return getattr(user, "employee", None)


class IsStaffOrEmployeeReadOnly(BasePermission):
    """Staff: anything. Linked employee: safe methods only."""

    def has_permission(self, request, view):
        if request.user.is_staff:
            return True
        return request.method in SAFE_METHODS and linked_employee(request.user) is not None


class IsStaffOrSelf(BasePermission):
    """Staff, or the linked employee whose code is in the URL."""

    def has_permission(self, request, view):
        if request.user.is_staff:
            return True
        employee = linked_employee(request.user)
        return employee is not None and employee.employee_code == view.kwargs.get(
            "employee_code"
        )