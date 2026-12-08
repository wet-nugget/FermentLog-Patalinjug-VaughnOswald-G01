from collections import Counter
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import (
    CreateView,
    DeleteView,
    DetailView,
    FormView,
    ListView,
    TemplateView,
    UpdateView,
)

from accounts.models import CustomUser
from dashboard.views import RoleRequiredMixin

from .calculations import calculate_batch_ratios
from .forms import (
    FermentTypeForm,
    InspectionLogForm,
    JarBatchForm,
    MaintenanceTaskForm,
    RatioCalculatorForm,
    RatioTemplateForm,
)
from .models import FermentType, InspectionLog, JarBatch, MaintenanceTask, RatioTemplate
from .services import generate_maintenance_schedule


def _build_active_templates_payload():
    """Return active ratio templates keyed by ID for dynamic client-side previews."""
    templates = RatioTemplate.objects.select_related("ferment_type").filter(
        is_active=True, ferment_type__is_active=True
    )
    return {
        str(tpl.pk): {
            "name": tpl.name,
            "ferment_type_id": str(tpl.ferment_type_id),
            "ferment_type": tpl.ferment_type.name,
            "salt_ratio": str(tpl.salt_ratio) if tpl.salt_ratio is not None else "",
            "sugar_ratio": str(tpl.sugar_ratio) if tpl.sugar_ratio is not None else "",
            "duration": tpl.default_duration_days,
        }
        for tpl in templates
    }


def _parse_decimal_param(raw_value: str | None) -> Decimal | None:
    if not raw_value:
        return None
    try:
        return Decimal(raw_value)
    except (InvalidOperation, TypeError):
        return None


class FermenterBatchMixin(RoleRequiredMixin):
    """Restrict jar batch inventory management and calculator to Home Fermenter accounts."""

    required_role = CustomUser.Role.FERMENTER
    denied_message = (
        "Access denied: Jar batch inventories and the ratio calculator are reserved for Home Fermenter accounts."
    )


class RatioCalculatorView(FermenterBatchMixin, FormView):
    """Recipe & Ratio Calculator computing container working volume, salt, and sugar grams."""

    template_name = "batches/calculator.html"
    form_class = RatioCalculatorForm

    def get_initial(self):
        initial = super().get_initial()
        template_id = self.request.GET.get("template")
        if template_id and template_id.isdigit():
            template = (
                RatioTemplate.objects.select_related("ferment_type")
                .filter(pk=int(template_id), is_active=True)
                .first()
            )
            if template:
                initial["ratio_template"] = template
                initial["salt_ratio"] = template.salt_ratio
                initial["sugar_ratio"] = template.sugar_ratio
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["templates_data"] = _build_active_templates_payload()
        if "calculation" not in context:
            initial = self.get_initial()
            salt_val = initial.get("salt_ratio")
            sugar_val = initial.get("sugar_ratio")
            if salt_val is None and sugar_val is None:
                salt_val = Decimal("2.20")
            context["calculation"] = calculate_batch_ratios(
                jar_capacity_ml=initial.get("jar_capacity", Decimal("1000.00")),
                headspace_percent=initial.get("headspace_percent", Decimal("15.00")),
                produce_weight_g=initial.get("produce_weight_g", Decimal("0.00")),
                salt_ratio=salt_val,
                sugar_ratio=sugar_val,
            )
            context["selected_salt_ratio"] = salt_val
            context["selected_sugar_ratio"] = sugar_val
        return context

    def form_valid(self, form):
        data = form.cleaned_data
        calculation = calculate_batch_ratios(
            jar_capacity_ml=data["jar_capacity"],
            headspace_percent=data["headspace_percent"],
            produce_weight_g=data.get("produce_weight_g"),
            salt_ratio=data.get("salt_ratio"),
            sugar_ratio=data.get("sugar_ratio"),
        )
        messages.success(
            self.request,
            f"Calculated working volume ({calculation['working_volume_ml']} mL) and ingredient ratios.",
        )
        return self.render_to_response(
            self.get_context_data(
                form=form,
                calculation=calculation,
                selected_template=data.get("ratio_template"),
                selected_salt_ratio=data.get("salt_ratio"),
                selected_sugar_ratio=data.get("sugar_ratio"),
                selected_capacity=data.get("jar_capacity"),
            )
        )

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not calculate ratios. Please fix the highlighted input errors.",
        )
        return super().form_invalid(form)


