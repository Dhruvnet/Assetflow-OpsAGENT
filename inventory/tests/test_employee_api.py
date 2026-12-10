from datetime import date, timedelta

import pytest

from inventory.models import Asset, Employee


def _emp(code, name, active=True):
    return Employee.objects.create(
        employee_code=code,
        full_name=name,
        email=f"{code.lower()}@example.com",
        is_active=active,
    )


@pytest.mark.django_db
def test_employee_search_partial_case_insensitive(api_client):
    _emp("EMP001", "Riya Sharma")
    _emp("EMP002", "Bob Smith")

    response = api_client.get("/api/v1/employees/?search=riy")

    assert response.status_code == 200
    assert [e["employee_code"] for e in response.data["results"]] == ["EMP001"]


@pytest.mark.django_db
def test_employee_search_returns_all_duplicate_names(api_client):
    _emp("EMP001", "Amit Shah")
    _emp("EMP002", "Amit Verma")
    _emp("EMP003", "Bob Smith")

    response = api_client.get("/api/v1/employees/?search=amit")

    codes = sorted(e["employee_code"] for e in response.data["results"])
    assert codes == ["EMP001", "EMP002"]


@pytest.mark.django_db
def test_employee_search_by_code_and_no_email_leak(api_client):
    _emp("EMP042", "Riya Sharma")

    response = api_client.get("/api/v1/employees/?search=EMP042")

    assert response.status_code == 200
    row = response.data["results"][0]
    assert row["employee_code"] == "EMP042"
    assert "email" not in row


@pytest.mark.django_db
def test_employee_list_requires_auth():
    from rest_framework.test import APIClient

    assert APIClient().get("/api/v1/employees/").status_code == 401


@pytest.mark.django_db
def test_asset_tag_filter_is_exact(api_client):
    for tag in ("CAM-003", "CAM-0030"):
        Asset.objects.create(
            asset_tag=tag,
            name="Sony",
            category=Asset.Category.CAMERA,
            purchase_date=date.today() - timedelta(days=10),
        )

    response = api_client.get("/api/v1/assets/?asset_tag=CAM-003")

    assert [a["asset_tag"] for a in response.data["results"]] == ["CAM-003"]