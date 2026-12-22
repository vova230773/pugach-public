import time

from django.conf import settings
from django.contrib import auth
from django.utils.deprecation import MiddlewareMixin


class SuperuserIdleTimeoutMiddleware(MiddlewareMixin):
    session_key = "superuser_last_activity_at"

    def process_request(self, request):
        user = getattr(request, "user", None)
        if not getattr(user, "is_authenticated", False):
            return
        if not user.is_superuser:
            request.session.pop(self.session_key, None)
            return
        now = time.time()
        last_activity = request.session.get(self.session_key)
        if last_activity is not None and now - float(last_activity) > settings.SUPERUSER_IDLE_TIMEOUT_SECONDS:
            auth.logout(request)
            return
        request.session[self.session_key] = now
