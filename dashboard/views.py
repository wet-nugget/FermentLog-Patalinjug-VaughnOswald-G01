from datetime import timedelta

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Prefetch, Q
from django.utils import timezone
from django.views.generic import RedirectView, TemplateView

from accounts.models import CustomUser
from accounts.views import get_role_dashboard_url
from batches.models import FermentType, InspectionLog, JarBatch, MaintenanceTask, RatioTemplate


class RoleRequiredMixin(LoginRequiredMixin):
    """Redirect unauthenticated visitors to login and block cross-role access with 403."""

    required_role = None
    denied_message = "You do not have permission to access this dashboard."

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if self.required_role and request.user.role != self.required_role:
            raise PermissionDenied(self.denied_message)
        return super().dispatch(request, *args, **kwargs)


class DashboardRedirectView(LoginRequiredMixin, RedirectView):
    """Route authenticated users to the dashboard matching their role."""

    permanent = False

    def get_redirect_url(self, *args, **kwargs):
        return get_role_dashboard_url(self.request.user)


class FermenterDashboardView(RoleRequiredMixin, TemplateView):
    """Home Fermenter station dashboard showing active jars and culture baselines."""

    required_role = CustomUser.Role.FERMENTER
    denied_message = (
        "Access denied: The Home Fermenter station is reserved for Home Fermenter accounts."
    )
    template_name = "dashboard/fermenter_dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        tracked_fields = [
            user.first_name,
            user.last_name,
            user.email,
            user.contact_number,
            user.preferred_ferment,
            user.bio,
        ]
        completed_count = sum(1 for value in tracked_fields if bool(value))

        user_batches = JarBatch.objects.select_related(
            "ferment_type", "ratio_template"
        ).filter(user=user, is_archived=False)
        active_batches = user_batches.filter(
            status__in=[JarBatch.Status.FERMENTING, JarBatch.Status.COLD_STORAGE]
        )

        batch_counts = user_batches.aggregate(
            active_batch_count=Count("id", filter=Q(status=JarBatch.Status.FERMENTING)),
            cold_storage_count=Count("id", filter=Q(status=JarBatch.Status.COLD_STORAGE)),
            completed_batch_count=Count("id", filter=Q(status=JarBatch.Status.COMPLETED)),
        )
        active_batches_list = list(active_batches[:6])
        today = timezone.localdate()
        task_qs = MaintenanceTask.objects.filter(
            batch__user=user, batch__is_archived=False
        )
        task_counts = task_qs.aggregate(
            overdue_task_count=Count(
                "id",
                filter=Q(
                    status=MaintenanceTask.Status.PENDING,
                    scheduled_date__lt=today,
                ),
            ),
            due_today_task_count=Count(
                "id",
                filter=Q(
                    status=MaintenanceTask.Status.PENDING,
                    scheduled_date=today,
                ),
            ),
            pending_task_count=Count(
                "id",
                filter=Q(status=MaintenanceTask.Status.PENDING),
            ),
        )
        upcoming_tasks = list(
            task_qs.select_related("batch", "batch__ferment_type")
            .filter(
                status=MaintenanceTask.Status.PENDING,
                scheduled_date__lte=today + timedelta(days=3),
            )
            .order_by("scheduled_date", "id")[:6]
        )

        context["active_batches"] = active_batches_list
        context["ready_batches"] = [
            b for b in active_batches_list if b.is_ready_for_transition
        ]
        context.update(batch_counts)
        context.update(task_counts)
        context["upcoming_tasks"] = upcoming_tasks
        context["standard_cultures"] = FermentType.objects.prefetch_related(
            Prefetch(
                "ratio_templates",
                queryset=RatioTemplate.objects.filter(is_active=True),
            )
        ).filter(is_active=True)
        context["profile_fields_completed"] = completed_count
        context["profile_fields_total"] = len(tracked_fields)
        context["profile_completion_percent"] = round(
            (completed_count / len(tracked_fields)) * 100
        )
        return context


class AdminDashboardView(RoleRequiredMixin, TemplateView):
    """Administrator console for user oversight and standard reference data."""

    required_role = CustomUser.Role.ADMIN
    denied_message = (
        "Access denied: This console is restricted to Administrator accounts."
    )
    template_name = "dashboard/admin_dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user_counts = CustomUser.objects.aggregate(
            total_users=Count("id"),
            fermenter_count=Count("id", filter=Q(role=CustomUser.Role.FERMENTER)),
            admin_count=Count("id", filter=Q(role=CustomUser.Role.ADMIN)),
        )
        ferment_type_counts = FermentType.objects.aggregate(
            total=Count("id"),
            active=Count("id", filter=Q(is_active=True)),
        )
        ratio_template_counts = RatioTemplate.objects.aggregate(
            total=Count("id"),
            active=Count("id", filter=Q(is_active=True)),
        )
        total_batch_count = JarBatch.objects.count()
        total_task_count = MaintenanceTask.objects.count()
        total_inspection_count = InspectionLog.objects.count()

        context.update(user_counts)
        context["ferment_type_count"] = ferment_type_counts["active"]
        context["ratio_template_count"] = ratio_template_counts["active"]
        context["total_batch_count"] = total_batch_count
        context["total_task_count"] = total_task_count
        context["total_inspection_count"] = total_inspection_count
        context["recent_users"] = CustomUser.objects.order_by("-date_joined")[:20]
        context["reference_categories"] = [
            {
                "label": "Standard Ferment Categories",
                "count": ferment_type_counts["total"],
                "scope": "Kombucha, Sauerkraut, Kimchi, Hot Sauce, and custom baselines",
                "status": "Active",
            },
            {
                "label": "Brine & Sugar Ratio Templates",
                "count": ratio_template_counts["total"],
                "scope": "Salt % and sugar % presets used by the Batch & Jar Logger",
                "status": "Active",
            },
            {
                "label": "Logged Jar Batches",
                "count": total_batch_count,
                "scope": "Owner-scoped fermentation vessels tracked across all members",
                "status": "Active",
            },
        ]
        return context


class GuideView(TemplateView):
    """Public orientation, workflow walkthrough, and fermentation quick-reference guide."""

    template_name = "dashboard/guide.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["standard_cultures"] = FermentType.objects.prefetch_related(
            Prefetch(
                "ratio_templates",
                queryset=RatioTemplate.objects.filter(is_active=True),
            )
        ).filter(is_active=True)
        return context
