import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from django.db import close_old_connections
from django.utils import timezone
from rest_framework.test import APIClient

from inventory.models import Asset, CheckOut, Employee, OperationPlan
from inventory.services.plan import execute_plan

URL = "/api/v1/plans/"


def _asset(tag, status=Asset.Status.AVAILABLE):
    return Asset.objects.create(
        asset_tag=tag,
        name=tag,
        category=Asset.Category.CAMERA,
        status=status,
        purchase_date=date.today() - timedelta(days=10),
    )


def _emp(code, active=True):
    return Employee.objects.create(
        employee_code=code,
        full_name=code,
        email=f"{code.lower()}@example.com",
        is_active=active,
    )


def _due(days=7):
    return (timezone.now() + timedelta(days=days)).isoformat()


def _db_state():
    return (
        list(Asset.objects.order_by("asset_tag").values_list("asset_tag", "status")),
        list(
            CheckOut.objects.order_by("id").values_list(
                "id", "returned_at", "condition_note"
            )
        ),
    )


@pytest.fixture
def world(db):
    # CAM-001 held by EMP001; CAM-002 free; EMP002 active; EMP009 inactive.
    cam = _asset("CAM-001", Asset.Status.CHECKED_OUT)
    CheckOut.objects.create(
        asset=cam, employee=_emp("EMP001"), due_at=timezone.now() + timedelta(days=3)
    )
    _asset("CAM-002")
    _emp("EMP002")
    _emp("EMP009", active=False)


@pytest.mark.django_db
def test_dry_run_sees_earlier_ops_and_changes_nothing(api_client, world):
    before = _db_state()
    ops = [
        {"op": "return", "asset_tag": "CAM-001", "condition_note": "ok"},
        {"op": "checkout", "asset_tag": "CAM-001", "employee_code": "EMP002", "due_at": _due()},
    ]

    response = api_client.post(URL, {"operations": ops}, format="json")

    assert response.status_code == 201
    assert response.data["status"] == "PROPOSED"
    assert [r["status"] for r in response.data["results"]] == ["ok", "ok"]
    assert _db_state() == before
    plan = OperationPlan.objects.get(pk=response.data["plan_id"])
    assert plan.operations == ops
    assert plan.expires_at > timezone.now()


@pytest.mark.django_db
def test_failed_op_rejects_plan_and_skips_rest(api_client, world):
    before = _db_state()
    ops = [
        {"op": "checkout", "asset_tag": "CAM-002", "employee_code": "EMP002", "due_at": _due()},
        {"op": "checkout", "asset_tag": "CAM-001", "employee_code": "EMP002", "due_at": _due()},
        {"op": "return", "asset_tag": "CAM-001"},
    ]

    response = api_client.post(URL, {"operations": ops}, format="json")

    assert response.status_code == 201
    assert response.data["status"] == "REJECTED"
    assert [r["status"] for r in response.data["results"]] == ["ok", "conflict", "skipped"]
    assert _db_state() == before


@pytest.mark.parametrize(
    "op, kind",
    [
        ({"op": "checkout", "asset_tag": "CAM-002", "employee_code": "EMP002",
          "due_at": "2000-01-01T00:00:00Z"}, "invalid"),
        ({"op": "checkout", "asset_tag": "CAM-002", "employee_code": "EMP009",
          "due_at": _due()}, "invalid"),
        ({"op": "checkout", "asset_tag": "NOPE-999", "employee_code": "EMP002",
          "due_at": _due()}, "not_found"),
        ({"op": "return", "asset_tag": "CAM-002"}, "conflict"),
        ({"op": "delete", "asset_tag": "CAM-002"}, "invalid"),
    ],
)
@pytest.mark.django_db
def test_single_op_error_kinds(api_client, world, op, kind):
    response = api_client.post(URL, {"operations": [op]}, format="json")

    assert response.status_code == 201
    assert response.data["results"][0]["status"] == kind