class OwnerBatchMixin(FermenterBatchMixin):
    """Ensure a Home Fermenter can access and mutate only their own jar batches."""

    def get_queryset(self):
        return JarBatch.objects.select_related("ferment_type", "ratio_template", "user")

    def get_object(self, queryset=None):
        obj = super().get_object(queryset=queryset)
        if obj.user_id != self.request.user.id:
            raise PermissionDenied("You can only view and manage your own jar batches.")
        return obj


class BatchListView(FermenterBatchMixin, ListView):
    """Owner-scoped inventory of active, cold storage, completed, and archived batches."""

    model = JarBatch
    template_name = "batches/batch_list.html"
    context_object_name = "batches"

    def get_queryset(self):
        queryset = (
            JarBatch.objects.select_related("ferment_type", "ratio_template")
            .filter(user=self.request.user)
        )
        show_archived = self.request.GET.get("archived") == "1"
        queryset = queryset.filter(is_archived=show_archived)

        status_filter = (self.request.GET.get("status") or "").strip()
        if status_filter in dict(JarBatch.Status.choices):
            queryset = queryset.filter(status=status_filter)

        ferment_type_id = (self.request.GET.get("ferment_type") or "").strip()
        if ferment_type_id.isdigit():
            queryset = queryset.filter(ferment_type_id=int(ferment_type_id))

        search = (self.request.GET.get("q") or "").strip()
        if search:
            queryset = queryset.filter(
                Q(jar_id__icontains=search)
                | Q(batch_name__icontains=search)
                | Q(ferment_type__name__icontains=search)
                | Q(ingredients_notes__icontains=search)
            )
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        counts = JarBatch.objects.filter(user=self.request.user).aggregate(
            fermenting_count=Count(
                "id",
                filter=Q(is_archived=False, status=JarBatch.Status.FERMENTING),
            ),
            cold_storage_count=Count(
                "id",
                filter=Q(is_archived=False, status=JarBatch.Status.COLD_STORAGE),
            ),
            completed_count=Count(
                "id",
                filter=Q(is_archived=False, status=JarBatch.Status.COMPLETED),
            ),
            archived_count=Count("id", filter=Q(is_archived=True)),
        )
        context.update(counts)
        context["ferment_types"] = FermentType.objects.filter(is_active=True)
        context["status_choices"] = JarBatch.Status.choices
        context["show_archived"] = self.request.GET.get("archived") == "1"
        context["selected_status"] = self.request.GET.get("status", "")
        context["selected_ferment_type"] = self.request.GET.get("ferment_type", "")
        context["search_query"] = self.request.GET.get("q", "")
        return context


class BatchCreateView(FermenterBatchMixin, CreateView):
    """Create a new fermentation jar batch owned by the authenticated fermenter."""

    model = JarBatch
    form_class = JarBatchForm
    template_name = "batches/batch_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        tpl_id = self.request.GET.get("template")
        if tpl_id and tpl_id.isdigit():
            tpl = RatioTemplate.objects.filter(pk=int(tpl_id), is_active=True).first()
            if tpl:
                initial["ratio_template"] = tpl
                initial["ferment_type"] = tpl.ferment_type
                initial["salt_ratio"] = tpl.salt_ratio
                initial["sugar_ratio"] = tpl.sugar_ratio
                initial["target_duration_days"] = tpl.default_duration_days

        capacity = _parse_decimal_param(self.request.GET.get("capacity"))
        if capacity and capacity > 0:
            initial["jar_capacity"] = capacity
        salt = _parse_decimal_param(self.request.GET.get("salt"))
        if salt is not None:
            initial["salt_ratio"] = salt
        sugar = _parse_decimal_param(self.request.GET.get("sugar"))
        if sugar is not None:
            initial["sugar_ratio"] = sugar
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["templates_data"] = _build_active_templates_payload()
        return context

    def form_valid(self, form):
        form.instance.user = self.request.user
        try:
            with transaction.atomic():
                response = super().form_valid(form)
                created_tasks = generate_maintenance_schedule(self.object)
        except IntegrityError:
            form.add_error(
                None,
                "Could not save this batch because a conflicting jar record already exists or a database constraint was violated.",
            )
            return self.form_invalid(form)
        task_suffix = (
            f" ({len(created_tasks)} maintenance task{'s' if len(created_tasks) != 1 else ''} scheduled)."
            if created_tasks
            else "."
        )
        messages.success(
            self.request,
            f"Batch '{self.object.jar_id}' has been logged to your fermentation bench{task_suffix}",
        )
        return response

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not log your batch. Please fix the highlighted validation errors.",
        )
        return super().form_invalid(form)

    def get_success_url(self):
        return reverse("batch_detail", kwargs={"pk": self.object.pk})


