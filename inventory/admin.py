from django.contrib import admin

from inventory.models import Employee


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("employee_code", "full_name", "is_active")
    list_filter = ("is_active",)
    list_editable = ("is_active",)
    search_fields = ("employee_code", "full_name")

from inventory.models import SlackUser

admin.site.register(SlackUser)