@pytest.mark.parametrize("count", [0, 7])
@pytest.mark.django_db
def test_operation_count_limits(api_client, world, count):
    ops = [{"op": "return", "asset_tag": "CAM-001"}] * count

    response = api_client.post(URL, {"operations": ops}, format="json")

    assert response.status_code == 400
    assert OperationPlan.objects.count() == 0
    

# ============================================================
# Execute (B6)
# ============================================================


def _propose(client, ops):
    response = client.post(URL, {"operations": ops}, format="json")
    assert response.data["status"] == "PROPOSED"
    return response.data["plan_id"]


def _exec_url(plan_id):
    return f"{URL}{plan_id}/execute/"


def _checkout_op(tag="CAM-002", code="EMP002"):
    return {"op": "checkout", "asset_tag": tag, "employee_code": code, "due_at": _due()}

def _approve(client, plan_id, ref="test"):
    return client.post(f"{URL}{plan_id}/approve/", {"approval_ref": ref}, format="json")


def _client(django_user_model, name, is_staff):
    client = APIClient()
    client.force_authenticate(
        django_user_model.objects.create_user(username=name, password="x", is_staff=is_staff)
    )
    return client

@pytest.mark.django_db
def test_execute_applies_once_and_replays(api_client, approver_client, world):
    plan_id = _propose(api_client, [_checkout_op()])
    assert _approve(approver_client, plan_id).status_code == 200

    first = api_client.post(_exec_url(plan_id), format="json")
    second = api_client.post(_exec_url(plan_id), format="json")

    assert first.status_code == second.status_code == 200
    assert first.data == second.data
    assert first.data["status"] == "EXECUTED"
    assert CheckOut.objects.filter(
        asset__asset_tag="CAM-002", returned_at__isnull=True
    ).count() == 1


@pytest.mark.django_db
def test_mid_plan_failure_rolls_back_everything(api_client, approver_client, world):
    plan_id = _propose(
        api_client,
        [{"op": "return", "asset_tag": "CAM-001"}, _checkout_op()],
    )
    assert _approve(approver_client, plan_id).status_code == 200
    # World changes between approval and execute.
    Asset.objects.filter(asset_tag="CAM-002").update(status=Asset.Status.MAINTENANCE)
    before = _db_state()

    response = api_client.post(_exec_url(plan_id), format="json")

    assert response.status_code == 409
    assert response.data["status"] == "FAILED"
    assert [r["status"] for r in response.data["results"]] == ["rolled_back", "conflict"]
    assert _db_state() == before


@pytest.mark.django_db
def test_expired_plan_rejected(api_client, approver_client, world):
    plan_id = _propose(api_client, [_checkout_op()])
    assert _approve(approver_client, plan_id).status_code == 200
    OperationPlan.objects.filter(pk=plan_id).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    before = _db_state()

    response = api_client.post(_exec_url(plan_id), format="json")

    assert response.status_code == 409
    assert _db_state() == before
    assert OperationPlan.objects.get(pk=plan_id).status == "PROPOSED"


@pytest.mark.django_db
def test_rejected_plan_cannot_execute(api_client, world):
    response = api_client.post(
        URL, {"operations": [{"op": "return", "asset_tag": "CAM-002"}]}, format="json"
    )
    assert response.data["status"] == "REJECTED"

    assert api_client.post(_exec_url(response.data["plan_id"])).status_code == 409


@pytest.mark.django_db
def test_other_users_or_unknown_plan_is_404(api_client, world, django_user_model):
    other = django_user_model.objects.create_user(username="other", password="x")
    plan = OperationPlan.objects.create(
        creator=other,
        status=OperationPlan.Status.PROPOSED,
        operations=[_checkout_op()],
        dry_run=[],
        expires_at=timezone.now() + timedelta(minutes=10),
        approved_at=timezone.now(),
    )

    assert api_client.post(_exec_url(plan.id)).status_code == 404
    assert api_client.post(_exec_url(uuid.uuid4())).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_concurrent_plans_for_one_asset_one_succeeds(django_user_model):
    user = django_user_model.objects.create_user(username="ops", password="x")
    _asset("CAM-050")
    _emp("EMP050")
    _emp("EMP051")
    plans = [
        OperationPlan.objects.create(
            creator=user,
            status=OperationPlan.Status.PROPOSED,
            operations=[_checkout_op("CAM-050", code)],
            dry_run=[],
            expires_at=timezone.now() + timedelta(minutes=10),
            approved_at=timezone.now(),   # <-- add
        )
        for code in ("EMP050", "EMP051")
    ]

    def run(plan):
        close_old_connections()
        try:
            return execute_plan(user=user, plan_id=plan.id).status
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(run, plans))

    assert statuses == ["EXECUTED", "FAILED"]
    assert CheckOut.objects.filter(
        asset__asset_tag="CAM-050", returned_at__isnull=True
    ).count() == 1
    