class BatchDetailView(OwnerBatchMixin, DetailView):
    """Detailed view of a jar batch including age counter, ratio math, and notes."""

    model = JarBatch
    template_name = "batches/batch_detail.html"
    context_object_name = "batch"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        tasks = list(self.object.maintenance_tasks.all())
        context["maintenance_tasks"] = tasks
        context["pending_task_count"] = sum(
            1 for t in tasks if t.status == MaintenanceTask.Status.PENDING
        )
        context["completed_task_count"] = sum(
            1 for t in tasks if t.status == MaintenanceTask.Status.COMPLETED
        )
        context["inspection_logs"] = list(self.object.inspection_logs.all())
        return context


class BatchUpdateView(OwnerBatchMixin, UpdateView):
    """Owner-scoped update view for modifying jar metadata, ratios, status, and notes."""

    model = JarBatch
    form_class = JarBatchForm
    template_name = "batches/batch_form.html"
    context_object_name = "batch"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["templates_data"] = _build_active_templates_payload()
        return context

    def form_valid(self, form):
        previous_schedule_key = (
            JarBatch.objects.filter(pk=self.object.pk)
            .values_list(
                "start_date",
                "ferment_type_id",
                "target_duration_days",
                "status",
                "is_archived",
            )
            .first()
        )
        try:
            with transaction.atomic():
                response = super().form_valid(form)
                current_schedule_key = (
                    self.object.start_date,
                    self.object.ferment_type_id,
                    self.object.target_duration_days,
                    self.object.status,
                    self.object.is_archived,
                )
                if current_schedule_key != previous_schedule_key:
                    generate_maintenance_schedule(self.object, replace_pending=True)
        except IntegrityError:
            form.add_error(
                None,
                "Could not update this batch due to a duplicate jar ID or database integrity constraint.",
            )
            return self.form_invalid(form)
        messages.success(
            self.request,
            f"Batch '{self.object.jar_id}' has been updated.",
        )
        return response

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not update your batch. Please fix the highlighted validation errors.",
        )
        return super().form_invalid(form)

    def get_success_url(self):
        return reverse("batch_detail", kwargs={"pk": self.object.pk})


class BatchArchiveToggleView(FermenterBatchMixin, View):
    """Toggle archive state for an owner-scoped jar batch."""

    def post(self, request, pk):
        try:
            with transaction.atomic():
                batch = get_object_or_404(JarBatch, pk=pk)
                if batch.user_id != request.user.id:
                    raise PermissionDenied(
                        "You can only archive or restore your own jar batches."
                    )
                batch.is_archived = not batch.is_archived
                batch.save(update_fields=["is_archived", "updated_at"])
        except IntegrityError:
            messages.error(
                request,
                "Could not update the archive status for this batch. Please try again.",
            )
            return redirect("batch_detail", pk=pk)
        state_word = "archived" if batch.is_archived else "restored to active inventory"
        messages.info(request, f"Batch '{batch.jar_id}' was {state_word}.")
        return redirect("batch_detail", pk=batch.pk)


