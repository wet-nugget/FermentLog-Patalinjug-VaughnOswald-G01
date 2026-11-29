from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomUser
from batches.models import FermentType, JarBatch, RatioTemplate


class RoleDashboardAccessTests(TestCase):
    def setUp(self):
        self.password = "BrineBatch!2026"
        self.fermenter = CustomUser.objects.create_user(
            username="krautkeeper",
            email="kraut@fermentlog.test",
            password=self.password,
            first_name="Kraut",
            last_name="Keeper",
            preferred_ferment="Sauerkraut",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="benchadmin",
            email="admin@fermentlog.test",
            password=self.password,
            first_name="Bench",
            last_name="Admin",
            role=CustomUser.Role.ADMIN,
        )

    def test_anonymous_users_redirect_to_login_from_protected_dashboards(self):
        for route_name in ("dashboard", "fermenter_dashboard", "admin_dashboard", "admin_panel"):
            url = reverse(route_name)
            response = self.client.get(url)
            self.assertRedirects(response, f"{reverse('login')}?next={url}")

    def test_login_routes_each_user_to_role_dashboard(self):
        fermenter_login = self.client.post(
            reverse("login"),
            {"username": "krautkeeper", "password": self.password},
        )
        self.assertRedirects(
            fermenter_login,
            reverse("fermenter_dashboard"),
            fetch_redirect_response=False,
        )

        self.client.post(reverse("logout"))

        admin_login = self.client.post(
            reverse("login"),
            {"username": "benchadmin", "password": self.password},
        )
        self.assertRedirects(
            admin_login,
            reverse("admin_dashboard"),
            fetch_redirect_response=False,
        )

    def test_root_dashboard_redirects_according_to_role(self):
        self.client.force_login(self.fermenter)
        self.assertRedirects(
            self.client.get(reverse("dashboard")),
            reverse("fermenter_dashboard"),
            fetch_redirect_response=False,
        )

        self.client.force_login(self.admin)
        self.assertRedirects(
            self.client.get(reverse("dashboard")),
            reverse("admin_dashboard"),
            fetch_redirect_response=False,
        )

    def test_fermenter_dashboard_content_and_cross_role_block(self):
        self.client.force_login(self.fermenter)

        allowed = self.client.get(reverse("fermenter_dashboard"))
        self.assertEqual(allowed.status_code, 200)
        self.assertContains(allowed, "Fermenter Station")
        self.assertContains(allowed, "Sauerkraut")
        self.assertNotContains(allowed, "Admin Console")

        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin_panel")).status_code, 403)

    def test_admin_dashboard_content_and_cross_role_block(self):
        self.client.force_login(self.admin)

        allowed = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(allowed.status_code, 200)
        self.assertContains(allowed, "Admin Console")
        self.assertContains(allowed, "krautkeeper")
        self.assertNotContains(allowed, "Fermenter Station")

        self.assertEqual(self.client.get(reverse("fermenter_dashboard")).status_code, 403)


