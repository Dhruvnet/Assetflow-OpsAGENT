from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from inventory.serializers import PlanCreateSerializer
from inventory.services.plan import propose_plan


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