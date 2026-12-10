import django_filters
from rest_framework import filters, generics

from inventory.models import Employee
from inventory.pagination import StandardPagination
from inventory.serializers import EmployeeListSerializer


class EmployeeListView(generics.ListAPIView):
    """
    GET /api/v1/employees/?search=riya

    Case-insensitive partial match on full_name and employee_code.
    Used by the agent to resolve names to employee codes.
    """

    queryset = Employee.objects.all()
    serializer_class = EmployeeListSerializer
    pagination_class = StandardPagination
    filter_backends = [
        django_filters.rest_framework.DjangoFilterBackend,
        filters.SearchFilter,
    ]
    filterset_fields = ["is_active"]
    search_fields = ["full_name", "employee_code"]