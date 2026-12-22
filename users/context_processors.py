from django.conf import settings


def google_oauth(request):
    return {
        "google_oauth_configured": bool(
            settings.SOCIAL_AUTH_GOOGLE_OAUTH2_KEY
            and settings.SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET
        )
    }
