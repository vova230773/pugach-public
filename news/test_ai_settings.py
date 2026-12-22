import json
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import OperationalError
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.template.loader import render_to_string
from django.utils.dateparse import parse_datetime

from news import ai
from news.ai_prompt_catalog import DEFAULTS
from news.metadata.ai_prompt import AIPromptModule, PromptConflict
from news.models import AIPrompt, AIPromptRevision
from news.services.ai_prompts import apply_prompt, initialize_prompts, validate_prompt


class CapturedRequest(RuntimeError):
    pass


@override_settings(OPENAI_API_KEY="test-key")
class AIPromptSettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U = get_user_model()
        cls.admin = U.objects.create_superuser(username="prompt-admin", email="admin@example.org", password="test-password")
        cls.staff = U.objects.create_user(username="prompt-staff", is_staff=True)
        cls.regular = U.objects.create_user(username="prompt-regular")
        cls.baseline = json.loads(Path(__file__).with_name("prompt_baseline.json").read_text(encoding="utf-8"))

    def capture(self, case, args=None):
        payloads = []
        def post(*a, **kwargs):
            payloads.append(kwargs["json"])
            raise CapturedRequest
        clock = json.loads(next(c for c in self.baseline if c["key"] == "event_time")["payload"]["input"])["current_time"]
        with patch("news.ai.requests.post", side_effect=post), patch("news.ai.timezone.now", return_value=parse_datetime(clock)):
            with self.assertRaises(CapturedRequest):
                getattr(ai, case["function"])(*(args if args is not None else case["args"]), **case["kwargs"])
        self.assertEqual(len(payloads), 1)
        return payloads[0]

    def values(self, prompt):
        return {name: getattr(prompt, name) for name in ("system_prompt", "user_template", "model_name")}

    def test_every_original_request_is_preserved(self):
        self.assertEqual(AIPrompt.objects.count(), 14)
        for case in self.baseline:
            with self.subTest(operation=case["key"]):
                self.assertEqual(self.capture(case), case["payload"])

    def test_every_operation_applies_edited_prompt_and_model_on_next_call(self):
        for case in self.baseline:
            with self.subTest(operation=case["key"]):
                prompt = AIPrompt.objects.get(operation_key=case["key"])
                values = self.values(prompt)
                values["system_prompt"] += "\nТестова редакція."
                values["model_name"] = "gpt-5.4-mini" if prompt.model_name == "gpt-5.4-nano" else "gpt-5.4-nano"
                AIPromptModule(prompt, self.admin).save(prompt.version, values)
                result = self.capture(case)
                expected = dict(case["payload"])
                expected["instructions"] += "\nТестова редакція."
                expected["model"] = values["model_name"]
                self.assertEqual(result, expected)

    def test_user_template_and_special_characters(self):
        prompt = AIPrompt.objects.get(operation_key="rss_title")
        values = self.values(prompt)
        values["user_template"] = "Переклади: ${title}"
        AIPromptModule(prompt, self.admin).save(prompt.version, values)
        case = next(c for c in self.baseline if c["key"] == "rss_title")
        self.assertEqual(self.capture(case)["input"], "Переклади: Sample title")
        case = next(c for c in self.baseline if c["key"] == "generate")
        dangerous = 'Текст із "лапками", {JSON}, ${unknown} і\nновим рядком'
        result = self.capture(case, ["https://example.org/news", dangerous])
        self.assertEqual(json.loads(result["input"])["article_text"], dangerous)

    def test_reset_history_and_concurrent_edit(self):
        prompt = AIPrompt.objects.get(operation_key="rss_title")
        values = self.values(prompt)
        values["system_prompt"] += "\nЗміна."
        saved = AIPromptModule(prompt, self.admin).save(1, values)
        self.assertEqual(saved.version, 2)
        with self.assertRaises(PromptConflict):
            AIPromptModule(prompt, self.admin).save(1, values)
        restored = AIPromptModule(saved, self.admin).save(2, reset=True)
        self.assertEqual(restored.system_prompt, prompt.original_system_prompt)
        self.assertEqual(restored.user_template, prompt.original_user_template)
        self.assertEqual(list(restored.revisions.values_list("action", flat=True)), ["reset", "save", "seed"])
        self.assertEqual(restored.updated_by, self.admin)

    def test_reinitialization_preserves_edits(self):
        prompt = AIPrompt.objects.get(operation_key="rss_title")
        values = self.values(prompt); values["system_prompt"] += "\nРедакція."
        AIPromptModule(prompt, self.admin).save(1, values)
        self.assertEqual(initialize_prompts(), 0)
        prompt.refresh_from_db()
        self.assertEqual(prompt.system_prompt, values["system_prompt"])
        self.assertEqual(prompt.version, 2)

    def test_missing_record_and_unavailable_storage_use_originals(self):
        case = next(c for c in self.baseline if c["key"] == "rss_title")
        AIPrompt.objects.filter(operation_key="rss_title").delete()
        with self.assertLogs("news.services.ai_prompts", level="WARNING"):
            self.assertEqual(self.capture(case), case["payload"])
        with patch("news.models.AIPrompt.objects.filter", side_effect=OperationalError("test")):
            with self.assertLogs("news.services.ai_prompts", level="WARNING"):
                self.assertEqual(apply_prompt("rss_title", case["payload"]), case["payload"])

    def test_validation_and_json_examples(self):
        definition = DEFAULTS["rss_title"]
        for user in ("", "${unknown}", "${title", "без змінної"):
            with self.subTest(template=user), self.assertRaises(ValidationError):
                validate_prompt(definition, "Редактор", user, "gpt-5.4-mini")
        validate_prompt(definition, 'Приклад JSON: {"result":{"text":"текст"}}', "${title}", "gpt-5.4-mini")
        with self.assertRaises(ValidationError):
            validate_prompt(definition, "Редактор", "${title}", "unavailable-model")
        bad = self.values(AIPrompt.objects.get(operation_key="generate"))
        bad["user_template"] = '{"url":"${source_url}","text":"${article_text}"}'
        with self.assertRaises(ValidationError):
            validate_prompt(DEFAULTS["generate"], **bad)

    def test_permissions_for_get_post_and_history(self):
        for user in (self.staff, self.regular):
            self.client.force_login(user)
            for path in ("/ai-settings/", "/ai-settings/rss_title/history/"):
                self.assertEqual(self.client.get(path).status_code, 403)
            for action in ("save", "reset"):
                self.assertEqual(self.client.post("/ai-settings/rss_title/" + action + "/", HTTP_X_REQUESTED_WITH="XMLHttpRequest").status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get("/ai-settings/").status_code, 302)
        self.client.force_login(self.admin)
        response = self.client.get("/ai-settings/")
        self.assertEqual(response.status_code, 200)

        self.assertContains(response, 'data-operation=', count=14)
        self.assertNotContains(response, "test-key")
        self.assertEqual(self.client.get("/ai-settings/rss_title/history/").status_code, 200)

    def test_menu_is_superuser_only(self):
        for user in (self.admin, self.staff, self.regular):
            request = RequestFactory().get("/core/"); request.user = user
            html = render_to_string("base2.html", {"user": user}, request=request)
            self.assertEqual('href="/ai-settings/"' in html, user.is_superuser)

    def test_ajax_save_is_independent_and_csrf_protected(self):
        client = Client(enforce_csrf_checks=True); client.force_login(self.admin)
        client.get("/ai-settings/")
        prompt = AIPrompt.objects.get(operation_key="rss_title")
        other = AIPrompt.objects.get(operation_key="importance")
        data = {**self.values(prompt), "version": prompt.version}
        data["system_prompt"] += "\nЗбереження через форму."
        url = "/ai-settings/rss_title/save/"
        self.assertEqual(client.post(url, data).status_code, 403)
        token = client.cookies["csrftoken"].value
        response = client.post(url, data, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["prompt"]["version"], 2)
        other.refresh_from_db(); self.assertEqual(other.version, 1)
        self.assertEqual(client.post(url, data, HTTP_X_CSRFTOKEN=token).status_code, 409)
        data["version"] = 2; data["user_template"] = "${unknown}"
        self.assertEqual(client.post(url, data, HTTP_X_CSRFTOKEN=token).status_code, 400)
        response = client.post("/ai-settings/rss_title/reset/", {"version": 2}, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)


class BackgroundPromptTests(TransactionTestCase):
    def test_existing_worker_sees_newly_committed_prompt(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import close_old_connections
        initialize_prompts()
        user = get_user_model().objects.create_superuser(username="worker-admin", password="test-password")
        prompt = AIPrompt.objects.get(operation_key="rss_title")
        def read_in_worker():
            close_old_connections()
            try:
                return apply_prompt("rss_title", {"input": "Текст", "instructions": "", "model": "unused"})
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(read_in_worker).result()
            AIPromptModule(prompt, user).save(prompt.version, {
                "system_prompt": prompt.system_prompt + "\nРедакція для фонового обробника.",
                "user_template": prompt.user_template, "model_name": "gpt-5.4-nano",
            })
            second = executor.submit(read_in_worker).result()
        self.assertNotEqual(first["instructions"], second["instructions"])
        self.assertIn("Редакція для фонового обробника.", second["instructions"])
        self.assertEqual(second["model"], "gpt-5.4-nano")
