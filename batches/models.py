from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from .calculations import calculate_batch_ratios

MAX_JAR_CAPACITY_ML = Decimal("100000.00")
MAX_DURATION_DAYS = 3650


class FermentType(models.Model):
    """Standard fermentation category managed as reference data."""

    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    default_cadence = models.CharField(
        max_length=100,
        blank=True,
        help_text="e.g. Daily burp · 14–28d",
    )
    recommended_vessel = models.CharField(
        max_length=100,
        blank=True,
        help_text="e.g. Glass mason jar",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "ferment_types"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                name="unique_ci_ferment_type_name",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class RatioTemplate(models.Model):
    """Standard salt and sugar ratio preset linked to a FermentType."""

    ferment_type = models.ForeignKey(
        FermentType,
        on_delete=models.CASCADE,
        related_name="ratio_templates",
    )
    name = models.CharField(max_length=100)
    salt_ratio = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("100.00"))],
        help_text="Salt percentage by weight/volume (0–100%).",
    )
    sugar_ratio = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("100.00"))],
        help_text="Sugar percentage by weight/volume (0–100%).",
    )
    default_duration_days = models.PositiveIntegerField(
        default=14,
        validators=[MinValueValidator(0), MaxValueValidator(MAX_DURATION_DAYS)],
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "ratio_templates"
        ordering = ["ferment_type__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["ferment_type", "name"],
                name="unique_template_per_ferment_type",
            ),
            models.UniqueConstraint(
                "ferment_type",
                Lower("name"),
                name="unique_ci_template_per_ferment_type",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(salt_ratio__isnull=False)
                    | models.Q(sugar_ratio__isnull=False)
                ),
                name="ratio_template_requires_ratio",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(salt_ratio__isnull=True)
                    | (models.Q(salt_ratio__gte=0) & models.Q(salt_ratio__lte=100))
                ),
                name="ratio_template_salt_range",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(sugar_ratio__isnull=True)
                    | (models.Q(sugar_ratio__gte=0) & models.Q(sugar_ratio__lte=100))
                ),
                name="ratio_template_sugar_range",
            ),
            models.CheckConstraint(
                condition=models.Q(default_duration_days__lte=MAX_DURATION_DAYS),
                name="ratio_template_duration_max",
            ),
        ]

    def clean(self):
        super().clean()
        if self.salt_ratio is None and self.sugar_ratio is None:
            raise ValidationError(
                "Provide at least a salt ratio or a sugar ratio percentage for a template."
            )

    def ratio_summary(self) -> str:
        parts = []
        if self.salt_ratio is not None:
            parts.append(f"{self.salt_ratio}% salt")
        if self.sugar_ratio is not None:
            parts.append(f"{self.sugar_ratio}% sugar")
        return " · ".join(parts) if parts else "Custom"

    def __str__(self) -> str:
        return f"{self.ferment_type.name} — {self.name} ({self.ratio_summary()})"