class BatchMoveColdStorageView(FermenterBatchMixin, View):
    """POST-only quick action transitioning a FERMENTING jar batch to COLD STORAGE."""

    def post(self, request, pk):
        try:
            with transaction.atomic():
                batch = get_object_or_404(JarBatch, pk=pk)
                if batch.user_id != request.user.id:
                    raise PermissionDenied(
                        "You can only update status for your own jar batches."
                    )
                if batch.status != JarBatch.Status.FERMENTING:
                    messages.info(
                        request,
                        f"Batch '{batch.jar_id}' is already in {batch.get_status_display()}.",
                    )
                    return redirect("batch_detail", pk=batch.pk)
                batch.status = JarBatch.Status.COLD_STORAGE
                batch.completion_date = None
                batch.full_clean()
                batch.save(update_fields=["status", "completion_date", "updated_at"])
        except IntegrityError:
            messages.error(
                request,
                "Could not move this batch to Cold Storage. Please try again.",
            )
            return redirect("batch_detail", pk=pk)
        messages.success(request, f"Moved '{batch.jar_id}' to Cold Storage.")
        return redirect("batch_detail", pk=batch.pk)


class BatchDeleteView(OwnerBatchMixin, DeleteView):
    """Owner-scoped confirmation and deletion view for a jar batch."""

    model = JarBatch
    template_name = "batches/batch_confirm_delete.html"
    context_object_name = "batch"
    success_url = reverse_lazy("batch_list")

    def form_valid(self, form):
        jar_id = self.object.jar_id
        batch_pk = self.object.pk
        try:
            with transaction.atomic():
                response = super().form_valid(form)
        except IntegrityError:
            messages.error(
                self.request,
                f"Could not delete batch '{jar_id}' because of a database integrity error.",
            )
            return redirect("batch_detail", pk=batch_pk)
        messages.success(self.request, f"Batch '{jar_id}' has been permanently deleted.")
        return response


class MaintenanceTaskListView(FermenterBatchMixin, ListView):
    """Owner-scoped maintenance schedule across active and completed jar batches."""

    model = MaintenanceTask
    template_name = "batches/task_list.html"
    context_object_name = "tasks"

    def get_queryset(self):
        today = timezone.localdate()
        queryset = (
            MaintenanceTask.objects.select_related("batch", "batch__ferment_type")
            .filter(batch__user=self.request.user, batch__is_archived=False)
        )
        task_filter = (self.request.GET.get("filter") or "pending").strip()
        if task_filter == "overdue":
            queryset = queryset.filter(
                status=MaintenanceTask.Status.PENDING, scheduled_date__lt=today
            )
        elif task_filter == "completed":
            queryset = queryset.filter(status=MaintenanceTask.Status.COMPLETED)
        elif task_filter == "pending":
            queryset = queryset.filter(status=MaintenanceTask.Status.PENDING)

        batch_id = (self.request.GET.get("batch") or "").strip()
        if batch_id.isdigit():
            queryset = queryset.filter(batch_id=int(batch_id))
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        base_qs = MaintenanceTask.objects.filter(
            batch__user=self.request.user, batch__is_archived=False
        )
        counts = base_qs.aggregate(
            pending_count=Count("id", filter=Q(status=MaintenanceTask.Status.PENDING)),
            overdue_count=Count(
                "id",
                filter=Q(
                    status=MaintenanceTask.Status.PENDING,
                    scheduled_date__lt=today,
                ),
            ),
            due_today_count=Count(
                "id",
                filter=Q(
                    status=MaintenanceTask.Status.PENDING,
                    scheduled_date=today,
                ),
            ),
            completed_count=Count(
                "id", filter=Q(status=MaintenanceTask.Status.COMPLETED)
            ),
        )
        context.update(counts)
        context["selected_filter"] = (self.request.GET.get("filter") or "pending").strip()
        context["selected_batch"] = (self.request.GET.get("batch") or "").strip()
        context["user_batches"] = JarBatch.objects.filter(
            user=self.request.user, is_archived=False
        ).order_by("jar_id")
        return context


class MaintenanceTaskCreateView(FermenterBatchMixin, CreateView):
    """Create a manual maintenance task on an owner's jar batch."""

    model = MaintenanceTask
    form_class = MaintenanceTaskForm
    template_name = "batches/task_form.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if request.user.role != self.required_role:
            raise PermissionDenied(self.denied_message)
        self.batch = get_object_or_404(
            JarBatch.objects.select_related("ferment_type"),
            pk=kwargs["batch_pk"],
        )
        if self.batch.user_id != request.user.id:
            raise PermissionDenied("You can only schedule tasks for your own jar batches.")
        return super(RoleRequiredMixin, self).dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["batch"] = self.batch
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["batch"] = self.batch
        return context

    def form_valid(self, form):
        form.instance.batch = self.batch
        form.instance.is_auto_generated = False
        try:
            with transaction.atomic():
                response = super().form_valid(form)
        except IntegrityError:
            form.add_error(None, "Could not save this maintenance task.")
            return self.form_invalid(form)
        messages.success(
            self.request,
            f"Added maintenance task '{self.object.task_type}' for {self.batch.jar_id}.",
        )
        return response

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not add the maintenance task. Please fix the highlighted errors.",
        )
        return super().form_invalid(form)

    def get_success_url(self):
        return reverse("batch_detail", kwargs={"pk": self.batch.pk})


