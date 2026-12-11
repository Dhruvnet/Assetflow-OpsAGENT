from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, ValidationError

from inventory.exceptions import Conflict
from inventory.models import Asset, CheckOut, OperationPlan
from inventory.serializers import CheckOutCreateSerializer, PlanReturnOpSerializer
from inventory.services.checkout import create_checkout
from inventory.services.return_checkout import return_checkout

PLAN_TTL = timedelta(minutes=10)
ERROR_KINDS = {400: "invalid", 404: "not_found", 409: "conflict"}
OP_SERIALIZERS = {
    "checkout": CheckOutCreateSerializer,
    "return": PlanReturnOpSerializer,
}


def validate_operation(raw):
    """Validate one raw op with the same serializer its endpoint uses."""
    serializer_class = OP_SERIALIZERS.get(raw.get("op"))
    if serializer_class is None:
        raise ValidationError({"op": "Must be 'checkout' or 'return'."})
    serializer = serializer_class(data=raw)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _open_checkout_id(asset_tag):
    if not Asset.objects.filter(asset_tag=asset_tag).exists():
        raise NotFound({"asset_tag": "Asset does not exist."})
    checkout_id = (
        CheckOut.objects.filter(asset__asset_tag=asset_tag, returned_at__isnull=True)
        .values_list("id", flat=True)
        .first()
    )
    if checkout_id is None:
        raise Conflict({"asset_tag": "Asset is not checked out."})
    return checkout_id


def apply_operation(op, data):
    if op == "checkout":
        create_checkout(**data)
    else:
        return_checkout(
            checkout_id=_open_checkout_id(data["asset_tag"]),
            condition_note=data["condition_note"],
            needs_maintenance=data["needs_maintenance"],
        )


def propose_plan(*, user, operations):
    """Dry-run the ops in order, roll everything back, save the plan."""
    results = []
    failed = False

    with transaction.atomic():
        for index, raw in enumerate(operations):
            if failed:
                results.append({"index": index, "status": "skipped"})
                continue
            try:
                apply_operation(raw["op"], validate_operation(raw))
                results.append({"index": index, "status": "ok"})
            except APIException as exc:
                failed = True
                results.append(
                    {
                        "index": index,
                        "status": ERROR_KINDS.get(exc.status_code, "invalid"),
                        "detail": exc.detail,
                    }
                )
        # Dry run: undo every write above. The plan is saved after this block.
        transaction.set_rollback(True)

    return OperationPlan.objects.create(
        creator=user,
        operations=list(operations),
        status=(
            OperationPlan.Status.REJECTED if failed else OperationPlan.Status.PROPOSED
        ),
        dry_run=results,
        expires_at=timezone.now() + PLAN_TTL,
    )