import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from enterprise.models import EnterpriseDatabase, InformationBase
from enterprise.views import SESSION_INFOBASE_ALIAS, SESSION_INFOBASE_ID


class InformationBaseSelectionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="enterprise-user",
            password="pass12345",
        )
        self.client.force_login(self.user)

    def test_select_page_shows_registered_bases(self):
        InformationBase.objects.create(display_name="Основна база", database_alias="default")

        response = self.client.get(reverse("enterprise:infobase_select"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Вибір інформаційної бази")
        self.assertContains(response, "Основна база")

    def test_enter_saves_selected_base_in_session(self):
        infobase = InformationBase.objects.create(display_name="Основна база", database_alias="default")

        response = self.client.post(
            reverse("enterprise:infobase_select"),
            {"selected_base": infobase.pk, "action": "enter"},
        )

        self.assertRedirects(response, reverse("enterprise:accounting_workspace"))
        self.assertEqual(self.client.session[SESSION_INFOBASE_ID], infobase.pk)
        self.assertEqual(self.client.session[SESSION_INFOBASE_ALIAS], "default")

    def test_anonymous_enter_saves_base_and_redirects_to_login(self):
        self.client.logout()
        infobase = InformationBase.objects.create(display_name="Основна база", database_alias="default")

        response = self.client.post(
            reverse("enterprise:infobase_select"),
            {"selected_base": infobase.pk, "action": "enterprise"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])
        self.assertIn(reverse("enterprise:accounting_workspace"), response["Location"])
        self.assertEqual(self.client.session[SESSION_INFOBASE_ID], infobase.pk)
        self.assertEqual(self.client.session[SESSION_INFOBASE_ALIAS], "default")

    def test_anonymous_configurator_saves_base_and_redirects_to_login(self):
        self.client.logout()
        infobase = InformationBase.objects.create(display_name="Основна база", database_alias="default")

        response = self.client.post(
            reverse("enterprise:infobase_select"),
            {"selected_base": infobase.pk, "action": "configurator"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])
        self.assertIn(reverse("configurator:index"), response["Location"])
        self.assertEqual(self.client.session[SESSION_INFOBASE_ID], infobase.pk)
        self.assertEqual(self.client.session[SESSION_INFOBASE_ALIAS], "default")

    def test_form_allows_only_configured_database_aliases(self):
        response = self.client.post(
            reverse("enterprise:infobase_add"),
            {
                "display_name": "Зовнішня база",
                "database_alias": "not_configured",
                "is_active": "on",
                "sort_order": "0",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(InformationBase.objects.filter(display_name="Зовнішня база").exists())

    def test_create_database_adds_alias_to_information_base_select(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with override_settings(ENTERPRISE_DATABASES_DIR=Path(temp_dir)):
                response = self.client.post(
                    reverse("enterprise:database_create"),
                    {"display_name": "База 2026", "alias": "base_2026"},
                )

                self.assertRedirects(response, reverse("enterprise:infobase_add"))
                database = EnterpriseDatabase.objects.get(alias="base_2026")
                self.assertTrue(Path(database.name).exists())

                add_response = self.client.get(reverse("enterprise:infobase_add"))
                self.assertContains(add_response, 'value="base_2026"')