class JarBatch(models.Model):
    """Owner-scoped fermentation batch and jar vessel record."""

    class Status(models.TextChoices):
        FERMENTING = "FERMENTING", "Fermenting"
        COLD_STORAGE = "COLD STORAGE", "Cold Storage"
        COMPLETED = "COMPLETED", "Completed"

    VESSEL_CHOICES = [
        ("Glass Mason Jar", "Glass Mason Jar"),
        ("Ceramic Crock", "Ceramic Crock"),
        ("Airlock Glass Jar", "Airlock Glass Jar"),
        ("Wide-Mouth Brew Jar", "Wide-Mouth Brew Jar"),
        ("Food-Grade Stoneware", "Food-Grade Stoneware"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="jar_batches",
    )
    ferment_type = models.ForeignKey(
        FermentType,
        on_delete=models.PROTECT,
        related_name="jar_batches",
    )
    ratio_template = models.ForeignKey(
        RatioTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="jar_batches",
    )
    jar_id = models.CharField(
        max_length=50,
        help_text="Unique jar label in your inventory, e.g. JAR-01 or KRAUT-A.",
    )
    batch_name = models.CharField(
        max_length=120,
        blank=True,
        help_text="Optional descriptive batch title, e.g. Autumn Caraway Kraut.",
    )
    jar_capacity = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[
            MinValueValidator(Decimal("0.01")),
            MaxValueValidator(MAX_JAR_CAPACITY_ML),
        ],
        help_text="Total jar volume in mL (must be greater than 0).",
    )
    vessel_material = models.CharField(
        max_length=50,
        choices=VESSEL_CHOICES,
        default="Glass Mason Jar",
    )
    start_date = models.DateField(default=timezone.localdate)
    target_duration_days = models.PositiveIntegerField(
        default=14,
        validators=[MinValueValidator(0), MaxValueValidator(MAX_DURATION_DAYS)],
    )
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.FERMENTING,
    )
    salt_ratio = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("100.00"))],
        help_text="Applied salt percentage (0–100%).",
    )
    sugar_ratio = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("100.00"))],
        help_text="Applied sugar percentage (0–100%).",
    )
    ingredients_notes = models.TextField(
        blank=True,
        help_text="Produce weights, aromatics, spices, starter culture source, or prep notes.",
    )
    completion_date = models.DateField(
        null=True,
        blank=True,
        help_text="Required when marking a batch Completed.",
    )
    is_archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "jar_batches"
        ordering = ["is_archived", "-start_date", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "jar_id"],
                name="unique_user_jar_id",
            ),
            models.CheckConstraint(
                condition=models.Q(jar_capacity__gt=0),
                name="jar_capacity_gt_zero",
            ),
            models.CheckConstraint(
                condition=models.Q(jar_capacity__lte=MAX_JAR_CAPACITY_ML),
                name="jar_capacity_max",
            ),
            models.CheckConstraint(
                condition=models.Q(target_duration_days__gte=0),
                name="target_duration_non_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(target_duration_days__lte=MAX_DURATION_DAYS),
                name="target_duration_max",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["FERMENTING", "COLD STORAGE", "COMPLETED"]),
                name="valid_batch_status",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(salt_ratio__isnull=True)
                    | (models.Q(salt_ratio__gte=0) & models.Q(salt_ratio__lte=100))
                ),
                name="jar_batch_salt_range",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(sugar_ratio__isnull=True)
                    | (models.Q(sugar_ratio__gte=0) & models.Q(sugar_ratio__lte=100))
                ),
                name="jar_batch_sugar_range",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="COMPLETED", completion_date__isnull=False)
                    | (~models.Q(status="COMPLETED") & models.Q(completion_date__isnull=True))
                ),
                name="jar_batch_completion_date_status_rule",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(completion_date__isnull=True)
                    | models.Q(completion_date__gte=models.F("start_date"))
                ),
                name="jar_batch_completion_after_start",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        today = timezone.localdate()

        jar_id = (self.jar_id or "").strip()
        if not jar_id:
            errors["jar_id"] = "Enter a unique jar identifier (e.g. JAR-01)."
        elif self.user_id:
            # BR-03: jar_id must be unique per owner (case-insensitive)
            existing = JarBatch.objects.filter(
                user_id=self.user_id,
                jar_id__iexact=jar_id,
            )
            if self.pk:
                existing = existing.exclude(pk=self.pk)
            if existing.exists():
                errors["jar_id"] = (
                    f"You already have a batch using jar ID '{jar_id}'. Choose another label."
                )

        if self.jar_capacity is not None:
            if self.jar_capacity <= 0:
                errors["jar_capacity"] = "Jar capacity must be greater than zero."
            elif self.jar_capacity > MAX_JAR_CAPACITY_ML:
                errors["jar_capacity"] = (
                    f"Jar capacity cannot exceed {MAX_JAR_CAPACITY_ML:.0f} mL."
                )

        if self.target_duration_days is not None and (
            self.target_duration_days < 0 or self.target_duration_days > MAX_DURATION_DAYS
        ):
            errors["target_duration_days"] = (
                f"Target duration must be between 0 and {MAX_DURATION_DAYS} days."
            )

        if self.salt_ratio is not None and (
            self.salt_ratio < Decimal("0") or self.salt_ratio > Decimal("100")
        ):
            errors["salt_ratio"] = "Salt percentage must be between 0% and 100%."

        if self.sugar_ratio is not None and (
            self.sugar_ratio < Decimal("0") or self.sugar_ratio > Decimal("100")
        ):
            errors["sugar_ratio"] = "Sugar percentage must be between 0% and 100%."

        # BR-05: Ratio template must belong to the selected ferment type
        if (
            self.ratio_template_id
            and self.ferment_type_id
            and self.ratio_template.ferment_type_id != self.ferment_type_id
        ):
            errors["ratio_template"] = (
                f"'{self.ratio_template.name}' belongs to "
                f"{self.ratio_template.ferment_type.name}, not {self.ferment_type.name}."
            )

        if self.start_date and self.start_date > today:
            errors["start_date"] = "Start date cannot be in the future."

        if self.completion_date and self.completion_date > today:
            errors["completion_date"] = "Completion date cannot be in the future."

        # BR-09: Completion date required only when COMPLETED and must be >= start_date
        if self.status == self.Status.COMPLETED and not self.completion_date:
            errors["completion_date"] = (
                "Completion / bottling date is required when marking a batch Completed."
            )
        elif self.status != self.Status.COMPLETED and self.completion_date:
            errors["completion_date"] = (
                "Clear the completion date unless the batch status is Completed."
            )
        elif (
            self.completion_date
            and self.start_date
            and self.completion_date < self.start_date
        ):
            errors["completion_date"] = (
                "Completion date cannot be earlier than the start date."
            )

        if errors:
            raise ValidationError(errors)

    @property
    def display_title(self) -> str:
        return self.batch_name or f"{self.ferment_type.name} ({self.jar_id})"

    @property
    def elapsed_days(self) -> int:
        end_date = (
            self.completion_date
            if self.status == self.Status.COMPLETED and self.completion_date
            else timezone.localdate()
        )
        return max(0, (end_date - self.start_date).days)

    @property
    def remaining_days(self) -> int:
        return max(0, self.target_duration_days - self.elapsed_days)

    @property
    def progress_percent(self) -> int:
        if self.target_duration_days == 0:
            return 100
        return min(100, round((self.elapsed_days / self.target_duration_days) * 100))

    @property
    def target_ready_date(self):
        return self.start_date + timedelta(days=self.target_duration_days)

    @property
    def is_ready_for_transition(self) -> bool:
        return (
            self.status == self.Status.FERMENTING
            and self.elapsed_days >= self.target_duration_days
        )

    @property
    def ratio_breakdown(self) -> dict:
        return calculate_batch_ratios(
            jar_capacity_ml=self.jar_capacity,
            salt_ratio=self.salt_ratio,
            sugar_ratio=self.sugar_ratio,
        )

    def __str__(self) -> str:
        return f"{self.jar_id} — {self.ferment_type.name} ({self.get_status_display()})"


