from rest_framework import serializers

from inventory.models import Employee


class EmployeeListSerializer(serializers.ModelSerializer):
    """Lookup shape for name resolution. Email is deliberately excluded."""

    class Meta:
        model = Employee
        fields = ["employee_code", "full_name", "is_active"]