from datetime import timedelta

from django.db import transaction

from .models import JarBatch, MaintenanceTask


def _build_schedule_specs(batch: JarBatch) -> list[tuple[int, str, str]]:
    """Build (day_offset, task_type, notes) tuples tailored to ferment type."""
    target = max(1, batch.target_duration_days)
    category_name = batch.ferment_type.name.strip().lower()

    if category_name in {"sauerkraut", "kimchi"}:
        specs = [
            (
                day,
                "Burp CO2 & press submerged",
                "Release CO2 pressure and ensure solids stay beneath the brine.",
            )
            for day in range(1, min(5, target) + 1)
        ]
        if target >= 6:
            specs.append(
                (
                    target // 2,
                    "Midpoint brine & aroma check",
                    "Confirm clean lactic aroma, active bubbles, and brine coverage.",
                )
            )
        specs.append(
            (
                target,
                "Evaluate maturity & move to cold storage",
                "Taste for target tanginess and transfer jar to cold storage when ready.",
            )
        )
        return specs

    if category_name == "kombucha":
        specs = [
            (
                min(3, target),
                "Inspect SCOBY pellicle & culture health",
                "Verify healthy new pellicle formation with no fuzzy surface mold.",
            )
        ]
        if target >= 5:
            specs.append(
                (
                    max(4, target - 2),
                    "Taste test acidity & sweetness balance",
                    "Sample below the pellicle using a clean straw to gauge tartness.",
                )
            )
        specs.append(
            (
                target,
                "Bottle F1 tea or transfer to cold storage",
                "Reserve starter tea and bottle finished kombucha or chill.",
            )
        )
        return specs

    if category_name == "hot sauce":
        specs = [
            (
                day,
                "Burp airlock & swirl mash gently",
                "Vent fermentation gases and keep chili mash surfaces submerged.",
            )
            for day in range(1, min(5, target) + 1)
        ]
        if target >= 6:
            specs.append(
                (
                    target // 2,
                    "Check brine clarity & pH stability",
                    "Inspect surface activity and log intermediate pH if available.",
                )
            )
        specs.append(
            (
                target,
                "Blend, strain, or move mash to cold storage",
                "Evaluate final heat/acidity balance and finish processing.",
            )
        )
        return specs

    specs = [
        (
            1,
            "Initial fermentation activity check",
            "Confirm vessel seal, brine/liquid level, and early fermentation signs.",
        )
    ]
    if target >= 4:
        specs.append(
            (
                target // 2,
                "Midpoint culture & brine check",
                "Check aroma, surface clarity, and overall fermentation progress.",
            )
        )
    specs.append(
        (
            target,
            "Evaluate maturity & move to cold storage",
            "Verify target flavor and transition jar to cold storage or completion.",
        )
    )
    return specs


@transaction.atomic
def generate_maintenance_schedule(
    batch: JarBatch, *, replace_pending: bool = False
) -> list[MaintenanceTask]:
    """Generate recurring maintenance tasks idempotently from batch start_date and type."""
    if replace_pending:
        batch.maintenance_tasks.filter(
            status=MaintenanceTask.Status.PENDING,
            is_auto_generated=True,
        ).delete()

    if batch.status == JarBatch.Status.COMPLETED or batch.is_archived:
        return []

    existing_keys = set(
        batch.maintenance_tasks.values_list("task_type", "scheduled_date")
    )
    to_create = []
    for day_offset, task_type, notes in _build_schedule_specs(batch):
        scheduled_date = batch.start_date + timedelta(days=day_offset)
        key = (task_type, scheduled_date)
        if key in existing_keys:
            continue
        existing_keys.add(key)
        to_create.append(
            MaintenanceTask(
                batch=batch,
                task_type=task_type,
                scheduled_date=scheduled_date,
                status=MaintenanceTask.Status.PENDING,
                notes=notes,
                is_auto_generated=True,
            )
        )

    if not to_create:
        return []
    return MaintenanceTask.objects.bulk_create(to_create)
