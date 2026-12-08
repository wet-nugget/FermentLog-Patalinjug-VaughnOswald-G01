from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomUser
from batches.models import FermentType, JarBatch, MaintenanceTask, RatioTemplate
from fermentlog.settings import (
    _build_allowed_hosts,
    _build_csrf_trusted_origins,
    _build_databases,
    _build_email_backend,
)
from fermentlog.wsgi import application as wsgi_application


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

        # Seed initial extra active cultures, active batches, and pending tasks
        for idx in range(1, 4):
            culture = self._create_culture_with_templates(idx)
            batch = JarBatch.objects.create(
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
            MaintenanceTask.objects.create(
                batch=batch,
                task_type=f"Burp jar {idx}",
                scheduled_date=today,
            )

        # Constant query count: session + user + batch aggregate + active batches + task aggregate + upcoming tasks + cultures + prefetched active templates
        with self.assertNumQueries(8):
            first_resp = self.client.get(reverse("fermenter_dashboard"))
        self.assertEqual(first_resp.status_code, 200)
        self.assertContains(first_resp, "3.25% salt")
        self.assertNotContains(first_resp, "99.00% salt")

        # Add 4 more cultures and extra tasks; query count must stay flat at 8
        for idx in range(4, 8):
            culture = self._create_culture_with_templates(idx)
            batch = JarBatch.objects.create(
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
            MaintenanceTask.objects.create(
                batch=batch,
                task_type=f"Burp jar {idx}",
                scheduled_date=today,
            )

        with self.assertNumQueries(8):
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
        with self.assertNumQueries(9):
            response = self.client.get(reverse("admin_dashboard"))
        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.context["total_batch_count"], 3)
        self.assertEqual(response.context["total_task_count"], 0)
        self.assertEqual(response.context["total_inspection_count"], 0)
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


class DeploymentReadinessTests(SimpleTestCase):
    """Verify production WSGI, WhiteNoise, host/CSRF, and database config helpers."""

    def test_whitenoise_middleware_immediately_follows_security_middleware(self):
        security_idx = settings.MIDDLEWARE.index(
            "django.middleware.security.SecurityMiddleware"
        )
        self.assertEqual(
            settings.MIDDLEWARE[security_idx + 1],
            "whitenoise.middleware.WhiteNoiseMiddleware",
        )

    def test_allowed_hosts_and_csrf_trusted_origins_include_render_hostname(self):
        hosts = _build_allowed_hosts("localhost, 127.0.0.1", "fermentlog.onrender.com")
        self.assertEqual(hosts, ["localhost", "127.0.0.1", "fermentlog.onrender.com"])
        self.assertEqual(
            _build_allowed_hosts("fermentlog.onrender.com", "fermentlog.onrender.com"),
            ["fermentlog.onrender.com"],
        )

        origins = _build_csrf_trusted_origins(
            "https://custom.fermentlog.test",
            "fermentlog.onrender.com",
        )
        self.assertEqual(
            origins,
            ["https://custom.fermentlog.test", "https://fermentlog.onrender.com"],
        )
        self.assertEqual(
            _build_csrf_trusted_origins(
                "https://fermentlog.onrender.com",
                "fermentlog.onrender.com",
            ),
            ["https://fermentlog.onrender.com"],
        )

    def test_database_builder_supports_database_url_and_sqlite_override(self):
        base_dir = Path("/tmp/fermentlog")
        pg_config = _build_databases(
            {
                "DATABASE_URL": "postgresql://postgres:secret@db.example.supabase.co:5432/postgres"
            },
            base_dir,
        )
        self.assertEqual(
            pg_config["default"]["ENGINE"],
            "django.db.backends.postgresql",
        )
        self.assertEqual(pg_config["default"]["HOST"], "db.example.supabase.co")
        self.assertTrue(pg_config["default"]["CONN_HEALTH_CHECKS"])
        self.assertEqual(pg_config["default"]["OPTIONS"]["sslmode"], "require")

        sqlite_override = _build_databases(
            {
                "DATABASE_URL": "postgresql://postgres:secret@db.example.supabase.co:5432/postgres",
                "DB_ENGINE": "django.db.backends.sqlite3",
                "DB_NAME": ":memory:",
            },
            base_dir,
        )
        self.assertEqual(
            sqlite_override["default"],
            {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
        )

        explicit_pg = _build_databases(
            {
                "DB_ENGINE": "django.db.backends.postgresql",
                "DB_NAME": "fermentdb",
                "DB_USER": "fermentuser",
                "DB_PASSWORD": "pw",
                "DB_HOST": "pg.internal",
                "DB_PORT": "5432",
                "DB_SSLMODE": "prefer",
            },
            base_dir,
        )
        self.assertEqual(explicit_pg["default"]["NAME"], "fermentdb")
        self.assertEqual(explicit_pg["default"]["OPTIONS"]["sslmode"], "prefer")

    def test_proxy_ssl_header_and_wsgi_application_are_configured(self):
        self.assertEqual(
            settings.SECURE_PROXY_SSL_HEADER,
            ("HTTP_X_FORWARDED_PROTO", "https"),
        )
        self.assertTrue(callable(wsgi_application))

    def test_login_page_references_static_css_and_js(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "/static/css/fermentlog.css")
        self.assertContains(response, "/static/js/theme.js")
        self.assertContains(response, "/static/js/navigation.js")
        self.assertContains(response, "/static/images/fermentlog-icon.svg")
        self.assertContains(response, "/static/images/fermentlog-icon.png")
        self.assertContains(response, "navProgressBar")
        self.assertContains(response, "skel-dashboard")
        self.assertContains(response, "skel-list")
        self.assertContains(response, "skel-detail")
        self.assertContains(response, "skip-link")

    def test_collectstatic_collects_app_and_admin_assets(self):
        with TemporaryDirectory() as tmp_dir:
            with override_settings(STATIC_ROOT=tmp_dir):
                call_command("collectstatic", interactive=False, verbosity=0)
                collected_root = Path(tmp_dir)
                self.assertTrue((collected_root / "css" / "fermentlog.css").is_file())
                self.assertTrue((collected_root / "js" / "theme.js").is_file())
                self.assertTrue((collected_root / "js" / "navigation.js").is_file())
                self.assertTrue((collected_root / "images" / "fermentlog-icon.svg").is_file())
                png_path = collected_root / "images" / "fermentlog-icon.png"
                self.assertTrue(png_path.is_file())
                self.assertLess(png_path.stat().st_size, 100_000)
                self.assertTrue((collected_root / "admin" / "css" / "base.css").is_file())

    def test_build_script_uses_unix_lf_and_runs_seed_demo_data(self):
        build_script = Path(settings.BASE_DIR) / "build.sh"
        raw_bytes = build_script.read_bytes()
        self.assertNotIn(b"\r", raw_bytes)
        content = raw_bytes.decode("utf-8")
        self.assertIn("collectstatic --no-input", content)
        self.assertIn("migrate", content)
        self.assertIn("seed_demo_data", content)

    def test_email_backend_defaults_safely_without_smtp_host(self):
        self.assertEqual(
            _build_email_backend({}),
            "django.core.mail.backends.console.EmailBackend",
        )
        self.assertEqual(
            _build_email_backend({"EMAIL_HOST": "smtp.example.com"}),
            "django.core.mail.backends.smtp.EmailBackend",
        )


class GuidePageTests(TestCase):
    """Verify public /guide/ page accessibility, seeded baselines, and role-aware CTAs."""

    def setUp(self):
        self.fermenter = CustomUser.objects.create_user(
            username="guide_fermenter",
            email="guide_fermenter@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Guide",
            last_name="Fermenter",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="guide_admin",
            email="guide_admin@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Guide",
            last_name="Admin",
            role=CustomUser.Role.ADMIN,
        )

    def test_guide_page_renders_for_anonymous_fermenter_and_admin(self):
        anon_resp = self.client.get(reverse("guide"))
        self.assertEqual(anon_resp.status_code, 200)
        self.assertContains(anon_resp, "5-Step Workflow")
        self.assertContains(anon_resp, "Sauerkraut")
        self.assertContains(anon_resp, "Kombucha")
        self.assertContains(anon_resp, "Create account")

        self.client.force_login(self.fermenter)
        ferm_resp = self.client.get(reverse("guide"))
        self.assertEqual(ferm_resp.status_code, 200)
        self.assertContains(ferm_resp, "Open Fermenter Station")
        self.assertContains(ferm_resp, "Ratio Calculator")

        self.client.force_login(self.admin)
        admin_resp = self.client.get(reverse("guide"))
        self.assertEqual(admin_resp.status_code, 200)
        self.assertContains(admin_resp, "Open Admin Console")
        self.assertContains(admin_resp, "Culture Library")

    def test_fermenter_dashboard_onboarding_banner_shows_only_at_zero_batches(self):
        self.client.force_login(self.fermenter)
        empty_resp = self.client.get(reverse("fermenter_dashboard"))
        self.assertEqual(empty_resp.status_code, 200)
        self.assertContains(empty_resp, "Start your first fermentation in 3 steps")

        sauerkraut = FermentType.objects.get(name="Sauerkraut")
        JarBatch.objects.create(
            user=self.fermenter,
            ferment_type=sauerkraut,
            jar_id="GUIDE-01",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=timezone.localdate(),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )
        non_empty_resp = self.client.get(reverse("fermenter_dashboard"))
        self.assertEqual(non_empty_resp.status_code, 200)
        self.assertNotContains(non_empty_resp, "Start your first fermentation in 3 steps")
