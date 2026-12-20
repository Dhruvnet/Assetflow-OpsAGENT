from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import IsAdminUser

from inventory.models import OperationPlan
from inventory.serializers import PlanCreateSerializer
from inventory.services.plan import approve_plan, execute_plan, propose_plan


class OperationPlanCreateView(APIView):
    """
    POST /api/v1/plans/

    Dry-runs the operations and saves the plan. Writes no business data.
    """

    def post(self, request):
        serializer = PlanCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        plan = propose_plan(
            user=request.user,
            operations=serializer.validated_data["operations"],
        )

        return Response(
            {
                "plan_id": str(plan.id),
                "status": plan.status,
                "expires_at": plan.expires_at,
                "results": plan.dry_run,
            },
            status=status.HTTP_201_CREATED,
        )
    
    
class OperationPlanExecuteView(APIView):
    """
    POST /api/v1/plans/{plan_id}/execute/

    200 if every op applied; 409 if any op failed (then nothing applied).
    """

    def post(self, request, plan_id):
        plan = execute_plan(user=request.user, plan_id=plan_id)

        return Response(
            {
                "plan_id": str(plan.id),
                "status": plan.status,
                "results": plan.result,
            },
            status=(
                status.HTTP_200_OK
                if plan.status == OperationPlan.Status.EXECUTED
                else status.HTTP_409_CONFLICT
            ),
        )
        
class OperationPlanApproveView(APIView):
    """POST /api/v1/plans/{plan_id}/approve/. Staff other than the plan creator only."""

    permission_classes = [IsAdminUser]

    def post(self, request, plan_id):
        body = request.data if isinstance(request.data, dict) else {}
        plan = approve_plan(
            user=request.user,
            plan_id=plan_id,
            ref=str(body.get("approval_ref", "")),
            requested_by_ref=str(body.get("requested_by_ref", "")),
        )
        return Response(
            {
                "plan_id": str(plan.id),
                "status": plan.status,
                "approved_at": plan.approved_at,
                "approval_ref": plan.approval_ref,
            }
        )