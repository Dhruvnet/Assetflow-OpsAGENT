from django.urls import path

from inventory.views import (
    AssetDetailView,
    AssetListCreateView,
    CheckOutCreateView,
    CheckOutReturnView,
    EmployeeCheckOutHistoryView,
    EmployeeListView,
    EmployeeSummaryView,
    HealthCheckView,
    OverdueCheckOutReportView,
    OperationPlanCreateView,
    OperationPlanExecuteView,
    OperationPlanApproveView,
    SlackUserListView,
)

urlpatterns = [
    path("assets/", AssetListCreateView.as_view(), name="asset-list-create"),
    path("assets/<int:pk>/", AssetDetailView.as_view(), name="asset-detail"),
    path("checkouts/", CheckOutCreateView.as_view(), name="checkout-create"),
    path("checkouts/<int:checkout_id>/return/", CheckOutReturnView.as_view(), name="checkout-return"),
    path("employees/", EmployeeListView.as_view(), name="employee-list"),
    path("employees/<str:employee_code>/summary/", EmployeeSummaryView.as_view(), name="employee-summary"),
    path("reports/overdue/", OverdueCheckOutReportView.as_view(), name="overdue-report"),
    path("employees/<str:employee_code>/checkouts/", EmployeeCheckOutHistoryView.as_view(), name="employee-checkout-history"),
    path("health/", HealthCheckView.as_view(), name="health-check"),
    path("plans/", OperationPlanCreateView.as_view(), name="plan-create"),
    path("plans/<uuid:plan_id>/execute/", OperationPlanExecuteView.as_view(), name="plan-execute"),
    path("plans/<uuid:plan_id>/approve/", OperationPlanApproveView.as_view(), name="plan-approve"),
    path("slack-users/", SlackUserListView.as_view(), name="slack-users"),
]