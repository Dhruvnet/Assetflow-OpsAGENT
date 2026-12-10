from datetime import timedelta

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from inventory.models import Asset, CheckOut, Employee, OverdueNotice

# (code, full_name, is_active)
EMPLOYEES = [
    ("EMP001", "Riya Sharma", True),
    ("EMP002", "Amit Shah", True),
    ("EMP003", "Amit Verma", True),
    ("EMP004", "Neha Kapoor", True),
    ("EMP005", "Karan Mehta", False),
    ("EMP006", "Priya Nair", True),
    ("EMP007", "Riya Desai", True),
    ("EMP008", "Sam Fernandes", True),
]

# (tag, name, category)
ASSETS = [
    ("CAM-001", "Sony A7 III", Asset.Category.CAMERA),
    ("CAM-002", "Canon EOS R6", Asset.Category.CAMERA),
    ("CAM-003", "Sony FX3", Asset.Category.CAMERA),
    ("CAM-004", "Canon EOS R5", Asset.Category.CAMERA),
    ("LAP-001", "Dell XPS 15", Asset.Category.LAPTOP),
    ("LAP-002", "MacBook Pro 14", Asset.Category.LAPTOP),
    ("LAP-003", "ThinkPad X1 Carbon", Asset.Category.LAPTOP),
    ("LAP-004", "MacBook Air 13", Asset.Category.LAPTOP),
    ("SEN-001", "Temperature Sensor Rig", Asset.Category.SENSOR),
    ("SEN-002", "Humidity Sensor Rig", Asset.Category.SENSOR),
    ("VEH-001", "Delivery Van 1", Asset.Category.VEHICLE),
    ("VEH-002", "Delivery Van 2", Asset.Category.VEHICLE),
]

# (asset_tag, employee_code, kind)
CHECKOUTS = [
    ("LAP-001", "EMP004", "HELD"),
    ("LAP-002", "EMP004", "HELD"),
    ("SEN-001", "EMP004", "HELD"),
    ("CAM-003", "EMP001", "OVERDUE"),
    ("VEH-001", "EMP002", "OVERDUE"),
    ("SEN-002", "EMP006", "HELD"),
    ("LAP-003", "EMP006", "RETURNED"),
]

MAINTENANCE_TAGS = {"CAM-004"}


class Command(BaseCommand):
    help = (
        "Seed a deterministic evaluation dataset. Refuses to run on a "
        "non-empty business schema unless --reset is passed."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete all business data before seeding. Auth users are kept.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        has_data = (
            Asset.objects.exists()
            or Employee.objects.exists()
            or CheckOut.objects.exists()
        )
        if has_data and not options["reset"]:
            raise CommandError("Business tables are not empty. Re-run with --reset.")
        if options["reset"]:
            self._wipe()

        now = timezone.now()
        purchase_date = now.date() - timedelta(days=180)

        employees = {
            code: Employee.objects.create(
                employee_code=code,
                full_name=name,
                email=f"{code.lower()}@example.com",
                is_active=active,
            )
            for code, name, active in EMPLOYEES
        }
        assets = {
            tag: Asset.objects.create(
                asset_tag=tag,
                name=name,
                category=category,
                purchase_date=purchase_date,
            )
            for tag, name, category in ASSETS
        }

        for tag, code, kind in CHECKOUTS:
            self._create_checkout(assets[tag], employees[code], kind, now)

        for tag in MAINTENANCE_TAGS:
            Asset.objects.filter(asset_tag=tag).update(
                status=Asset.Status.MAINTENANCE
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Eval seed complete: {len(EMPLOYEES)} employees, "
                f"{len(ASSETS)} assets, {len(CHECKOUTS)} checkouts."
            )
        )

    def _wipe(self):
        # FKs are PROTECT, so delete children first.
        try:
            apps.get_model("inventory", "OperationPlan").objects.all().delete()
        except LookupError:
            pass  # model arrives in B5
        OverdueNotice.objects.all().delete()
        CheckOut.objects.all().delete()
        Asset.objects.all().delete()
        Employee.objects.all().delete()

    def _create_checkout(self, asset, employee, kind, now):
        if kind == "HELD":
            checked_out_at = now - timedelta(days=2)
            due_at = now + timedelta(days=7)
            returned_at = None
            status = Asset.Status.CHECKED_OUT
        elif kind == "OVERDUE":
            checked_out_at = now - timedelta(days=10)
            due_at = now - timedelta(days=3)
            returned_at = None
            status = Asset.Status.CHECKED_OUT
        elif kind == "RETURNED":
            checked_out_at = now - timedelta(days=10)
            due_at = now - timedelta(days=3)
            returned_at = now - timedelta(days=5)
            status = Asset.Status.AVAILABLE
        else:
            raise CommandError(f"Unknown checkout kind: {kind}")

        checkout = CheckOut.objects.create(
            asset=asset,
            employee=employee,
            due_at=due_at,
            returned_at=returned_at,
            condition_note=f"Eval seed: {kind}",
        )
        # checked_out_at is auto_now_add, so backdate with update().
        CheckOut.objects.filter(pk=checkout.pk).update(
            checked_out_at=checked_out_at
        )
        Asset.objects.filter(pk=asset.pk).update(status=status)