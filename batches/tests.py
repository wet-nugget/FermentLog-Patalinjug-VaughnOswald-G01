from datetime import date, timedelta
from decimal import Decimal

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import ProtectedError
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomUser

from .calculations import calculate_batch_ratios
from .models import FermentType, InspectionLog, JarBatch, MaintenanceTask, RatioTemplate


class RatioCalculatorTests(TestCase):
    def setUp(self):
        self.fermenter = CustomUser.objects.create_user(
            username="krautcalc",
            email="calc@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Calc",
            last_name="User",
            role=CustomUser.Role.FERMENTER,
        )

    def test_ratio_math_with_headspace_and_produce_weight(self):
        result = calculate_batch_ratios(
            jar_capacity_ml=Decimal("1000.00"),
            headspace_percent=Decimal("15.00"),
            produce_weight_g=Decimal("400.00"),
            salt_ratio=Decimal("2.50"),
            sugar_ratio=Decimal("8.00"),
        )
        self.assertEqual(result["headspace_ml"], Decimal("150.00"))
        self.assertEqual(result["working_volume_ml"], Decimal("850.00"))
        self.assertEqual(result["total_mass_g"], Decimal("1250.00"))
        self.assertEqual(result["brine_salt_g"], Decimal("21.25"))
        self.assertEqual(result["total_salt_g"], Decimal("31.25"))
        self.assertEqual(result["sugar_g"], Decimal("68.00"))

    def test_calculator_view_requires_salt_or_sugar_ratio(self):
        self.client.force_login(self.fermenter)
        response = self.client.post(
            reverse("ratio_calculator"),
            {
                "jar_capacity": "1000.00",
                "headspace_percent": "15.00",
                "produce_weight_g": "0.00",
                "salt_ratio": "",
                "sugar_ratio": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].non_field_errors())

    def test_calculator_view_loads_template_and_computes_output(self):
        self.client.force_login(self.fermenter)
        tpl = RatioTemplate.objects.get(name="Classic 2.2% Kraut Brine")
        response = self.client.post(
            reverse("ratio_calculator"),
            {
                "ratio_template": tpl.pk,
                "jar_capacity": "2000.00",
                "headspace_percent": "15.00",
                "produce_weight_g": "0.00",
                "salt_ratio": "",
                "sugar_ratio": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "1700.00 mL")
        self.assertContains(response, "37.40 g")


class AdminReferenceLibraryTests(TestCase):
    def setUp(self):
        self.fermenter = CustomUser.objects.create_user(
            username="regularfermenter",
            email="fermenter@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Regular",
            last_name="Fermenter",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="libraryadmin",
            email="libadmin@fermentlog.test",
            password="BrineAdmin!2026",
            first_name="Library",
            last_name="Admin",
            role=CustomUser.Role.ADMIN,
        )

    def test_seeded_reference_data_exists(self):
        self.assertGreaterEqual(FermentType.objects.count(), 4)
        self.assertGreaterEqual(RatioTemplate.objects.count(), 4)

    def test_fermenter_cannot_manage_reference_library(self):
        self.client.force_login(self.fermenter)
        for route in ("reference_library", "ferment_type_create", "ratio_template_create"):
            self.assertEqual(self.client.get(reverse(route)).status_code, 403)

    def test_admin_can_create_ferment_type_and_ratio_template(self):
        self.client.force_login(self.admin)
        cat_resp = self.client.post(
            reverse("ferment_type_create"),
            {
                "name": "Miso",
                "description": "Soybean and koji salt-aged paste.",
                "default_cadence": "Monthly weight check · 90–180d",
                "recommended_vessel": "Ceramic crock",
                "is_active": True,
            },
        )
        self.assertRedirects(cat_resp, reverse("reference_library"))
        miso = FermentType.objects.get(name="Miso")

        tpl_resp = self.client.post(
            reverse("ratio_template_create"),
            {
                "ferment_type": miso.pk,
                "name": "12% Sweet White Miso",
                "salt_ratio": "12.00",
                "sugar_ratio": "",
                "default_duration_days": 90,
                "is_active": True,
            },
        )
        self.assertRedirects(tpl_resp, reverse("reference_library"))
        self.assertTrue(
            RatioTemplate.objects.filter(ferment_type=miso, name="12% Sweet White Miso").exists()
        )


class JarBatchCrudAndOwnershipTests(TestCase):
    def setUp(self):
        self.password = "BrineBatch!2026"
        self.owner = CustomUser.objects.create_user(
            username="jar_owner",
            email="jar_owner@fermentlog.test",
            password=self.password,
            first_name="Elena",
            last_name="Cruz",
            role=CustomUser.Role.FERMENTER,
        )
        self.other_fermenter = CustomUser.objects.create_user(
            username="other_fermenter",
            email="other_fermenter@fermentlog.test",
            password=self.password,
            first_name="Marco",
            last_name="Tan",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="batch_admin",
            email="batch_admin@fermentlog.test",
            password=self.password,
            first_name="Admin",
            last_name="Steward",
            role=CustomUser.Role.ADMIN,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")
        self.kimchi = FermentType.objects.get(name="Kimchi")
        self.kraut_tpl = RatioTemplate.objects.get(name="Classic 2.2% Kraut Brine")

    def test_create_jar_batch_with_template_autofill_and_detail_view(self):
        self.client.force_login(self.owner)
        today = timezone.localdate()
        response = self.client.post(
            reverse("batch_create"),
            {
                "jar_id": "KRAUT-01",
                "batch_name": "Winter Green Kraut",
                "ferment_type": self.sauerkraut.pk,
                "ratio_template": self.kraut_tpl.pk,
                "jar_capacity": "1000.00",
                "vessel_material": "Glass Mason Jar",
                "start_date": (today - timedelta(days=3)).isoformat(),
                "target_duration_days": 21,
                "salt_ratio": "",
                "sugar_ratio": "",
                "status": JarBatch.Status.FERMENTING,
                "completion_date": "",
                "ingredients_notes": "850g cabbage + caraway.",
            },
        )
        batch = JarBatch.objects.get(user=self.owner, jar_id="KRAUT-01")
        self.assertRedirects(response, reverse("batch_detail", kwargs={"pk": batch.pk}))
        self.assertEqual(batch.salt_ratio, Decimal("2.20"))
        self.assertEqual(batch.elapsed_days, 3)

        detail_page = self.client.get(reverse("batch_detail", kwargs={"pk": batch.pk}))
        self.assertEqual(detail_page.status_code, 200)
        self.assertContains(detail_page, "Winter Green Kraut")
        self.assertContains(detail_page, "850.00 mL")
        self.assertContains(detail_page, "18.70 g salt")

    def test_batch_validation_rules_enforced(self):
        self.client.force_login(self.owner)
        JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="JAR-DUP",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=date(2026, 11, 1),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )

        # Duplicate jar_id (case-insensitive) for same user + non-positive capacity
        dup_resp = self.client.post(
            reverse("batch_create"),
            {
                "jar_id": "jar-dup",
                "batch_name": "Duplicate Jar",
                "ferment_type": self.sauerkraut.pk,
                "jar_capacity": "0",
                "vessel_material": "Glass Mason Jar",
                "start_date": "2026-11-10",
                "target_duration_days": 14,
                "salt_ratio": "2.20",
                "status": JarBatch.Status.FERMENTING,
            },
        )
        self.assertEqual(dup_resp.status_code, 200)
        form = dup_resp.context["form"]
        self.assertIn("jar_id", form.errors)
        self.assertIn("jar_capacity", form.errors)

        # BR-09: COMPLETED requires completion_date >= start_date
        br09_resp = self.client.post(
            reverse("batch_create"),
            {
                "jar_id": "JAR-NEW",
                "batch_name": "Completed Without Date",
                "ferment_type": self.sauerkraut.pk,
                "jar_capacity": "750",
                "vessel_material": "Glass Mason Jar",
                "start_date": "2026-11-10",
                "target_duration_days": 10,
                "salt_ratio": "2.50",
                "status": JarBatch.Status.COMPLETED,
                "completion_date": "",
            },
        )
        self.assertEqual(br09_resp.status_code, 200)
        self.assertIn("completion_date", br09_resp.context["form"].errors)

        # Mismatched ratio_template for selected ferment_type
        mismatch_resp = self.client.post(
            reverse("batch_create"),
            {
                "jar_id": "JAR-MISMATCH",
                "ferment_type": self.kimchi.pk,
                "ratio_template": self.kraut_tpl.pk,
                "jar_capacity": "1000",
                "vessel_material": "Ceramic Crock",
                "start_date": "2026-11-10",
                "target_duration_days": 10,
                "status": JarBatch.Status.FERMENTING,
            },
        )
        self.assertEqual(mismatch_resp.status_code, 200)
        self.assertIn("ratio_template", mismatch_resp.context["form"].errors)

    def test_update_archive_filter_and_delete_batch(self):
        self.client.force_login(self.owner)
        batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.kimchi,
            jar_id="KIM-07",
            batch_name="Napa Radish Kimchi",
            jar_capacity=Decimal("1500.00"),
            vessel_material="Ceramic Crock",
            start_date=date(2026, 11, 1),
            target_duration_days=10,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.50"),
        )

        # Update to COMPLETED with completion_date
        edit_resp = self.client.post(
            reverse("batch_edit", kwargs={"pk": batch.pk}),
            {
                "jar_id": "KIM-07",
                "batch_name": "Napa Radish Kimchi Reserve",
                "ferment_type": self.kimchi.pk,
                "jar_capacity": "1500.00",
                "vessel_material": "Ceramic Crock",
                "start_date": "2026-11-01",
                "target_duration_days": 10,
                "salt_ratio": "2.50",
                "sugar_ratio": "1.00",
                "status": JarBatch.Status.COMPLETED,
                "completion_date": "2026-11-12",
                "ingredients_notes": "Tangy and crisp after 11 days.",
            },
        )
        self.assertRedirects(edit_resp, reverse("batch_detail", kwargs={"pk": batch.pk}))
        batch.refresh_from_db()
        self.assertEqual(batch.status, JarBatch.Status.COMPLETED)
        self.assertEqual(batch.batch_name, "Napa Radish Kimchi Reserve")

        # Search and filter on batch_list
        filtered = self.client.get(reverse("batch_list"), {"q": "Reserve", "status": "COMPLETED"})
        self.assertContains(filtered, "KIM-07")

        # Archive toggle hides from active list and shows in archived view
        arch_resp = self.client.post(reverse("batch_archive_toggle", kwargs={"pk": batch.pk}))
        self.assertRedirects(arch_resp, reverse("batch_detail", kwargs={"pk": batch.pk}))
        batch.refresh_from_db()
        self.assertTrue(batch.is_archived)
        self.assertNotContains(self.client.get(reverse("batch_list")), "KIM-07")
        self.assertContains(self.client.get(reverse("batch_list"), {"archived": "1"}), "KIM-07")

        # Delete permanently
        del_resp = self.client.post(reverse("batch_delete", kwargs={"pk": batch.pk}))
        self.assertRedirects(del_resp, reverse("batch_list"))
        self.assertFalse(JarBatch.objects.filter(pk=batch.pk).exists())

    def test_owner_isolation_and_role_restriction(self):
        batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="PRIV-01",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=date(2026, 11, 5),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )

        # Another fermenter cannot see it in list or access detail/edit/archive/delete
        self.client.force_login(self.other_fermenter)
        list_page = self.client.get(reverse("batch_list"))
        self.assertNotContains(list_page, "PRIV-01")
        self.assertEqual(self.client.get(reverse("batch_detail", kwargs={"pk": batch.pk})).status_code, 403)
        self.assertEqual(self.client.get(reverse("batch_edit", kwargs={"pk": batch.pk})).status_code, 403)
        self.assertEqual(self.client.post(reverse("batch_archive_toggle", kwargs={"pk": batch.pk})).status_code, 403)
        self.assertEqual(self.client.get(reverse("batch_delete", kwargs={"pk": batch.pk})).status_code, 403)

        # Admin cannot access fermenter batch logger pages
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("batch_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("batch_create")).status_code, 403)

    def test_seed_demo_data_command_creates_accounts_and_batches(self):
        call_command("seed_demo_data")
        admin_user = CustomUser.objects.get(username="benchadmin")
        fermenter_user = CustomUser.objects.get(username="krautkeeper")
        self.assertEqual(admin_user.role, CustomUser.Role.ADMIN)
        self.assertEqual(fermenter_user.role, CustomUser.Role.FERMENTER)
        self.assertEqual(JarBatch.objects.filter(user=fermenter_user).count(), 3)


class BatchRouteAuthenticationTests(TestCase):
    """Verify every route in batches requires authentication and redirects to login."""

    def setUp(self):
        self.fermenter = CustomUser.objects.create_user(
            username="auth_fermenter",
            email="auth_fermenter@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Auth",
            last_name="Fermenter",
            role=CustomUser.Role.FERMENTER,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")
        self.kraut_tpl = RatioTemplate.objects.get(name="Classic 2.2% Kraut Brine")
        self.batch = JarBatch.objects.create(
            user=self.fermenter,
            ferment_type=self.sauerkraut,
            ratio_template=self.kraut_tpl,
            jar_id="AUTH-01",
            batch_name="Auth Guard Kraut",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=timezone.localdate() - timedelta(days=2),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )

    def test_anonymous_users_redirected_to_login_on_all_batches_routes(self):
        login_url = reverse("login")
        routes = [
            reverse("batch_list"),
            reverse("batch_create"),
            reverse("batch_detail", kwargs={"pk": self.batch.pk}),
            reverse("batch_edit", kwargs={"pk": self.batch.pk}),
            reverse("batch_delete", kwargs={"pk": self.batch.pk}),
            reverse("batch_archive_toggle", kwargs={"pk": self.batch.pk}),
            reverse("ratio_calculator"),
            reverse("reference_library"),
            reverse("ferment_type_create"),
            reverse("ferment_type_edit", kwargs={"pk": self.sauerkraut.pk}),
            reverse("ratio_template_create"),
            reverse("ratio_template_edit", kwargs={"pk": self.kraut_tpl.pk}),
        ]

        for url in routes:
            with self.subTest(method="GET", url=url):
                response = self.client.get(url)
                self.assertRedirects(
                    response,
                    f"{login_url}?next={url}",
                    fetch_redirect_response=False,
                )

        # Mutating POST requests by anonymous users must also redirect and leave DB untouched
        post_routes = [
            reverse("batch_create"),
            reverse("batch_edit", kwargs={"pk": self.batch.pk}),
            reverse("batch_delete", kwargs={"pk": self.batch.pk}),
            reverse("batch_archive_toggle", kwargs={"pk": self.batch.pk}),
            reverse("ferment_type_create"),
            reverse("ratio_template_create"),
        ]
        for url in post_routes:
            with self.subTest(method="POST", url=url):
                response = self.client.post(url, {})
                self.assertRedirects(
                    response,
                    f"{login_url}?next={url}",
                    fetch_redirect_response=False,
                )

        self.batch.refresh_from_db()
        self.assertFalse(self.batch.is_archived)
        self.assertTrue(JarBatch.objects.filter(pk=self.batch.pk).exists())


class CoreFeatureValidationTests(TestCase):
    """Server-side validation tests across calculator, reference library, and batch forms."""

    def setUp(self):
        self.fermenter = CustomUser.objects.create_user(
            username="val_fermenter",
            email="val_fermenter@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Val",
            last_name="Fermenter",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="val_admin",
            email="val_admin@fermentlog.test",
            password="BrineAdmin!2026",
            first_name="Val",
            last_name="Admin",
            role=CustomUser.Role.ADMIN,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")
        self.kraut_tpl = RatioTemplate.objects.get(name="Classic 2.2% Kraut Brine")

    def test_ratio_calculator_valid_and_invalid_inputs_flash_messages(self):
        self.client.force_login(self.fermenter)

        # Valid submission flashes a success message
        ok_resp = self.client.post(
            reverse("ratio_calculator"),
            {
                "jar_capacity": "1000.00",
                "headspace_percent": "15.00",
                "produce_weight_g": "300.00",
                "salt_ratio": "2.50",
                "sugar_ratio": "",
            },
        )
        self.assertEqual(ok_resp.status_code, 200)
        ok_msgs = [m.message for m in get_messages(ok_resp.wsgi_request)]
        self.assertTrue(any("Calculated working volume" in msg for msg in ok_msgs))

        # Invalid/negative values flash an error message and report field errors
        bad_resp = self.client.post(
            reverse("ratio_calculator"),
            {
                "jar_capacity": "-500.00",
                "headspace_percent": "75.00",
                "produce_weight_g": "-10.00",
                "salt_ratio": "150.00",
                "sugar_ratio": "-5.00",
            },
        )
        self.assertEqual(bad_resp.status_code, 200)
        form = bad_resp.context["form"]
        for field in (
            "jar_capacity",
            "headspace_percent",
            "produce_weight_g",
            "salt_ratio",
            "sugar_ratio",
        ):
            self.assertIn(field, form.errors)
        bad_msgs = [m.message for m in get_messages(bad_resp.wsgi_request)]
        self.assertTrue(any("Could not calculate ratios" in msg for msg in bad_msgs))

    def test_admin_can_edit_ferment_type_and_ratio_template(self):
        self.client.force_login(self.admin)

        ft_resp = self.client.post(
            reverse("ferment_type_edit", kwargs={"pk": self.sauerkraut.pk}),
            {
                "name": "sauerkraut",  # Same record case-variant should be permitted
                "description": "Lacto-fermented shredded cabbage baseline.",
                "default_cadence": "Daily burp · 14–28d",
                "recommended_vessel": "Ceramic Crock",
                "is_active": True,
            },
        )
        self.assertRedirects(ft_resp, reverse("reference_library"))
        self.sauerkraut.refresh_from_db()
        self.assertEqual(self.sauerkraut.recommended_vessel, "Ceramic Crock")

        tpl_resp = self.client.post(
            reverse("ratio_template_edit", kwargs={"pk": self.kraut_tpl.pk}),
            {
                "ferment_type": self.sauerkraut.pk,
                "name": "Classic 2.2% Kraut Brine",
                "salt_ratio": "2.35",
                "sugar_ratio": "",
                "default_duration_days": 24,
                "is_active": True,
            },
        )
        self.assertRedirects(tpl_resp, reverse("reference_library"))
        self.kraut_tpl.refresh_from_db()
        self.assertEqual(self.kraut_tpl.salt_ratio, Decimal("2.35"))
        self.assertEqual(self.kraut_tpl.default_duration_days, 24)

    def test_ferment_type_form_rejects_ci_duplicate_and_whitespace_name(self):
        self.client.force_login(self.admin)
        initial_count = FermentType.objects.count()

        # Case-insensitive duplicate name
        dup_resp = self.client.post(
            reverse("ferment_type_create"),
            {
                "name": "  sAuErKrAuT  ",
                "description": "Duplicate variant",
                "default_cadence": "Daily burp",
                "recommended_vessel": "Glass Mason Jar",
                "is_active": True,
            },
        )
        self.assertEqual(dup_resp.status_code, 200)
        self.assertIn("name", dup_resp.context["form"].errors)

        # Whitespace-only name
        blank_resp = self.client.post(
            reverse("ferment_type_create"),
            {
                "name": "     ",
                "description": "Empty name",
                "is_active": True,
            },
        )
        self.assertEqual(blank_resp.status_code, 200)
        self.assertIn("name", blank_resp.context["form"].errors)
        self.assertEqual(FermentType.objects.count(), initial_count)

    def test_ratio_template_form_server_side_validation(self):
        self.client.force_login(self.admin)
        initial_count = RatioTemplate.objects.count()

        # Out-of-range salt/sugar & negative duration (must return 200 form error, not 500)
        low_resp = self.client.post(
            reverse("ratio_template_create"),
            {
                "ferment_type": self.sauerkraut.pk,
                "name": "Invalid Low Bounds",
                "salt_ratio": "-1.00",
                "sugar_ratio": "-0.50",
                "default_duration_days": -3,
                "is_active": True,
            },
        )
        self.assertEqual(low_resp.status_code, 200)
        low_errors = low_resp.context["form"].errors
        self.assertIn("salt_ratio", low_errors)
        self.assertIn("sugar_ratio", low_errors)
        self.assertIn("default_duration_days", low_errors)

        # Over-maximum salt/sugar & huge duration (> 3650)
        high_resp = self.client.post(
            reverse("ratio_template_create"),
            {
                "ferment_type": self.sauerkraut.pk,
                "name": "Invalid High Bounds",
                "salt_ratio": "105.00",
                "sugar_ratio": "120.00",
                "default_duration_days": 5000,
                "is_active": True,
            },
        )
        self.assertEqual(high_resp.status_code, 200)
        high_errors = high_resp.context["form"].errors
        self.assertIn("salt_ratio", high_errors)
        self.assertIn("sugar_ratio", high_errors)
        self.assertIn("default_duration_days", high_errors)

        # Both salt_ratio and sugar_ratio blank
        both_blank_resp = self.client.post(
            reverse("ratio_template_create"),
            {
                "ferment_type": self.sauerkraut.pk,
                "name": "Empty Ratios Template",
                "salt_ratio": "",
                "sugar_ratio": "",
                "default_duration_days": 14,
                "is_active": True,
            },
        )
        self.assertEqual(both_blank_resp.status_code, 200)
        self.assertTrue(both_blank_resp.context["form"].non_field_errors())

        # Case-insensitive duplicate (ferment_type, name)
        ci_dup_resp = self.client.post(
            reverse("ratio_template_create"),
            {
                "ferment_type": self.sauerkraut.pk,
                "name": "classic 2.2% kraut brine",
                "salt_ratio": "2.20",
                "sugar_ratio": "",
                "default_duration_days": 14,
                "is_active": True,
            },
        )
        self.assertEqual(ci_dup_resp.status_code, 200)
        self.assertIn("name", ci_dup_resp.context["form"].errors)
        self.assertEqual(RatioTemplate.objects.count(), initial_count)

    def test_jar_batch_form_rejects_future_and_inconsistent_dates(self):
        self.client.force_login(self.fermenter)
        today = timezone.localdate()
        base = {
            "batch_name": "Date Guard Batch",
            "ferment_type": self.sauerkraut.pk,
            "jar_capacity": "1000.00",
            "vessel_material": "Glass Mason Jar",
            "target_duration_days": 14,
            "salt_ratio": "2.20",
            "sugar_ratio": "",
            "ingredients_notes": "Cabbage and sea salt.",
        }

        # Future start_date
        r1 = self.client.post(
            reverse("batch_create"),
            {
                **base,
                "jar_id": "DATE-01",
                "start_date": (today + timedelta(days=2)).isoformat(),
                "status": JarBatch.Status.FERMENTING,
                "completion_date": "",
            },
        )
        self.assertEqual(r1.status_code, 200)
        self.assertIn("start_date", r1.context["form"].errors)

        # Future completion_date on COMPLETED
        r2 = self.client.post(
            reverse("batch_create"),
            {
                **base,
                "jar_id": "DATE-02",
                "start_date": (today - timedelta(days=5)).isoformat(),
                "status": JarBatch.Status.COMPLETED,
                "completion_date": (today + timedelta(days=1)).isoformat(),
            },
        )
        self.assertEqual(r2.status_code, 200)
        self.assertIn("completion_date", r2.context["form"].errors)

        # completion_date earlier than start_date
        r3 = self.client.post(
            reverse("batch_create"),
            {
                **base,
                "jar_id": "DATE-03",
                "start_date": (today - timedelta(days=3)).isoformat(),
                "status": JarBatch.Status.COMPLETED,
                "completion_date": (today - timedelta(days=6)).isoformat(),
            },
        )
        self.assertEqual(r3.status_code, 200)
        self.assertIn("completion_date", r3.context["form"].errors)

        # completion_date provided while status is FERMENTING
        r4 = self.client.post(
            reverse("batch_create"),
            {
                **base,
                "jar_id": "DATE-04",
                "start_date": (today - timedelta(days=5)).isoformat(),
                "status": JarBatch.Status.FERMENTING,
                "completion_date": (today - timedelta(days=1)).isoformat(),
            },
        )
        self.assertEqual(r4.status_code, 200)
        self.assertIn("completion_date", r4.context["form"].errors)

        # Missing completion_date when status is COMPLETED
        r5 = self.client.post(
            reverse("batch_create"),
            {
                **base,
                "jar_id": "DATE-05",
                "start_date": (today - timedelta(days=5)).isoformat(),
                "status": JarBatch.Status.COMPLETED,
                "completion_date": "",
            },
        )
        self.assertEqual(r5.status_code, 200)
        self.assertIn("completion_date", r5.context["form"].errors)
        self.assertEqual(JarBatch.objects.filter(user=self.fermenter).count(), 0)

    def test_jar_batch_form_rejects_out_of_range_numeric_inputs(self):
        self.client.force_login(self.fermenter)
        today = timezone.localdate()

        # Below minimum bounds
        low_resp = self.client.post(
            reverse("batch_create"),
            {
                "jar_id": "NUM-LOW",
                "batch_name": "Low Bounds",
                "ferment_type": self.sauerkraut.pk,
                "jar_capacity": "-50.00",
                "vessel_material": "Glass Mason Jar",
                "start_date": today.isoformat(),
                "target_duration_days": -2,
                "salt_ratio": "-1.00",
                "sugar_ratio": "-2.00",
                "status": JarBatch.Status.FERMENTING,
                "completion_date": "",
            },
        )
        self.assertEqual(low_resp.status_code, 200)
        low_errors = low_resp.context["form"].errors
        for field in ("jar_capacity", "target_duration_days", "salt_ratio", "sugar_ratio"):
            self.assertIn(field, low_errors)

        # Above maximum bounds
        high_resp = self.client.post(
            reverse("batch_create"),
            {
                "jar_id": "NUM-HIGH",
                "batch_name": "High Bounds",
                "ferment_type": self.sauerkraut.pk,
                "jar_capacity": "100001.00",
                "vessel_material": "Glass Mason Jar",
                "start_date": today.isoformat(),
                "target_duration_days": 4000,
                "salt_ratio": "101.00",
                "sugar_ratio": "150.00",
                "status": JarBatch.Status.FERMENTING,
                "completion_date": "",
            },
        )
        self.assertEqual(high_resp.status_code, 200)
        high_errors = high_resp.context["form"].errors
        for field in ("jar_capacity", "target_duration_days", "salt_ratio", "sugar_ratio"):
            self.assertIn(field, high_errors)

        self.assertEqual(JarBatch.objects.filter(user=self.fermenter).count(), 0)


class CoreFeatureSecurityAndAccessTests(TestCase):
    """IDOR protection, role enforcement, and HTTP method restrictions."""

    def setUp(self):
        self.owner = CustomUser.objects.create_user(
            username="sec_owner",
            email="sec_owner@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Owner",
            last_name="One",
            role=CustomUser.Role.FERMENTER,
        )
        self.other = CustomUser.objects.create_user(
            username="sec_other",
            email="sec_other@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Other",
            last_name="Two",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="sec_admin",
            email="sec_admin@fermentlog.test",
            password="BrineAdmin!2026",
            first_name="Admin",
            last_name="Three",
            role=CustomUser.Role.ADMIN,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")
        self.kraut_tpl = RatioTemplate.objects.get(name="Classic 2.2% Kraut Brine")
        self.batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            ratio_template=self.kraut_tpl,
            jar_id="SEC-01",
            batch_name="Private Kraut Batch",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=timezone.localdate() - timedelta(days=4),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
            ingredients_notes="Original notes.",
        )

    def test_idor_blocked_on_get_and_post_for_all_batch_routes(self):
        self.client.force_login(self.other)

        # GET checks
        self.assertEqual(
            self.client.get(reverse("batch_detail", kwargs={"pk": self.batch.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("batch_edit", kwargs={"pk": self.batch.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("batch_delete", kwargs={"pk": self.batch.pk})).status_code,
            403,
        )

        # POST edit attempt must return 403 and leave batch untouched
        edit_post = self.client.post(
            reverse("batch_edit", kwargs={"pk": self.batch.pk}),
            {
                "jar_id": "HIJACK-99",
                "batch_name": "Tampered Name",
                "ferment_type": self.sauerkraut.pk,
                "jar_capacity": "500.00",
                "vessel_material": "Glass Mason Jar",
                "start_date": self.batch.start_date.isoformat(),
                "target_duration_days": 7,
                "salt_ratio": "5.00",
                "status": JarBatch.Status.FERMENTING,
                "completion_date": "",
                "ingredients_notes": "Hijacked!",
            },
        )
        self.assertEqual(edit_post.status_code, 403)

        # POST archive toggle attempt must return 403
        arch_post = self.client.post(
            reverse("batch_archive_toggle", kwargs={"pk": self.batch.pk})
        )
        self.assertEqual(arch_post.status_code, 403)

        # POST delete attempt must return 403
        del_post = self.client.post(
            reverse("batch_delete", kwargs={"pk": self.batch.pk})
        )
        self.assertEqual(del_post.status_code, 403)

        # Verify record is completely untouched
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.jar_id, "SEC-01")
        self.assertEqual(self.batch.batch_name, "Private Kraut Batch")
        self.assertEqual(self.batch.salt_ratio, Decimal("2.20"))
        self.assertFalse(self.batch.is_archived)

    def test_admin_blocked_on_ratio_calculator_and_fermenter_batch_views(self):
        self.client.force_login(self.admin)

        self.assertEqual(self.client.get(reverse("ratio_calculator")).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("ratio_calculator"),
                {"jar_capacity": "1000.00", "headspace_percent": "15.00", "salt_ratio": "2.20"},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get(reverse("batch_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("batch_create")).status_code, 403)
        self.assertEqual(self.client.post(reverse("batch_create"), {}).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("batch_detail", kwargs={"pk": self.batch.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("batch_edit", kwargs={"pk": self.batch.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse("batch_edit", kwargs={"pk": self.batch.pk}), {}).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("batch_delete", kwargs={"pk": self.batch.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse("batch_delete", kwargs={"pk": self.batch.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("batch_archive_toggle", kwargs={"pk": self.batch.pk})
            ).status_code,
            403,
        )
        self.assertTrue(JarBatch.objects.filter(pk=self.batch.pk).exists())

    def test_fermenter_blocked_on_all_reference_library_management_views(self):
        self.client.force_login(self.owner)
        admin_routes = [
            reverse("reference_library"),
            reverse("ferment_type_create"),
            reverse("ferment_type_edit", kwargs={"pk": self.sauerkraut.pk}),
            reverse("ratio_template_create"),
            reverse("ratio_template_edit", kwargs={"pk": self.kraut_tpl.pk}),
        ]
        for url in admin_routes:
            with self.subTest(method="GET", url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

        for url in admin_routes[1:]:
            with self.subTest(method="POST", url=url):
                self.assertEqual(
                    self.client.post(url, {"name": "Unauthorized Mutation"}).status_code,
                    403,
                )

        self.sauerkraut.refresh_from_db()
        self.kraut_tpl.refresh_from_db()
        self.assertEqual(self.sauerkraut.name, "Sauerkraut")
        self.assertEqual(self.kraut_tpl.name, "Classic 2.2% Kraut Brine")

    def test_post_only_enforcement_for_archive_and_delete(self):
        self.client.force_login(self.owner)

        # GET to batch_archive_toggle must return 405 Method Not Allowed
        arch_get = self.client.get(
            reverse("batch_archive_toggle", kwargs={"pk": self.batch.pk})
        )
        self.assertEqual(arch_get.status_code, 405)
        self.batch.refresh_from_db()
        self.assertFalse(self.batch.is_archived)

        # GET to batch_delete renders confirmation page and does NOT delete
        del_get = self.client.get(reverse("batch_delete", kwargs={"pk": self.batch.pk}))
        self.assertEqual(del_get.status_code, 200)
        self.assertTemplateUsed(del_get, "batches/batch_confirm_delete.html")
        self.assertTrue(JarBatch.objects.filter(pk=self.batch.pk).exists())


class ErrorHandlingAndIntegrityTests(TestCase):
    """Custom 404/500 pages, FK on_delete rules, model full_clean(), and XSS auto-escaping."""

    def setUp(self):
        self.owner = CustomUser.objects.create_user(
            username="int_owner",
            email="int_owner@fermentlog.test",
            password="BrineBatch!2026",
            first_name="Integrity",
            last_name="Tester",
            role=CustomUser.Role.FERMENTER,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")
        self.kimchi = FermentType.objects.get(name="Kimchi")
        self.kraut_tpl = RatioTemplate.objects.get(name="Classic 2.2% Kraut Brine")

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
    def test_custom_404_page_for_nonexistent_batch_and_unknown_url(self):
        self.client.force_login(self.owner)

        missing_batch = self.client.get("/batches/999999/")
        self.assertEqual(missing_batch.status_code, 404)
        self.assertTemplateUsed(missing_batch, "404.html")
        self.assertContains(missing_batch, "404 · Page not found", status_code=404)
        self.assertNotContains(missing_batch, "Traceback", status_code=404)

        missing_edit = self.client.get("/batches/999999/edit/")
        self.assertEqual(missing_edit.status_code, 404)
        self.assertTemplateUsed(missing_edit, "404.html")

        missing_archive = self.client.post("/batches/999999/archive/")
        self.assertEqual(missing_archive.status_code, 404)
        self.assertTemplateUsed(missing_archive, "404.html")

        unknown_url = self.client.get("/does-not-exist/")
        self.assertEqual(unknown_url.status_code, 404)
        self.assertTemplateUsed(unknown_url, "404.html")
        self.assertContains(unknown_url, "Empty shelf", status_code=404)
        self.assertNotContains(unknown_url, "Traceback", status_code=404)

    def test_custom_500_template_renders_cleanly_with_empty_context(self):
        rendered = render_to_string("500.html", {})
        self.assertIn("500 · Server error", rendered)
        self.assertIn("Something stalled", rendered)
        self.assertIn("FermentLog", rendered)

    def test_on_delete_protect_prevents_deleting_ferment_type_with_batches(self):
        custom_type = FermentType.objects.create(
            name="Protected Tepache",
            description="Pineapple rind ferment.",
        )
        batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=custom_type,
            jar_id="PROT-01",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=timezone.localdate() - timedelta(days=2),
            target_duration_days=5,
            status=JarBatch.Status.FERMENTING,
            sugar_ratio=Decimal("8.00"),
        )

        with self.assertRaises(ProtectedError):
            custom_type.delete()

        self.assertTrue(FermentType.objects.filter(pk=custom_type.pk).exists())
        self.assertTrue(JarBatch.objects.filter(pk=batch.pk).exists())

    def test_on_delete_set_null_clears_batch_ratio_template_when_deleted(self):
        disposable_tpl = RatioTemplate.objects.create(
            ferment_type=self.sauerkraut,
            name="Temporary 2.8% Test Brine",
            salt_ratio=Decimal("2.80"),
            default_duration_days=14,
        )
        batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            ratio_template=disposable_tpl,
            jar_id="SETNULL-01",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=timezone.localdate() - timedelta(days=1),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.80"),
        )

        disposable_tpl.delete()
        batch.refresh_from_db()
        self.assertIsNone(batch.ratio_template)
        self.assertEqual(batch.salt_ratio, Decimal("2.80"))

    def test_jar_batch_and_ratio_template_full_clean_enforce_model_rules(self):
        today = timezone.localdate()
        JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="CLEAN-01",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=today - timedelta(days=3),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )

        # Model-level duplicate jar_id (BR-03), mismatched template (BR-05), future start_date,
        # bad completion_date (BR-09), and out-of-range ratios/capacity
        invalid_batch = JarBatch(
            user=self.owner,
            ferment_type=self.kimchi,
            ratio_template=self.kraut_tpl,
            jar_id="clean-01",
            jar_capacity=Decimal("0.00"),
            vessel_material="Glass Mason Jar",
            start_date=today + timedelta(days=3),
            target_duration_days=5000,
            status=JarBatch.Status.COMPLETED,
            completion_date=None,
            salt_ratio=Decimal("120.00"),
            sugar_ratio=Decimal("-5.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            invalid_batch.full_clean()
        err_dict = ctx.exception.message_dict
        for field in (
            "jar_id",
            "ratio_template",
            "jar_capacity",
            "start_date",
            "target_duration_days",
            "completion_date",
            "salt_ratio",
            "sugar_ratio",
        ):
            self.assertIn(field, err_dict)

        # RatioTemplate.full_clean() requires at least salt_ratio or sugar_ratio
        empty_tpl = RatioTemplate(
            ferment_type=self.sauerkraut,
            name="Blank Ratios Model Check",
            salt_ratio=None,
            sugar_ratio=None,
            default_duration_days=10,
        )
        with self.assertRaises(ValidationError):
            empty_tpl.full_clean()

    def test_xss_payload_in_batch_notes_and_name_is_auto_escaped(self):
        self.client.force_login(self.owner)
        xss_script = "<script>alert(1)</script>"
        batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="XSS-01",
            batch_name=f"Safe Kraut {xss_script}",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=timezone.localdate() - timedelta(days=1),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
            ingredients_notes=f"Cabbage + {xss_script}",
        )

        detail_resp = self.client.get(reverse("batch_detail", kwargs={"pk": batch.pk}))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertNotContains(detail_resp, xss_script)
        self.assertContains(detail_resp, "&lt;script&gt;alert(1)&lt;/script&gt;")

        list_resp = self.client.get(reverse("batch_list"))
        self.assertEqual(list_resp.status_code, 200)
        self.assertNotContains(list_resp, xss_script)
        self.assertContains(list_resp, "&lt;script&gt;alert(1)&lt;/script&gt;")


class MaintenanceTaskTests(TestCase):
    """Auto-generation, safe regeneration, POST-only toggles, validation, and IDOR checks."""

    def setUp(self):
        self.password = "BrineBatch!2026"
        self.owner = CustomUser.objects.create_user(
            username="task_owner",
            email="task_owner@fermentlog.test",
            password=self.password,
            first_name="Task",
            last_name="Owner",
            role=CustomUser.Role.FERMENTER,
        )
        self.other = CustomUser.objects.create_user(
            username="task_other",
            email="task_other@fermentlog.test",
            password=self.password,
            first_name="Other",
            last_name="User",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="task_admin",
            email="task_admin@fermentlog.test",
            password=self.password,
            first_name="Task",
            last_name="Admin",
            role=CustomUser.Role.ADMIN,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")

    def test_batch_create_auto_generates_schedule_and_start_date_edit_preserves_completed(self):
        self.client.force_login(self.owner)
        start = timezone.localdate() - timedelta(days=4)
        create_resp = self.client.post(
            reverse("batch_create"),
            {
                "jar_id": "TASK-01",
                "batch_name": "Scheduled Kraut",
                "ferment_type": self.sauerkraut.pk,
                "jar_capacity": "1000.00",
                "vessel_material": "Glass Mason Jar",
                "start_date": start.isoformat(),
                "target_duration_days": "14",
                "salt_ratio": "2.20",
                "status": JarBatch.Status.FERMENTING,
            },
        )
        batch = JarBatch.objects.get(user=self.owner, jar_id="TASK-01")
        self.assertRedirects(create_resp, reverse("batch_detail", kwargs={"pk": batch.pk}))
        self.assertGreaterEqual(batch.maintenance_tasks.count(), 6)

        # Complete the first task and verify editing start_date keeps completed tasks intact
        first_task = batch.maintenance_tasks.order_by("scheduled_date").first()
        toggle_resp = self.client.post(
            reverse("task_toggle", kwargs={"pk": first_task.pk}),
            {"next": reverse("task_list")},
        )
        self.assertRedirects(toggle_resp, reverse("task_list"))
        first_task.refresh_from_db()
        self.assertEqual(first_task.status, MaintenanceTask.Status.COMPLETED)
        self.assertIsNotNone(first_task.completed_at)

        new_start = start - timedelta(days=2)
        edit_resp = self.client.post(
            reverse("batch_edit", kwargs={"pk": batch.pk}),
            {
                "jar_id": "TASK-01",
                "batch_name": "Scheduled Kraut",
                "ferment_type": self.sauerkraut.pk,
                "jar_capacity": "1000.00",
                "vessel_material": "Glass Mason Jar",
                "start_date": new_start.isoformat(),
                "target_duration_days": "14",
                "salt_ratio": "2.20",
                "status": JarBatch.Status.FERMENTING,
            },
        )
        self.assertRedirects(edit_resp, reverse("batch_detail", kwargs={"pk": batch.pk}))
        self.assertTrue(
            batch.maintenance_tasks.filter(
                pk=first_task.pk, status=MaintenanceTask.Status.COMPLETED
            ).exists()
        )
        self.assertTrue(
            batch.maintenance_tasks.filter(
                status=MaintenanceTask.Status.PENDING,
                scheduled_date=new_start + timedelta(days=14),
            ).exists()
        )

    def test_manual_task_validation_and_delete_confirmation(self):
        self.client.force_login(self.owner)
        start = timezone.localdate() - timedelta(days=5)
        batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="TASK-VAL",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=start,
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )

        # Reject blank task_type and scheduled_date before batch.start_date
        bad_resp = self.client.post(
            reverse("task_create", kwargs={"batch_pk": batch.pk}),
            {
                "task_type": "   ",
                "scheduled_date": (start - timedelta(days=1)).isoformat(),
            },
        )
        self.assertEqual(bad_resp.status_code, 200)
        self.assertEqual(batch.maintenance_tasks.count(), 0)

        good_resp = self.client.post(
            reverse("task_create", kwargs={"batch_pk": batch.pk}),
            {
                "task_type": "Skim surface brine",
                "scheduled_date": timezone.localdate().isoformat(),
                "notes": "Check weight stone placement",
            },
        )
        self.assertRedirects(good_resp, reverse("batch_detail", kwargs={"pk": batch.pk}))
        task = batch.maintenance_tasks.get(task_type="Skim surface brine")
        self.assertFalse(task.is_auto_generated)

        # GET on task_delete renders confirmation; POST deletes it
        del_get = self.client.get(reverse("task_delete", kwargs={"pk": task.pk}))
        self.assertEqual(del_get.status_code, 200)
        self.assertTemplateUsed(del_get, "batches/task_confirm_delete.html")
        del_post = self.client.post(reverse("task_delete", kwargs={"pk": task.pk}))
        self.assertRedirects(del_post, reverse("batch_detail", kwargs={"pk": batch.pk}))
        self.assertFalse(MaintenanceTask.objects.filter(pk=task.pk).exists())

    def test_task_access_control_post_only_and_idor(self):
        batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="TASK-SEC",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=timezone.localdate() - timedelta(days=2),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )
        task = MaintenanceTask.objects.create(
            batch=batch,
            task_type="Burp jar",
            scheduled_date=timezone.localdate(),
        )

        # Anonymous redirected to login
        self.assertRedirects(
            self.client.get(reverse("task_list")),
            f"{reverse('login')}?next={reverse('task_list')}",
        )

        # Admin blocked (403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("task_list")).status_code, 403)

        # Another fermenter blocked (403) on create, toggle, delete, regenerate
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse("task_create", kwargs={"batch_pk": batch.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse("task_toggle", kwargs={"pk": task.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse("task_delete", kwargs={"pk": task.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("batch_regenerate_tasks", kwargs={"pk": batch.pk})
            ).status_code,
            403,
        )

        # Owner GET to POST-only endpoints returns 405
        self.client.force_login(self.owner)
        self.assertEqual(
            self.client.get(reverse("task_toggle", kwargs={"pk": task.pk})).status_code,
            405,
        )
        self.assertEqual(
            self.client.get(
                reverse("batch_regenerate_tasks", kwargs={"pk": batch.pk})
            ).status_code,
            405,
        )


class InspectionLogTests(TestCase):
    """Taste & inspection CRUD, pH/date/final validation, batch completion sync, and IDOR."""

    def setUp(self):
        self.password = "BrineBatch!2026"
        self.owner = CustomUser.objects.create_user(
            username="insp_owner",
            email="insp_owner@fermentlog.test",
            password=self.password,
            first_name="Insp",
            last_name="Owner",
            role=CustomUser.Role.FERMENTER,
        )
        self.other = CustomUser.objects.create_user(
            username="insp_other",
            email="insp_other@fermentlog.test",
            password=self.password,
            first_name="Other",
            last_name="User",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="insp_admin",
            email="insp_admin@fermentlog.test",
            password=self.password,
            first_name="Insp",
            last_name="Admin",
            role=CustomUser.Role.ADMIN,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")
        self.start = timezone.localdate() - timedelta(days=8)
        self.batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="INSP-01",
            batch_name="Inspection Kraut",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=self.start,
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )

    def test_inspection_crud_and_complete_batch_sync(self):
        self.client.force_login(self.owner)
        today = timezone.localdate()

        create_resp = self.client.post(
            reverse("inspection_create", kwargs={"batch_pk": self.batch.pk}),
            {
                "inspection_date": (today - timedelta(days=2)).isoformat(),
                "ph_reading": "3.90",
                "flavor_profile": "Crisp tang",
                "visual_notes": "Clear brine and steady bubbles.",
                "is_final": False,
            },
        )
        self.assertRedirects(
            create_resp, reverse("batch_detail", kwargs={"pk": self.batch.pk})
        )
        log = self.batch.inspection_logs.get()
        self.assertEqual(log.ph_reading, Decimal("3.90"))

        edit_resp = self.client.post(
            reverse("inspection_edit", kwargs={"pk": log.pk}),
            {
                "inspection_date": today.isoformat(),
                "ph_reading": "3.55",
                "flavor_profile": "Balanced bright acidity",
                "visual_notes": "Bottled in swing-top jars.",
                "bottling_date": today.isoformat(),
                "is_final": True,
                "complete_batch": True,
            },
        )
        self.assertRedirects(
            edit_resp, reverse("batch_detail", kwargs={"pk": self.batch.pk})
        )
        log.refresh_from_db()
        self.batch.refresh_from_db()
        self.assertTrue(log.is_final)
        self.assertEqual(self.batch.status, JarBatch.Status.COMPLETED)
        self.assertEqual(self.batch.completion_date, today)

        del_get = self.client.get(reverse("inspection_delete", kwargs={"pk": log.pk}))
        self.assertEqual(del_get.status_code, 200)
        self.assertTemplateUsed(del_get, "batches/inspection_confirm_delete.html")

        del_post = self.client.post(reverse("inspection_delete", kwargs={"pk": log.pk}))
        self.assertRedirects(
            del_post, reverse("batch_detail", kwargs={"pk": self.batch.pk})
        )
        self.assertFalse(InspectionLog.objects.filter(pk=log.pk).exists())

    def test_inspection_validation_rejects_bad_ph_dates_empty_and_missing_bottling(self):
        self.client.force_login(self.owner)
        today = timezone.localdate()

        # Out-of-range pH, future date, and is_final without bottling_date
        bad_resp = self.client.post(
            reverse("inspection_create", kwargs={"batch_pk": self.batch.pk}),
            {
                "inspection_date": (today + timedelta(days=1)).isoformat(),
                "ph_reading": "14.50",
                "flavor_profile": "Too high",
                "is_final": True,
            },
        )
        self.assertEqual(bad_resp.status_code, 200)
        self.assertEqual(self.batch.inspection_logs.count(), 0)

        # Empty observations and date before batch start_date
        empty_resp = self.client.post(
            reverse("inspection_create", kwargs={"batch_pk": self.batch.pk}),
            {
                "inspection_date": (self.start - timedelta(days=1)).isoformat(),
                "ph_reading": "",
                "flavor_profile": "   ",
                "visual_notes": "",
            },
        )
        self.assertEqual(empty_resp.status_code, 200)
        self.assertEqual(self.batch.inspection_logs.count(), 0)

        # Model full_clean rejects negative pH
        bad_model = InspectionLog(
            batch=self.batch,
            inspection_date=today,
            ph_reading=Decimal("-0.50"),
            flavor_profile="Sharp",
        )
        with self.assertRaises(ValidationError):
            bad_model.full_clean()

    def test_inspection_access_control_and_idor(self):
        log = InspectionLog.objects.create(
            batch=self.batch,
            inspection_date=timezone.localdate(),
            ph_reading=Decimal("4.00"),
            flavor_profile="Mild tang",
        )

        # Anonymous redirected
        create_url = reverse("inspection_create", kwargs={"batch_pk": self.batch.pk})
        self.assertRedirects(
            self.client.get(create_url),
            f"{reverse('login')}?next={create_url}",
        )

        # Admin blocked (403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(create_url).status_code, 403)

        # Other fermenter blocked (403) on create/edit/delete
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(create_url).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("inspection_edit", kwargs={"pk": log.pk})).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("inspection_delete", kwargs={"pk": log.pk})
            ).status_code,
            403,
        )


class BatchReportsTests(TestCase):
    """Owner-scoped summary report analytics, empty states, and role access."""

    def setUp(self):
        self.password = "BrineBatch!2026"
        self.owner = CustomUser.objects.create_user(
            username="rep_owner",
            email="rep_owner@fermentlog.test",
            password=self.password,
            first_name="Report",
            last_name="Owner",
            role=CustomUser.Role.FERMENTER,
        )
        self.other = CustomUser.objects.create_user(
            username="rep_other",
            email="rep_other@fermentlog.test",
            password=self.password,
            first_name="Other",
            last_name="User",
            role=CustomUser.Role.FERMENTER,
        )
        self.admin = CustomUser.objects.create_user(
            username="rep_admin",
            email="rep_admin@fermentlog.test",
            password=self.password,
            first_name="Rep",
            last_name="Admin",
            role=CustomUser.Role.ADMIN,
        )
        self.sauerkraut = FermentType.objects.get(name="Sauerkraut")

    def test_reports_empty_state_and_role_restrictions(self):
        url = reverse("batch_reports")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.owner)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["total_batches"], 0)
        self.assertEqual(resp.context["completion_rate"], 0.0)
        self.assertIsNone(resp.context["avg_duration_days"])
        self.assertIsNone(resp.context["avg_ph"])

    def test_reports_computes_owner_scoped_metrics_and_excludes_other_users(self):
        today = timezone.localdate()
        completed_batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="REP-01",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=today - timedelta(days=12),
            target_duration_days=10,
            status=JarBatch.Status.COMPLETED,
            completion_date=today - timedelta(days=2),
            salt_ratio=Decimal("2.20"),
        )
        JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="REP-02",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=today - timedelta(days=3),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )
        InspectionLog.objects.create(
            batch=completed_batch,
            inspection_date=today - timedelta(days=2),
            ph_reading=Decimal("3.40"),
            flavor_profile="Crisp, Tangy",
            bottling_date=today - timedelta(days=2),
            is_final=True,
        )
        MaintenanceTask.objects.create(
            batch=completed_batch,
            task_type="Final bottle",
            scheduled_date=today - timedelta(days=2),
            status=MaintenanceTask.Status.COMPLETED,
            completed_at=timezone.now(),
        )

        # Other user's data must not bleed into owner's report
        other_batch = JarBatch.objects.create(
            user=self.other,
            ferment_type=self.sauerkraut,
            jar_id="OTHER-99",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=today - timedelta(days=20),
            target_duration_days=20,
            status=JarBatch.Status.COMPLETED,
            completion_date=today,
            salt_ratio=Decimal("2.20"),
        )
        InspectionLog.objects.create(
            batch=other_batch,
            inspection_date=today,
            ph_reading=Decimal("9.90"),
            flavor_profile="Secret Other Flavor",
            bottling_date=today,
            is_final=True,
        )

        self.client.force_login(self.owner)
        resp = self.client.get(reverse("batch_reports"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["total_batches"], 2)
        self.assertEqual(resp.context["completed_count"], 1)
        self.assertEqual(resp.context["completion_rate"], 50.0)
        self.assertEqual(resp.context["avg_duration_days"], 10.0)
        self.assertEqual(resp.context["avg_ph"], Decimal("3.40"))
        self.assertEqual(resp.context["task_completion_rate"], 100.0)
        self.assertContains(resp, "Crisp")
        self.assertNotContains(resp, "Secret Other Flavor")
        self.assertNotContains(resp, "OTHER-99")

    def test_move_to_cold_storage_quick_action_and_security(self):
        today = timezone.localdate()
        batch = JarBatch.objects.create(
            user=self.owner,
            ferment_type=self.sauerkraut,
            jar_id="COLD-01",
            jar_capacity=Decimal("1000.00"),
            vessel_material="Glass Mason Jar",
            start_date=today - timedelta(days=5),
            target_duration_days=14,
            status=JarBatch.Status.FERMENTING,
            salt_ratio=Decimal("2.20"),
        )
        url = reverse("batch_move_cold_storage", kwargs={"pk": batch.pk})

        # Anonymous redirected
        self.assertRedirects(self.client.post(url), f"{reverse('login')}?next={url}")

        # Admin and another user blocked (403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url).status_code, 403)

        # Owner GET returns 405; POST moves to COLD STORAGE
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(url).status_code, 405)
        resp = self.client.post(url)
        self.assertRedirects(resp, reverse("batch_detail", kwargs={"pk": batch.pk}))
        batch.refresh_from_db()
        self.assertEqual(batch.status, JarBatch.Status.COLD_STORAGE)

        # Completed batch is not reverted
        batch.status = JarBatch.Status.COMPLETED
        batch.completion_date = today
        batch.save()
        self.client.post(url)
        batch.refresh_from_db()
        self.assertEqual(batch.status, JarBatch.Status.COMPLETED)
