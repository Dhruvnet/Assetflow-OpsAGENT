from datetime import date, timedelta

import pytest
from django.utils import timezone

from inventory.models import Asset, CheckOut, Employee, OperationPlan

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