class MaintenanceTask(models.Model):
    """Scheduled or ad-hoc maintenance action associated with a JarBatch."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        COMPLETED = "COMPLETED", "Completed"

    batch = models.ForeignKey(
        JarBatch,
        on_delete=models.CASCADE,
        related_name="maintenance_tasks",
    )
    task_type = models.CharField(
        max_length=100,
        help_text="Action such as Burp CO2, Feed culture, or Move to cold storage.",
    )
    scheduled_date = models.DateField()
    completed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    notes = models.TextField(blank=True)
    is_auto_generated = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "maintenance_tasks"
        ordering = ["scheduled_date", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=["PENDING", "COMPLETED"]),
                name="valid_maintenance_task_status",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="COMPLETED", completed_at__isnull=False)
                    | models.Q(status="PENDING", completed_at__isnull=True)
                ),
                name="maintenance_task_completed_at_status_rule",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        self.task_type = (self.task_type or "").strip()
        if not self.task_type:
            errors["task_type"] = "Enter a maintenance task description."

        if (
            self.batch_id
            and self.scheduled_date
            and self.batch.start_date
            and self.scheduled_date < self.batch.start_date
        ):
            errors["scheduled_date"] = (
                "Scheduled date cannot be earlier than the batch start date."
            )

        if self.status == self.Status.COMPLETED and not self.completed_at:
            errors["completed_at"] = (
                "Completion timestamp is required when marking a task Completed."
            )
        elif self.status == self.Status.PENDING and self.completed_at is not None:
            errors["completed_at"] = (
                "Pending tasks cannot have a completion timestamp."
            )

        if errors:
            raise ValidationError(errors)

    @property
    def is_overdue(self) -> bool:
        return (
            self.status == self.Status.PENDING
            and self.scheduled_date < timezone.localdate()
        )

    @property
    def is_due_today(self) -> bool:
        return (
            self.status == self.Status.PENDING
            and self.scheduled_date == timezone.localdate()
        )

    def __str__(self) -> str:
        return f"{self.batch.jar_id} · {self.task_type} ({self.scheduled_date})"


class InspectionLog(models.Model):
    """Periodic pH, flavor, visual inspection, and bottling record for a JarBatch."""

    batch = models.ForeignKey(
        JarBatch,
        on_delete=models.CASCADE,
        related_name="inspection_logs",
    )
    inspection_date = models.DateField(default=timezone.localdate)
    ph_reading = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00")), MaxValueValidator(Decimal("14.00"))],
        help_text="Optional pH meter/strip reading (0.00–14.00).",
    )
    flavor_profile = models.CharField(
        max_length=255,
        blank=True,
        help_text="e.g. Bright, tangy, crisp, mildly effervescent",
    )
    visual_notes = models.TextField(
        blank=True,
        help_text="Brine clarity, bubble activity, pellicle health, or surface notes.",
    )
    bottling_date = models.DateField(
        null=True,
        blank=True,
        help_text="Required when marking this inspection as final / bottled.",
    )
    is_final = models.BooleanField(
        default=False,
        help_text="Check if this is the final tasting/bottling inspection.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inspection_logs"
        ordering = ["-inspection_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(ph_reading__isnull=True)
                    | (models.Q(ph_reading__gte=0) & models.Q(ph_reading__lte=14))
                ),
                name="inspection_ph_range",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        today = timezone.localdate()

        self.flavor_profile = (self.flavor_profile or "").strip()
        self.visual_notes = (self.visual_notes or "").strip()

        if self.inspection_date:
            if self.inspection_date > today:
                errors["inspection_date"] = "Inspection date cannot be in the future."
            elif (
                self.batch_id
                and self.batch.start_date
                and self.inspection_date < self.batch.start_date
            ):
                errors["inspection_date"] = (
                    "Inspection date cannot be earlier than the batch start date."
                )

        if self.ph_reading is not None and (
            self.ph_reading < Decimal("0.00") or self.ph_reading > Decimal("14.00")
        ):
            errors["ph_reading"] = "pH reading must be between 0.00 and 14.00."

        if self.bottling_date:
            if self.bottling_date > today:
                errors["bottling_date"] = "Bottling date cannot be in the future."
            elif (
                self.batch_id
                and self.batch.start_date
                and self.bottling_date < self.batch.start_date
            ):
                errors["bottling_date"] = (
                    "Bottling date cannot be earlier than the batch start date."
                )

        if self.is_final and not self.bottling_date:
            errors["bottling_date"] = (
                "Bottling date is required when marking a final inspection."
            )

        if (
            self.ph_reading is None
            and not self.flavor_profile
            and not self.visual_notes
        ):
            errors["__all__"] = (
                "Record at least a pH reading, flavor profile, or visual observation."
            )

        if errors:
            raise ValidationError(errors)

    def __str__(self) -> str:
        return f"{self.batch.jar_id} · Inspection ({self.inspection_date})"
