from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import (
    APIException,
    NotFound,
    PermissionDenied,
    ValidationError,
)

from inventory.exceptions import Conflict
from inventory.models import Asset, CheckOut, Employee, OperationPlan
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

def approve_plan(*, user, plan_id, ref="", requested_by_ref=""):
    """Record approval by a user other than the creator. Safe to call twice."""
    with transaction.atomic():
        plan = OperationPlan.objects.select_for_update().filter(pk=plan_id).first()
        if plan is None:
            raise NotFound({"detail": "Plan does not exist."})
        if plan.creator_id == user.id:
            raise PermissionDenied({"detail": "The creator cannot approve its own plan."})
        if requested_by_ref and requested_by_ref == ref:
            raise PermissionDenied({"detail": "The requester cannot approve their own plan."})
        if plan.approved_at is not None:
            return plan  # already approved: keep the first approver
        if plan.status != OperationPlan.Status.PROPOSED:
            raise Conflict({"detail": "Only a proposed plan can be approved."})
        if timezone.now() >= plan.expires_at:
            raise Conflict({"detail": "Plan has expired. Propose it again."})
        plan.approved_by = user
        plan.approved_at = timezone.now()
        plan.approval_ref = ref[:120]
        plan.requested_by_ref = requested_by_ref[:120]
        plan.save(
            update_fields=["approved_by", "approved_at", "approval_ref", "requested_by_ref"]
        )
    return plan

def _lock_rows(operations):
    """Lock every row the plan touches in one global order: assets, then employees."""
    tags = {op["asset_tag"] for op in operations}
    codes = {op["employee_code"] for op in operations if op["op"] == "checkout"}
    list(Asset.objects.select_for_update().filter(asset_tag__in=tags).order_by("asset_tag"))
    list(
        Employee.objects.select_for_update()
        .filter(employee_code__in=codes)
        .order_by("employee_code")
    )


def execute_plan(*, user, plan_id):
    """Run a proposed plan atomically. Safe to call twice with the same id."""
    with transaction.atomic():
        plan = (
            OperationPlan.objects.select_for_update()
            .filter(pk=plan_id, creator=user)
            .first()
        )
        if plan is None:
            raise NotFound({"detail": "Plan does not exist."})
        if plan.status in (OperationPlan.Status.EXECUTED, OperationPlan.Status.FAILED):
            return plan  # finished earlier: replay the stored result
        if plan.status != OperationPlan.Status.PROPOSED:
            raise Conflict({"detail": "Plan failed its dry-run and cannot execute."})
        if timezone.now() >= plan.expires_at:
            raise Conflict({"detail": "Plan has expired. Propose it again."})
        if plan.approved_at is None:
            raise Conflict({"detail": "Plan has not been approved."})

        _lock_rows(plan.operations)
        results = []
        try:
            with transaction.atomic():
                for raw in plan.operations:
                    apply_operation(raw["op"], validate_operation(raw))
                    results.append({"index": len(results), "status": "ok"})
        except APIException as exc:
            failed_at = len(results)
            results = [{"index": i, "status": "rolled_back"} for i in range(failed_at)]
            results.append(
                {
                    "index": failed_at,
                    "status": ERROR_KINDS.get(exc.status_code, "invalid"),
                    "detail": exc.detail,
                }
            )
            results += [
                {"index": i, "status": "skipped"}
                for i in range(failed_at + 1, len(plan.operations))
            ]
            plan.status = OperationPlan.Status.FAILED
        else:
            plan.status = OperationPlan.Status.EXECUTED

        plan.result = results
        plan.save(update_fields=["status", "result"])

    return plan