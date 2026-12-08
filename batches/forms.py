from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from accounts.forms import apply_control_classes

from .models import FermentType, InspectionLog, JarBatch, MaintenanceTask, RatioTemplate

MAX_JAR_CAPACITY_ML = Decimal("100000.00")
MAX_DURATION_DAYS = 3650


class RatioCalculatorForm(forms.Form):
    """Interactive form for calculating brine salt, sugar, and jar working volumes."""

    ratio_template = forms.ModelChoiceField(
        queryset=RatioTemplate.objects.select_related("ferment_type").filter(
            is_active=True, ferment_type__is_active=True
        ),
        required=False,
        empty_label="Custom ratio (enter percentages below)",
        label="Load a standard template (optional)",
    )
    jar_capacity = forms.DecimalField(
        min_value=Decimal("10.00"),
        max_digits=10,
        decimal_places=2,
        initial=Decimal("1000.00"),
        label="Jar capacity (mL)",
        help_text="Total nominal volume of the vessel in milliliters (e.g. 1000 for 1 L).",
    )
    headspace_percent = forms.DecimalField(
        min_value=Decimal("0.00"),
        max_value=Decimal("50.00"),
        max_digits=5,
        decimal_places=2,
        initial=Decimal("15.00"),
        label="Headspace allowance (%)",
        help_text="Recommended 10–20% headspace for CO₂ expansion and weights.",
    )
    produce_weight_g = forms.DecimalField(
        min_value=Decimal("0.00"),
        max_digits=10,
        decimal_places=2,
        required=False,
        initial=Decimal("0.00"),
        label="Produce / solid ingredient weight (g, optional)",
        help_text="Include solid vegetable weight when calculating total salt across produce + brine.",
    )
    salt_ratio = forms.DecimalField(
        min_value=Decimal("0.00"),
        max_value=Decimal("100.00"),
        max_digits=5,
        decimal_places=2,
        required=False,
        label="Salt percentage (%)",
    )
    sugar_ratio = forms.DecimalField(
        min_value=Decimal("0.00"),
        max_value=Decimal("100.00"),
        max_digits=5,
        decimal_places=2,
        required=False,
        label="Sugar percentage (%)",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_control_classes(self.fields)

    def clean(self):
        cleaned_data = super().clean()
        template = cleaned_data.get("ratio_template")
        salt_ratio = cleaned_data.get("salt_ratio")
        sugar_ratio = cleaned_data.get("sugar_ratio")

        if template:
            if salt_ratio is None and template.salt_ratio is not None:
                cleaned_data["salt_ratio"] = template.salt_ratio
            if sugar_ratio is None and template.sugar_ratio is not None:
                cleaned_data["sugar_ratio"] = template.sugar_ratio

        if (
            cleaned_data.get("salt_ratio") is None
            and cleaned_data.get("sugar_ratio") is None
        ):
            raise ValidationError(
                "Enter a salt percentage, a sugar percentage, or select a ratio template."
            )
        return cleaned_data


class FermentTypeForm(forms.ModelForm):
    """Administrator form for creating or updating standard ferment categories."""

    class Meta:
        model = FermentType
        fields = (
            "name",
            "description",
            "default_cadence",
            "recommended_vessel",
            "is_active",
        )
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. Ginger Bug"}),
            "description": forms.Textarea(
                attrs={"rows": 3, "placeholder": "Describe the fermentation style and baseline."}
            ),
            "default_cadence": forms.TextInput(
                attrs={"placeholder": "e.g. Daily feed · 5–7d"}
            ),
            "recommended_vessel": forms.TextInput(
                attrs={"placeholder": "e.g. Glass mason jar"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != "is_active":
                apply_control_classes({name: field})
            else:
                field.widget.attrs["class"] = "form-check-input"

    def clean_name(self) -> str:
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError("Enter a ferment category name.")
        existing = FermentType.objects.filter(name__iexact=name)
        if self.instance and self.instance.pk:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise ValidationError(
                f"A ferment category named '{name}' already exists (case-insensitive)."
            )
        return name


class RatioTemplateForm(forms.ModelForm):
    """Administrator form for creating or updating standard salt/sugar ratio presets."""

    class Meta:
        model = RatioTemplate
        fields = (
            "ferment_type",
            "name",
            "salt_ratio",
            "sugar_ratio",
            "default_duration_days",
            "is_active",
        )
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. 2.5% Spicy Radish Brine"}),
            "salt_ratio": forms.NumberInput(attrs={"step": "0.01", "min": "0", "max": "100"}),
            "sugar_ratio": forms.NumberInput(attrs={"step": "0.01", "min": "0", "max": "100"}),
            "default_duration_days": forms.NumberInput(
                attrs={"min": "0", "max": str(MAX_DURATION_DAYS)}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != "is_active":
                apply_control_classes({name: field})
            else:
                field.widget.attrs["class"] = "form-check-input"

    def clean_name(self) -> str:
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError("Enter a ratio template name.")
        return name

    def clean_salt_ratio(self):
        value = self.cleaned_data.get("salt_ratio")
        if value is not None and (value < Decimal("0") or value > Decimal("100")):
            raise ValidationError("Salt percentage must be between 0% and 100%.")
        return value

    def clean_sugar_ratio(self):
        value = self.cleaned_data.get("sugar_ratio")
        if value is not None and (value < Decimal("0") or value > Decimal("100")):
            raise ValidationError("Sugar percentage must be between 0% and 100%.")
        return value

    def clean_default_duration_days(self):
        days = self.cleaned_data.get("default_duration_days")
        if days is not None and (days < 0 or days > MAX_DURATION_DAYS):
            raise ValidationError(
                f"Default duration must be between 0 and {MAX_DURATION_DAYS} days."
            )
        return days

    def clean(self):
        cleaned_data = super().clean()
        ferment_type = cleaned_data.get("ferment_type")
        name = cleaned_data.get("name")
        salt_ratio = cleaned_data.get("salt_ratio")
        sugar_ratio = cleaned_data.get("sugar_ratio")

        if (
            salt_ratio is None
            and sugar_ratio is None
            and not self.errors.get("salt_ratio")
            and not self.errors.get("sugar_ratio")
        ):
            raise ValidationError(
                "Provide at least a salt ratio or a sugar ratio percentage for a template."
            )

        if ferment_type and name:
            existing = RatioTemplate.objects.filter(
                ferment_type=ferment_type,
                name__iexact=name,
            )
            if self.instance and self.instance.pk:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                self.add_error(
                    "name",
                    f"A ratio template named '{name}' already exists for {ferment_type.name}.",
                )

        return cleaned_data

    def _post_clean(self):
        if self.errors:
            return
        super()._post_clean()


class JarBatchForm(forms.ModelForm):
    """Owner-scoped form for creating and editing fermentation jar batches."""

    class Meta:
        model = JarBatch
        fields = (
            "jar_id",
            "batch_name",
            "ferment_type",
            "ratio_template",
            "jar_capacity",
            "vessel_material",
            "start_date",
            "target_duration_days",
            "salt_ratio",
            "sugar_ratio",
            "status",
            "completion_date",
            "ingredients_notes",
        )
        widgets = {
            "jar_id": forms.TextInput(attrs={"placeholder": "e.g. JAR-01"}),
            "batch_name": forms.TextInput(attrs={"placeholder": "e.g. Autumn Red Cabbage Kraut"}),
            "jar_capacity": forms.NumberInput(
                attrs={
                    "step": "1",
                    "min": "1",
                    "max": "100000",
                    "placeholder": "e.g. 1000",
                }
            ),
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "target_duration_days": forms.NumberInput(
                attrs={"min": "0", "max": str(MAX_DURATION_DAYS)}
            ),
            "salt_ratio": forms.NumberInput(
                attrs={"step": "0.01", "min": "0", "max": "100", "placeholder": "e.g. 2.20"}
            ),
            "sugar_ratio": forms.NumberInput(
                attrs={"step": "0.01", "min": "0", "max": "100", "placeholder": "e.g. 8.00"}
            ),
            "completion_date": forms.DateInput(attrs={"type": "date"}),
            "ingredients_notes": forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": "List produce weights, water volume, aromatics, starter, and batch notes.",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

        active_types = Q(is_active=True)
        if self.instance and self.instance.pk and self.instance.ferment_type_id:
            active_types |= Q(pk=self.instance.ferment_type_id)
        self.fields["ferment_type"].queryset = FermentType.objects.filter(active_types)

        active_templates = Q(is_active=True, ferment_type__is_active=True)
        if self.instance and self.instance.pk and self.instance.ratio_template_id:
            active_templates |= Q(pk=self.instance.ratio_template_id)
        self.fields["ratio_template"].queryset = RatioTemplate.objects.select_related(
            "ferment_type"
        ).filter(active_templates)
        self.fields["ratio_template"].required = False
        self.fields["ratio_template"].empty_label = "Custom ratios (manual)"

        self.fields["jar_capacity"].label = "Jar capacity (mL)"
        self.fields["jar_id"].label = "Jar ID"
        self.fields["target_duration_days"].label = "Target duration (days)"
        self.fields["salt_ratio"].label = "Salt ratio (%)"
        self.fields["sugar_ratio"].label = "Sugar ratio (%)"

        apply_control_classes(self.fields)

    def clean_jar_id(self) -> str:
        jar_id = (self.cleaned_data.get("jar_id") or "").strip()
        if not jar_id:
            raise ValidationError("Enter a unique jar identifier (e.g. JAR-01).")
        owner = self.user or getattr(self.instance, "user", None)
        if owner is not None:
            existing = JarBatch.objects.filter(user=owner, jar_id__iexact=jar_id)
            if self.instance and self.instance.pk:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise ValidationError(
                    f"You already have a batch using jar ID '{jar_id}'. Choose another label."
                )
        return jar_id

    def clean_jar_capacity(self) -> Decimal:
        capacity = self.cleaned_data.get("jar_capacity")
        if capacity is None or capacity <= 0:
            raise ValidationError("Jar capacity must be greater than zero.")
        if capacity > MAX_JAR_CAPACITY_ML:
            raise ValidationError(
                f"Jar capacity cannot exceed {MAX_JAR_CAPACITY_ML:.0f} mL."
            )
        return capacity

    def clean_start_date(self):
        start_date = self.cleaned_data.get("start_date")
        if start_date and start_date > timezone.localdate():
            raise ValidationError("Start date cannot be in the future.")
        return start_date

    def clean_completion_date(self):
        completion_date = self.cleaned_data.get("completion_date")
        if completion_date and completion_date > timezone.localdate():
            raise ValidationError("Completion date cannot be in the future.")
        return completion_date

    def clean_target_duration_days(self):
        days = self.cleaned_data.get("target_duration_days")
        if days is not None and (days < 0 or days > MAX_DURATION_DAYS):
            raise ValidationError(
                f"Target duration must be between 0 and {MAX_DURATION_DAYS} days."
            )
        return days

    def clean_salt_ratio(self):
        value = self.cleaned_data.get("salt_ratio")
        if value is not None and (value < Decimal("0") or value > Decimal("100")):
            raise ValidationError("Salt percentage must be between 0% and 100%.")
        return value

    def clean_sugar_ratio(self):
        value = self.cleaned_data.get("sugar_ratio")
        if value is not None and (value < Decimal("0") or value > Decimal("100")):
            raise ValidationError("Sugar percentage must be between 0% and 100%.")
        return value

    def clean(self):
        cleaned_data = super().clean()
        ferment_type = cleaned_data.get("ferment_type")
        ratio_template = cleaned_data.get("ratio_template")
        start_date = cleaned_data.get("start_date")
        status = cleaned_data.get("status")
        completion_date = cleaned_data.get("completion_date")

        if ratio_template and ferment_type and ratio_template.ferment_type_id != ferment_type.id:
            self.add_error(
                "ratio_template",
                f"'{ratio_template.name}' belongs to {ratio_template.ferment_type.name}, not {ferment_type.name}.",
            )

        if ratio_template:
            if cleaned_data.get("salt_ratio") is None and ratio_template.salt_ratio is not None:
                cleaned_data["salt_ratio"] = ratio_template.salt_ratio
            if cleaned_data.get("sugar_ratio") is None and ratio_template.sugar_ratio is not None:
                cleaned_data["sugar_ratio"] = ratio_template.sugar_ratio

        if status == JarBatch.Status.COMPLETED and not completion_date:
            self.add_error(
                "completion_date",
                "Completion / bottling date is required when marking a batch Completed.",
            )
        elif status != JarBatch.Status.COMPLETED and completion_date:
            self.add_error(
                "completion_date",
                "Clear the completion date unless the batch status is Completed.",
            )

        if completion_date and start_date and completion_date < start_date:
            self.add_error(
                "completion_date",
                "Completion date cannot be earlier than the start date.",
            )

        return cleaned_data

    def _post_clean(self):
        if self.errors:
            return
        super()._post_clean()


class MaintenanceTaskForm(forms.ModelForm):
    """Form for adding a custom maintenance task to an owner's jar batch."""

    class Meta:
        model = MaintenanceTask
        fields = ("task_type", "scheduled_date", "notes")
        widgets = {
            "task_type": forms.TextInput(
                attrs={"placeholder": "e.g. Burp CO2 & check brine level"}
            ),
            "scheduled_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Optional reminder details or target check.",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        self.batch = kwargs.pop("batch", None)
        super().__init__(*args, **kwargs)
        if self.batch is not None and not self.initial.get("scheduled_date"):
            self.initial["scheduled_date"] = timezone.localdate()
        self.fields["task_type"].label = "Task action"
        self.fields["scheduled_date"].label = "Scheduled date"
        apply_control_classes(self.fields)

    def clean_task_type(self) -> str:
        task_type = (self.cleaned_data.get("task_type") or "").strip()
        if not task_type:
            raise ValidationError("Enter a maintenance task description.")
        return task_type

    def clean_scheduled_date(self):
        scheduled_date = self.cleaned_data.get("scheduled_date")
        if (
            scheduled_date
            and self.batch is not None
            and self.batch.start_date
            and scheduled_date < self.batch.start_date
        ):
            raise ValidationError(
                "Scheduled date cannot be earlier than the batch start date."
            )
        return scheduled_date

    def _post_clean(self):
        if self.errors:
            return
        if self.batch is not None:
            self.instance.batch = self.batch
        super()._post_clean()


class InspectionLogForm(forms.ModelForm):
    """Owner-scoped form for recording pH, flavor, visual notes, and bottling data."""

    complete_batch = forms.BooleanField(
        required=False,
        label="Mark parent batch Completed on this bottling date",
        help_text="Requires a bottling date and updates the jar batch status to Completed (BR-09).",
    )

    class Meta:
        model = InspectionLog
        fields = (
            "inspection_date",
            "ph_reading",
            "flavor_profile",
            "visual_notes",
            "bottling_date",
            "is_final",
        )
        widgets = {
            "inspection_date": forms.DateInput(attrs={"type": "date"}),
            "ph_reading": forms.NumberInput(
                attrs={
                    "step": "0.01",
                    "min": "0.00",
                    "max": "14.00",
                    "placeholder": "e.g. 3.85",
                }
            ),
            "flavor_profile": forms.TextInput(
                attrs={"placeholder": "e.g. Bright, tangy, crisp, mildly effervescent"}
            ),
            "visual_notes": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Describe brine clarity, bubble activity, pellicle, or aroma.",
                }
            ),
            "bottling_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        self.batch = kwargs.pop("batch", None)
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name in {"is_final", "complete_batch"}:
                field.widget.attrs["class"] = "form-check-input"
            else:
                apply_control_classes({name: field})

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("complete_batch") and not cleaned_data.get("bottling_date"):
            self.add_error(
                "bottling_date",
                "Enter a bottling date to mark the parent batch Completed.",
            )
        return cleaned_data

    def _post_clean(self):
        if self.errors:
            return
        if self.batch is not None:
            self.instance.batch = self.batch
        super()._post_clean()
