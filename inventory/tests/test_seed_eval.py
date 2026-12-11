import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from inventory.models import Asset, CheckOut, Employee, OperationPlan


def snapshot():
    employees = list(
        Employee.objects.order_by("employee_code").values_list(
            "employee_code", "full_name", "is_active"
        )
    )
    assets = list(
        Asset.objects.order_by("asset_tag").values_list(
            "asset_tag", "name", "category", "status"
        )
    )
    open_checkouts = list(
        CheckOut.objects.filter(returned_at__isnull=True)
        .order_by("asset__asset_tag")
        .values_list("asset__asset_tag", "employee__employee_code")
    )
    closed_count = CheckOut.objects.filter(returned_at__isnull=False).count()
    return employees, assets, open_checkouts, closed_count


@pytest.mark.django_db
def test_two_resets_give_identical_data():
    call_command("seed_eval_data", "--reset")
    first = snapshot()
    call_command("seed_eval_data", "--reset")
    second = snapshot()

    assert first == second


@pytest.mark.django_db
def test_refuses_on_non_empty_without_reset():
    call_command("seed_eval_data", "--reset")

    with pytest.raises(CommandError):
        call_command("seed_eval_data")


@pytest.mark.django_db
def test_seed_contains_required_edge_cases():
    call_command("seed_eval_data", "--reset")

    # inactive employee
    assert Employee.objects.filter(is_active=False).exists()

    # duplicate first names
    amits = Employee.objects.filter(full_name__startswith="Amit").count()
    assert amits == 2

    # one employee at the 3-checkout limit
    at_limit = CheckOut.objects.filter(
        employee__employee_code="EMP004", returned_at__isnull=True
    ).count()
    assert at_limit == 3

    # overdue exists and every held asset is CHECKED_OUT
    assert Asset.objects.filter(status=Asset.Status.MAINTENANCE).count() == 1
    for tag in CheckOut.objects.filter(returned_at__isnull=True).values_list(
        "asset__asset_tag", flat=True
    ):
        assert Asset.objects.get(asset_tag=tag).status == Asset.Status.CHECKED_OUT


@pytest.mark.django_db
def test_reset_keeps_auth_users(django_user_model):
    django_user_model.objects.create_user(username="keepme", password="x")
    call_command("seed_eval_data", "--reset")

    assert django_user_model.objects.filter(username="keepme").exists()

@pytest.mark.django_db
def test_reset_clears_plans(django_user_model):
    call_command("seed_eval_data", "--reset")
    user = django_user_model.objects.create_user(username="planner", password="x")
    OperationPlan.objects.create(
        creator=user,
        status=OperationPlan.Status.PROPOSED,
        operations=[],
        dry_run=[],
        expires_at=timezone.now(),
    )

    call_command("seed_eval_data", "--reset")

    assert not OperationPlan.objects.exists()