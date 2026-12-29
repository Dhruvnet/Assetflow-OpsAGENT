import uuid
from datetime import date, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from inventory.models import Asset, CheckOut, Employee

pytestmark = pytest.mark.django_db

WRITES = [
    "/api/v1/assets/",
    "/api/v1/checkouts/",
    "/api/v1/checkouts/1/return/",
    "/api/v1/plans/",
    f"/api/v1/plans/{uuid.uuid4()}/execute/",
    f"/api/v1/plans/{uuid.uuid4()}/approve/",
]
OTHERS_READS = [
    "/api/v1/employees/?search=a",
    "/api/v1/reports/overdue/",
    "/api/v1/employees/EMP002/summary/",
    "/api/v1/employees/EMP002/checkouts/",
    "/api/v1/slack-users/",
]
OWN_READS = [
    "/api/v1/assets/",
    "/api/v1/employees/EMP001/summary/",
    "/api/v1/employees/EMP001/checkouts/",
]


@pytest.fixture
def roles(django_user_model):
    """Riya (EMP001) is a linked employee holding CAM-001; Amit holds CAM-002."""
    riya_user = django_user_model.objects.create_user(username="riya", password="x")
    riya = Employee.objects.create(
        employee_code="EMP001", full_name="Riya Sharma",
        email="emp001@example.com", user=riya_user,
    )
    amit = Employee.objects.create(
        employee_code="EMP002", full_name="Amit Shah", email="emp002@example.com"
    )
    due = timezone.now() + timedelta(days=3)
    held = {}
    for tag, holder in (("CAM-001", riya), ("CAM-002", amit)):
        held[tag] = Asset.objects.create(
            asset_tag=tag, name=tag, category=Asset.Category.CAMERA,
            status=Asset.Status.CHECKED_OUT,
            purchase_date=date.today() - timedelta(days=10),
        )
        CheckOut.objects.create(asset=held[tag], employee=holder, due_at=due)

    client = APIClient()
    client.force_authenticate(user=riya_user)
    return client, held["CAM-001"], held["CAM-002"]


@pytest.mark.parametrize("url", WRITES)
def test_employee_cannot_write(roles, url):
    client, _, _ = roles
    assert client.post(url, {}, format="json").status_code == 403


@pytest.mark.parametrize("url", OTHERS_READS)
def test_employee_cannot_read_others(roles, url):
    client, _, _ = roles
    assert client.get(url).status_code == 403


@pytest.mark.parametrize("url", OWN_READS)
def test_employee_can_read_own(roles, url):
    client, _, _ = roles
    assert client.get(url).status_code == 200


def test_asset_detail_hides_other_holders(roles):
    client, mine, theirs = roles

    assert client.get(f"/api/v1/assets/{mine.id}/").data["current_holder"][
        "employee_code"
    ] == "EMP001"
    assert client.get(f"/api/v1/assets/{theirs.id}/").data["current_holder"] is None


def test_staff_sees_every_holder(roles, api_client):
    _, _, theirs = roles

    assert api_client.get(f"/api/v1/assets/{theirs.id}/").data["current_holder"][
        "employee_code"
    ] == "EMP002"


def test_unlinked_non_staff_user_is_forbidden(django_user_model):
    client = APIClient()
    client.force_authenticate(
        user=django_user_model.objects.create_user(username="nobody", password="x")
    )
    assert client.get("/api/v1/assets/").status_code == 403