# ============================================================
# Approval
# ============================================================


@pytest.mark.django_db
def test_unapproved_plan_cannot_execute(api_client, world):
    plan_id = _propose(api_client, [_checkout_op()])
    before = _db_state()

    assert api_client.post(_exec_url(plan_id)).status_code == 409
    assert _db_state() == before
    assert OperationPlan.objects.get(pk=plan_id).status == "PROPOSED"


@pytest.mark.django_db
def test_creator_and_non_staff_cannot_approve(api_client, world, django_user_model):
    plan_id = _propose(api_client, [_checkout_op()])
    non_staff = _client(django_user_model, "emp", is_staff=False)

    assert _approve(api_client, plan_id).status_code == 403
    assert _approve(non_staff, plan_id).status_code == 403
    assert OperationPlan.objects.get(pk=plan_id).approved_at is None


@pytest.mark.django_db
def test_approve_is_idempotent_and_then_executes(
    api_client, approver_client, world, django_user_model
):
    plan_id = _propose(api_client, [_checkout_op()])
    second_approver = _client(django_user_model, "approver2", is_staff=True)

    first = _approve(approver_client, plan_id, "slack:U1")
    again = _approve(second_approver, plan_id, "slack:U2")

    assert first.status_code == again.status_code == 200
    assert first.data == again.data
    assert api_client.post(_exec_url(plan_id)).status_code == 200
    plan = OperationPlan.objects.get(pk=plan_id)
    assert plan.status == "EXECUTED"
    assert plan.approved_by.username == "approver"
    assert plan.approval_ref == "slack:U1"


@pytest.mark.django_db
def test_cannot_approve_expired_rejected_or_unknown(api_client, approver_client, world):
    expired = _propose(api_client, [_checkout_op()])
    OperationPlan.objects.filter(pk=expired).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    rejected = api_client.post(
        URL, {"operations": [{"op": "return", "asset_tag": "CAM-002"}]}, format="json"
    ).data["plan_id"]

    assert _approve(approver_client, expired).status_code == 409
    assert _approve(approver_client, rejected).status_code == 409
    assert _approve(approver_client, uuid.uuid4()).status_code == 404
    


def _approve_as(client, plan_id, ref, requested_by):
    return client.post(
        f"{URL}{plan_id}/approve/",
        {"approval_ref": ref, "requested_by_ref": requested_by},
        format="json",
    )


@pytest.mark.django_db
def test_requester_cannot_approve_own_plan(api_client, approver_client, world):
    plan_id = _propose(api_client, [_checkout_op()])

    assert _approve_as(approver_client, plan_id, "slack:U1", "slack:U1").status_code == 403
    assert OperationPlan.objects.get(pk=plan_id).approved_at is None
    assert api_client.post(_exec_url(plan_id)).status_code == 409


@pytest.mark.django_db
def test_requester_ref_stored_and_blocked_after_other_approval(
    api_client, approver_client, world
):
    plan_id = _propose(api_client, [_checkout_op()])

    assert _approve_as(approver_client, plan_id, "slack:U2", "slack:U1").status_code == 200
    assert OperationPlan.objects.get(pk=plan_id).requested_by_ref == "slack:U1"
    # requester must not get a 200 just because someone else approved first
    assert _approve_as(approver_client, plan_id, "slack:U1", "slack:U1").status_code == 403