class MaintenanceTaskToggleView(FermenterBatchMixin, View):
    """POST-only toggle between PENDING and COMPLETED for an owner's task."""

    def post(self, request, pk):
        try:
            with transaction.atomic():
                task = get_object_or_404(
                    MaintenanceTask.objects.select_related("batch"),
                    pk=pk,
                )
                if task.batch.user_id != request.user.id:
                    raise PermissionDenied(
                        "You can only update maintenance tasks for your own jar batches."
                    )
                if task.status == MaintenanceTask.Status.COMPLETED:
                    task.status = MaintenanceTask.Status.PENDING
                    task.completed_at = None
                    action_word = "reopened"
                else:
                    task.status = MaintenanceTask.Status.COMPLETED
                    task.completed_at = timezone.now()
                    action_word = "marked completed"
                task.save(update_fields=["status", "completed_at"])
        except IntegrityError:
            messages.error(request, "Could not update task status. Please try again.")
            return redirect("task_list")

        messages.success(
            request,
            f"Task '{task.task_type}' for {task.batch.jar_id} {action_word}.",
        )
        next_url = (request.POST.get("next") or "").strip()
        if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}
        ):
            return redirect(next_url)
        return redirect("batch_detail", pk=task.batch_id)


class MaintenanceTaskDeleteView(FermenterBatchMixin, DeleteView):
    """Owner-scoped confirmation and deletion view for a maintenance task."""

    model = MaintenanceTask
    template_name = "batches/task_confirm_delete.html"
    context_object_name = "task"

    def get_queryset(self):
        return MaintenanceTask.objects.select_related("batch", "batch__ferment_type")

    def get_object(self, queryset=None):
        obj = super().get_object(queryset=queryset)
        if obj.batch.user_id != self.request.user.id:
            raise PermissionDenied(
                "You can only delete maintenance tasks for your own jar batches."
            )
        return obj

    def get_success_url(self):
        return reverse("batch_detail", kwargs={"pk": self.object.batch_id})

    def form_valid(self, form):
        batch_pk = self.object.batch_id
        task_label = self.object.task_type
        try:
            with transaction.atomic():
                response = super().form_valid(form)
        except IntegrityError:
            messages.error(self.request, "Could not delete this maintenance task.")
            return redirect("batch_detail", pk=batch_pk)
        messages.success(self.request, f"Maintenance task '{task_label}' was deleted.")
        return response


class BatchRegenerateTasksView(FermenterBatchMixin, View):
    """POST-only action to regenerate pending auto-generated tasks for a batch."""

    def post(self, request, pk):
        with transaction.atomic():
            batch = get_object_or_404(
                JarBatch.objects.select_related("ferment_type"), pk=pk
            )
            if batch.user_id != request.user.id:
                raise PermissionDenied(
                    "You can only manage schedules for your own jar batches."
                )
            created = generate_maintenance_schedule(batch, replace_pending=True)
        messages.info(
            request,
            f"Refreshed maintenance schedule for '{batch.jar_id}' ({len(created)} pending task{'s' if len(created) != 1 else ''}).",
        )
        return redirect("batch_detail", pk=batch.pk)


def _sync_batch_completion_from_inspection(form, inspection: InspectionLog) -> bool:
    """Update parent JarBatch to COMPLETED when requested with a bottling date."""
    if form.cleaned_data.get("complete_batch") and inspection.bottling_date:
        batch = inspection.batch
        batch.status = JarBatch.Status.COMPLETED
        batch.completion_date = inspection.bottling_date
        batch.full_clean()
        batch.save()
        return True
    return False