class DashboardQueryEfficiencyAndMetricsTests(TestCase):
    """Regression tests for dashboard query efficiency (N+1) and aggregate metrics."""

    def setUp(self):
        self.password = "BrineBatch!2026"
        self.fermenter = CustomUser.objects.create_user(
            username="perf_fermenter",
            email="perf_fermenter@fermentlog.test",
            password=self.password,
            first_name="Perf",
            last_name="Fermenter",
            preferred_ferment="Kimchi",
            role=CustomUser.Role.FERMENTER,
        )
        self.other_fermenter = CustomUser.objects.create_user(
            username="perf_fermenter2",
            email="perf_fermenter2@fermentlog.test",
            password=self.password,
            first_name="Second",
            last_name="Fermenter",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="perf_admin",
            email="perf_admin@fermentlog.test",
            password=self.password,
            first_name="Perf",
            last_name="Admin",
            role=CustomUser.Role.ADMIN,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")

    def _create_culture_with_templates(self, index: int) -> FermentType:
        culture = FermentType.objects.create(
            name=f"Culture {index:02d}",
            description=f"Test baseline {index}.",
            default_cadence="Daily check",
            recommended_vessel="Glass Mason Jar",
            is_active=True,
        )
        # Inactive template created first to verify it is filtered out by Prefetch
        RatioTemplate.objects.create(
            ferment_type=culture,
            name=f"AAA Inactive Secret {index:02d}",
            salt_ratio=Decimal("99.00"),
            default_duration_days=10,
            is_active=False,
        )
        RatioTemplate.objects.create(
            ferment_type=culture,
            name=f"ZZZ Active Standard {index:02d}",
            salt_ratio=Decimal("3.25"),
            default_duration_days=14,
            is_active=True,
        )
        return culture

    def test_fermenter_dashboard_no_n_plus_one_and_excludes_inactive_templates(self):
        self.client.force_login(self.fermenter)
        today = timezone.localdate()

        # Seed initial extra active cultures and active batches
        for idx in range(1, 4):
            culture = self._create_culture_with_templates(idx)
            JarBatch.objects.create(
                user=self.fermenter,
                ferment_type=culture,
                jar_id=f"PERF-{idx:02d}",
                batch_name=f"Perf Batch {idx}",
                jar_capacity=Decimal("1000.00"),
                vessel_material="Glass Mason Jar",
                start_date=today - timedelta(days=idx),
                target_duration_days=14,
                status=JarBatch.Status.FERMENTING,
                salt_ratio=Decimal("3.25"),
            )

        # Constant query count: session + user + batch aggregate + active batches + cultures + prefetched active templates
        with self.assertNumQueries(6):
            first_resp = self.client.get(reverse("fermenter_dashboard"))
        self.assertEqual(first_resp.status_code, 200)
        self.assertContains(first_resp, "3.25% salt")
        self.assertNotContains(first_resp, "99.00% salt")

        # Add 4 more cultures with both inactive and active templates; query count must stay flat at 6
        for idx in range(4, 8):
            self._create_culture_with_templates(idx)

        with self.assertNumQueries(6):
            second_resp = self.client.get(reverse("fermenter_dashboard"))
        self.assertEqual(second_resp.status_code, 200)
        self.assertContains(second_resp, "Culture 07")
        self.assertNotContains(second_resp, "99.00% salt")

    def test_admin_dashboard_accurate_batch_and_reference_counts(self):
        today = timezone.localdate()
        inactive_type = FermentType.objects.create(
            name="Retired Cider Base",
            description="Archived reference category.",
            is_active=False,
        )
        RatioTemplate.objects.create(
            ferment_type=self.sauerkraut,
            name="Retired 4% Brine",
            salt_ratio=Decimal("4.00"),
            default_duration_days=21,
            is_active=False,
        )

        # Create batches across multiple users and statuses (including archived)
        JarBatch.objects.create(
            user=self.fermenter,
            ferment_type=self.sauerkraut,
            jar_id="ADM-01",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=today - timedelta(days=5),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )
        JarBatch.objects.create(
            user=self.fermenter,
            ferment_type=self.sauerkraut,
            jar_id="ADM-02",
            jar_capacity=Decimal("750.00"),
            vessel_material="Ceramic Crock",
            start_date=today - timedelta(days=15),
            target_duration_days=10,
            status=JarBatch.Status.COMPLETED,
            completion_date=today - timedelta(days=2),
            salt_ratio=Decimal("2.50"),
            is_archived=True,
        )
        JarBatch.objects.create(
            user=self.other_fermenter,
            ferment_type=inactive_type,
            jar_id="ADM-03",
            jar_capacity=Decimal("1500.00"),
            vessel_material="Airlock Glass Jar",
            start_date=today - timedelta(days=3),
            target_duration_days=14,
            status=JarBatch.Status.COLD_STORAGE,
            salt_ratio=Decimal("2.00"),
        )

        self.client.force_login(self.admin)
        with self.assertNumQueries(7):
            response = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.context["total_batch_count"], 3)
        self.assertEqual(
            response.context["ferment_type_count"],
            FermentType.objects.filter(is_active=True).count(),
        )
        self.assertEqual(
            response.context["ratio_template_count"],
            RatioTemplate.objects.filter(is_active=True).count(),
        )
        ref_map = {
            item["label"]: item["count"]
            for item in response.context["reference_categories"]
        }
        self.assertEqual(ref_map["Logged Jar Batches"], 3)
        self.assertEqual(ref_map["Standard Ferment Categories"], FermentType.objects.count())
        self.assertEqual(ref_map["Brine & Sugar Ratio Templates"], RatioTemplate.objects.count())
