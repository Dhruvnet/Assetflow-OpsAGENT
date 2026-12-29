from rest_framework.response import Response
from rest_framework.views import APIView

from inventory.models import SlackUser


class SlackUserListView(APIView):
    def get(self, request):
        rows = SlackUser.objects.values(
            "slack_id", "role", "can_request", "can_approve", "receives_nudges"
        )
        return Response({"users": {row.pop("slack_id"): row for row in rows}})