class InspectionCreateView(FermenterBatchMixin, CreateView):
    """Create a taste & inspection log entry for an owner's jar batch."""

    model = InspectionLog
    form_class = InspectionLogForm
    template_name = "batches/inspection_form.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if request.user.role != self.required_role:
            raise PermissionDenied(self.denied_message)
        self.batch = get_object_or_404(
            JarBatch.objects.select_related("ferment_type"),
            pk=kwargs["batch_pk"],
        )
        if self.batch.user_id != request.user.id:
            raise PermissionDenied(
                "You can only log inspections for your own jar batches."
            )
        return super(RoleRequiredMixin, self).dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["batch"] = self.batch
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["batch"] = self.batch
        return context

    def form_valid(self, form):
        form.instance.batch = self.batch
        try:
            with transaction.atomic():
                response = super().form_valid(form)
                completed_batch = _sync_batch_completion_from_inspection(
                    form, self.object
                )
        except IntegrityError:
            form.add_error(None, "Could not save this inspection log.")
            return self.form_invalid(form)
        suffix = " and marked batch Completed." if completed_batch else "."
        messages.success(
            self.request,
            f"Inspection logged for '{self.batch.jar_id}'{suffix}",
        )
        return response

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not save the inspection log. Please fix the highlighted errors.",
        )
        return super().form_invalid(form)

    def get_success_url(self):
        return reverse("batch_detail", kwargs={"pk": self.batch.pk})


class InspectionUpdateView(FermenterBatchMixin, UpdateView):
    """Owner-scoped update view for an existing taste & inspection log."""

    model = InspectionLog
    form_class = InspectionLogForm
    template_name = "batches/inspection_form.html"
    context_object_name = "inspection"

    def get_queryset(self):
        return InspectionLog.objects.select_related("batch", "batch__ferment_type")

    def get_object(self, queryset=None):
        obj = super().get_object(queryset=queryset)
        if obj.batch.user_id != self.request.user.id:
            raise PermissionDenied(
                "You can only edit inspection logs for your own jar batches."
            )
        return obj

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["batch"] = self.object.batch
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["batch"] = self.object.batch
        return context

    def form_valid(self, form):
        try:
            with transaction.atomic():
                response = super().form_valid(form)
                completed_batch = _sync_batch_completion_from_inspection(
                    form, self.object
                )
        except IntegrityError:
            form.add_error(None, "Could not update this inspection log.")
            return self.form_invalid(form)
        suffix = " and marked batch Completed." if completed_batch else "."
        messages.success(
            self.request,
            f"Inspection log for '{self.object.batch.jar_id}' updated{suffix}",
        )
        return response

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not update the inspection log. Please fix the highlighted errors.",
        )
        return super().form_invalid(form)

    def get_success_url(self):
        return reverse("batch_detail", kwargs={"pk": self.object.batch_id})


class InspectionDeleteView(FermenterBatchMixin, DeleteView):
    """Owner-scoped confirmation and deletion view for an inspection log."""

    model = InspectionLog
    template_name = "batches/inspection_confirm_delete.html"
    context_object_name = "inspection"

    def get_queryset(self):
        return InspectionLog.objects.select_related("batch", "batch__ferment_type")

    def get_object(self, queryset=None):
        obj = super().get_object(queryset=queryset)
        if obj.batch.user_id != self.request.user.id:
            raise PermissionDenied(
                "You can only delete inspection logs for your own jar batches."
            )
        return obj

    def get_success_url(self):
        return reverse("batch_detail", kwargs={"pk": self.object.batch_id})

    def form_valid(self, form):
        batch_pk = self.object.batch_id
        try:
            with transaction.atomic():
                response = super().form_valid(form)
        except IntegrityError:
            messages.error(self.request, "Could not delete this inspection log.")
            return redirect("batch_detail", pk=batch_pk)
        messages.success(self.request, "Inspection log has been deleted.")
        return response


