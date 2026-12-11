from rest_framework import serializers

from .return_checkout import CheckOutReturnSerializer

MAX_PLAN_OPERATIONS = 6


class PlanCreateSerializer(serializers.Serializer):
    operations = serializers.ListField(
        child=serializers.DictField(),
        min_length=1,
        max_length=MAX_PLAN_OPERATIONS,
    )


class PlanReturnOpSerializer(CheckOutReturnSerializer):
    """Return op: the open checkout is found server-side from asset_tag."""

    asset_tag = serializers.CharField(max_length=32)