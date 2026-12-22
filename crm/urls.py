
from django.contrib import admin
from django.urls import path, include
from django.contrib.auth import views as auth_views
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path('ai-settings/', include(('news.ai_settings_urls', 'ai_settings'), namespace='ai_settings')),
    path('admin/', admin.site.urls),
    
    path('core/', include('core.urls',namespace='core')),
    path('enterprise/', include(('enterprise.urls', 'enterprise'), namespace='enterprise')),
    path('accounting/', include(('enterprise.urls', 'enterprise'), namespace='accounting_gateway')),
    path('configurator/', include(('configurator.urls', 'configurator'), namespace='configurator')),
    path('reset_password/', auth_views.PasswordResetView.as_view(
        template_name="reset_password.html",
        email_template_name="password_reset_email.txt",
        subject_template_name="password_reset_subject.txt",
    ), name='reset_password'),
    path('reset_password_sent/', auth_views.PasswordResetDoneView.as_view(template_name = "password_reset_sent.html"), name ='password_reset_done'),
    path('reset/<uidb64>/<token>', auth_views.PasswordResetConfirmView.as_view(template_name = "password_reset_form.html"), name ='password_reset_confirm'),
    path('reset_password_complete/', auth_views.PasswordResetCompleteView.as_view(template_name = "password_reset_done.html"), name ='password_reset_complete'),
    path('', include('social_django.urls', namespace='social')),
    path('', include('users.urls',namespace='user')),
    path('news-journal/', include(('news.urls', 'news'), namespace='news')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

SOCIAL_AUTH_URL_NAMESPACE = 'social'
LOGIN_URL = '/auth/login/google-oauth2/'

LOGIN_REDIRECT_URL = '/core/'
LOGOUT_REDIRECT_URL = '/login/'