class BatchReportsView(FermenterBatchMixin, TemplateView):
    """Owner-scoped summary report of batch completion, duration, pH, tasks, and flavor."""

    template_name = "batches/reports.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        batches = list(
            JarBatch.objects.select_related("ferment_type")
            .filter(user=user)
            .order_by("-completion_date", "-start_date")
        )

        total_batches = len(batches)
        active_count = sum(
            1
            for b in batches
            if not b.is_archived and b.status == JarBatch.Status.FERMENTING
        )
        cold_storage_count = sum(
            1
            for b in batches
            if not b.is_archived and b.status == JarBatch.Status.COLD_STORAGE
        )
        completed_batches = [
            b for b in batches if b.status == JarBatch.Status.COMPLETED
        ]
        completed_count = len(completed_batches)
        archived_count = sum(1 for b in batches if b.is_archived)

        completion_rate = (
            round((completed_count / total_batches) * 100, 1)
            if total_batches > 0
            else 0.0
        )

        durations = [
            (b.completion_date - b.start_date).days
            for b in completed_batches
            if b.completion_date is not None
        ]
        avg_duration_days = (
            round(sum(durations) / len(durations), 1) if durations else None
        )

        inspections = list(
            InspectionLog.objects.select_related("batch", "batch__ferment_type")
            .filter(batch__user=user)
            .order_by("-inspection_date", "-id")
        )
        ph_values = [log.ph_reading for log in inspections if log.ph_reading is not None]
        avg_ph = (
            round(sum(ph_values) / Decimal(len(ph_values)), 2)
            if ph_values
            else None
        )

        task_stats = MaintenanceTask.objects.filter(batch__user=user).aggregate(
            total_tasks_count=Count("id"),
            completed_tasks_count=Count(
                "id", filter=Q(status=MaintenanceTask.Status.COMPLETED)
            ),
        )
        total_tasks_count = task_stats["total_tasks_count"] or 0
        completed_tasks_count = task_stats["completed_tasks_count"] or 0
        task_completion_rate = (
            round((completed_tasks_count / total_tasks_count) * 100, 1)
            if total_tasks_count > 0
            else 0.0
        )

        # Per-category summary breakdown
        category_map = {}
        for batch in batches:
            ft_id = batch.ferment_type_id
            entry = category_map.setdefault(
                ft_id,
                {
                    "name": batch.ferment_type.name,
                    "total": 0,
                    "completed": 0,
                    "durations": [],
                    "ph_values": [],
                },
            )
            entry["total"] += 1
            if batch.status == JarBatch.Status.COMPLETED:
                entry["completed"] += 1
                if batch.completion_date is not None:
                    entry["durations"].append(
                        (batch.completion_date - batch.start_date).days
                    )

        latest_ph_by_batch = {}
        for log in inspections:
            if log.ph_reading is not None:
                latest_ph_by_batch.setdefault(log.batch_id, log.ph_reading)
                ft_id = log.batch.ferment_type_id
                if ft_id in category_map:
                    category_map[ft_id]["ph_values"].append(log.ph_reading)

        category_breakdown = []
        for entry in sorted(category_map.values(), key=lambda x: x["name"]):
            d_list = entry["durations"]
            p_list = entry["ph_values"]
            category_breakdown.append(
                {
                    "name": entry["name"],
                    "total": entry["total"],
                    "completed": entry["completed"],
                    "avg_duration": (
                        round(sum(d_list) / len(d_list), 1) if d_list else None
                    ),
                    "avg_ph": (
                        round(sum(p_list) / Decimal(len(p_list)), 2)
                        if p_list
                        else None
                    ),
                }
            )

        # Flavor profile distribution across inspection logs
        flavor_counter = Counter()
        for log in inspections:
            if log.flavor_profile:
                for token in log.flavor_profile.split(","):
                    cleaned = token.strip().lower()
                    if cleaned:
                        flavor_counter[cleaned] += 1

        total_flavor_mentions = sum(flavor_counter.values())
        flavor_distribution = [
            {
                "label": label.title(),
                "count": count,
                "percent": (
                    round((count / total_flavor_mentions) * 100, 1)
                    if total_flavor_mentions > 0
                    else 0.0
                ),
            }
            for label, count in flavor_counter.most_common(8)
        ]

        recent_completed_batches = [
            {
                "batch": b,
                "duration_days": (
                    (b.completion_date - b.start_date).days
                    if b.completion_date is not None
                    else None
                ),
                "latest_ph": latest_ph_by_batch.get(b.pk),
            }
            for b in completed_batches[:8]
        ]

        context.update(
            {
                "total_batches": total_batches,
                "active_count": active_count,
                "cold_storage_count": cold_storage_count,
                "completed_count": completed_count,
                "archived_count": archived_count,
                "completion_rate": completion_rate,
                "avg_duration_days": avg_duration_days,
                "avg_ph": avg_ph,
                "total_inspections": len(inspections),
                "total_tasks_count": total_tasks_count,
                "completed_tasks_count": completed_tasks_count,
                "task_completion_rate": task_completion_rate,
                "category_breakdown": category_breakdown,
                "flavor_distribution": flavor_distribution,
                "recent_completed_batches": recent_completed_batches,
            }
        )
        return context


