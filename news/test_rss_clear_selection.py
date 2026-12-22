import json
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.middleware.csrf import CsrfViewMiddleware
from django.test import RequestFactory, TestCase

from news.models import RSSNewsItem, RSSSource
from news.views import RSS_UNDO_SESSION_KEY, rss_clear_selection


class RSSClearSelectionTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = get_user_model().objects.filter(is_superuser=True, is_active=True).first()
        if self.user is None:
            self.user = get_user_model().objects.create(
                username="rss-test-" + uuid.uuid4().hex, is_superuser=True, is_active=True,
            )

    def request(self, method="post", user=None):
        request = getattr(self.factory, method)("/news-journal/rss/clear-selection/")
        request.user = self.user if user is None else user
        request.session = {}
        return request

    def test_clears_every_source_and_preserves_news(self):
        original_selected = RSSNewsItem.objects.filter(is_selected=True).count()
        items = []
        for active in (True, False):
            source = RSSSource.objects.create(
                name="RSS reset fixture", feed_url="https://example.invalid/" + uuid.uuid4().hex,
                is_active=active,
            )
            items.append(RSSNewsItem.objects.create(
                source=source, item_uid=uuid.uuid4().hex, title="RSS reset fixture", is_selected=True,
            ))
        untouched = RSSNewsItem.objects.create(
            source=source, item_uid=uuid.uuid4().hex, title="Unselected fixture", is_selected=False,
        )
        item_count = RSSNewsItem.objects.count()
        source_count = RSSSource.objects.count()
        request = self.request()
        request.session[RSS_UNDO_SESSION_KEY] = {"type": "ai_selection"}
        response = rss_clear_selection(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["cleared"], original_selected + 2)
        self.assertFalse(RSSNewsItem.objects.filter(is_selected=True).exists())
        self.assertEqual(RSSNewsItem.objects.count(), item_count)
        self.assertEqual(RSSSource.objects.count(), source_count)
        untouched.refresh_from_db()
        self.assertFalse(untouched.is_selected)
        self.assertNotIn(RSS_UNDO_SESSION_KEY, request.session)
        self.assertEqual(json.loads(rss_clear_selection(self.request()).content)["cleared"], 0)

    def test_unrelated_undo_is_preserved(self):
        request = self.request()
        request.session[RSS_UNDO_SESSION_KEY] = {"type": "clear", "items": []}
        rss_clear_selection(request)
        self.assertEqual(request.session[RSS_UNDO_SESSION_KEY]["type"], "clear")

    def test_get_is_rejected(self):
        self.assertEqual(rss_clear_selection(self.request("get")).status_code, 405)

    def test_anonymous_is_redirected_and_unprivileged_is_rejected(self):
        self.assertEqual(rss_clear_selection(self.request(user=AnonymousUser())).status_code, 302)
        permissions = Mock()
        permissions.filter.return_value.exists.return_value = False
        user = SimpleNamespace(is_authenticated=True, has_perm=lambda name: False, user_permissions=permissions)
        with self.assertRaises(PermissionDenied):
            rss_clear_selection(self.request(user=user))

    def test_csrf_is_required(self):
        response = CsrfViewMiddleware(lambda request: None).process_view(
            self.request(), rss_clear_selection, (), {},
        )
        self.assertEqual(response.status_code, 403)
