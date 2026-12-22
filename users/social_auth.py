"""Show safe, actionable OAuth errors without exposing provider responses."""
import logging
from social_django.middleware import SocialAuthExceptionMiddleware

logger = logging.getLogger(__name__)


class GoogleAuthExceptionMiddleware(SocialAuthExceptionMiddleware):
    def get_message(self, request, exception):
        request.session.pop("google_link_proof", None)
        logger.warning("Google authentication failed: %s", type(exception).__name__)
        return ("Не вдалося увійти через Google. Спробуйте ще раз. "
                "Якщо ви вже маєте акаунт з цією поштою, увійдіть паролем "
                "і скористайтеся посиланням «Прив’язати Google».")