class AdminReferenceMixin(RoleRequiredMixin):
    """Restrict reference category and ratio template writes to Administrator accounts."""

    required_role = CustomUser.Role.ADMIN
    denied_message = (
        "Access denied: Standard ferment categories and ratio templates can only be managed by Administrators."
    )


class ReferenceLibraryView(AdminReferenceMixin, TemplateView):
    """Administrator catalog view of FermentTypes and RatioTemplates."""

    template_name = "batches/reference_library.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["ferment_types"] = FermentType.objects.prefetch_related(
            "ratio_templates"
        ).all()
        context["ratio_templates"] = RatioTemplate.objects.select_related(
            "ferment_type"
        ).all()
        return context


class FermentTypeCreateView(AdminReferenceMixin, SuccessMessageMixin, CreateView):
    """Create a new standard ferment category (Administrator only)."""

    model = FermentType
    form_class = FermentTypeForm
    template_name = "batches/ferment_type_form.html"
    success_url = reverse_lazy("reference_library")
    success_message = "Ferment category '%(name)s' has been added to the reference library."

    def form_valid(self, form):
        try:
            with transaction.atomic():
                return super().form_valid(form)
        except IntegrityError:
            form.add_error(
                "name",
                "A ferment category with this name already exists.",
            )
            return self.form_invalid(form)

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not save the ferment category. Please check the errors below.",
        )
        return super().form_invalid(form)


class FermentTypeUpdateView(AdminReferenceMixin, SuccessMessageMixin, UpdateView):
    """Edit an existing standard ferment category (Administrator only)."""

    model = FermentType
    form_class = FermentTypeForm
    template_name = "batches/ferment_type_form.html"
    success_url = reverse_lazy("reference_library")
    success_message = "Ferment category '%(name)s' has been updated."

    def form_valid(self, form):
        try:
            with transaction.atomic():
                return super().form_valid(form)
        except IntegrityError:
            form.add_error(
                "name",
                "A ferment category with this name already exists.",
            )
            return self.form_invalid(form)

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not update the ferment category. Please check the errors below.",
        )
        return super().form_invalid(form)


class RatioTemplateCreateView(AdminReferenceMixin, SuccessMessageMixin, CreateView):
    """Create a new ratio template preset (Administrator only)."""

    model = RatioTemplate
    form_class = RatioTemplateForm
    template_name = "batches/ratio_template_form.html"
    success_url = reverse_lazy("reference_library")
    success_message = "Ratio template '%(name)s' has been created."

    def form_valid(self, form):
        try:
            with transaction.atomic():
                return super().form_valid(form)
        except IntegrityError:
            form.add_error(
                None,
                "Could not save this ratio template because a duplicate or invalid ratio constraint was hit.",
            )
            return self.form_invalid(form)

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not save the ratio template. Please check the errors below.",
        )
        return super().form_invalid(form)


class RatioTemplateUpdateView(AdminReferenceMixin, SuccessMessageMixin, UpdateView):
    """Edit an existing ratio template preset (Administrator only)."""

    model = RatioTemplate
    form_class = RatioTemplateForm
    template_name = "batches/ratio_template_form.html"
    success_url = reverse_lazy("reference_library")
    success_message = "Ratio template '%(name)s' has been updated."

    def form_valid(self, form):
        try:
            with transaction.atomic():
                return super().form_valid(form)
        except IntegrityError:
            form.add_error(
                None,
                "Could not update this ratio template because a duplicate or invalid ratio constraint was hit.",
            )
            return self.form_invalid(form)

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Could not update the ratio template. Please check the errors below.",
        )
        return super().form_invalid(form)
