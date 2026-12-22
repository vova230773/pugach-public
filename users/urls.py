from django.urls import include, path, re_path

from core.views import Main
from users import views
from users.password_change import ProfilePasswordConfirmView
from django.contrib.auth import views as auth_views
from django.contrib.auth import logout


app_name = 'users'

urlpatterns = [
    path("", views.login, name="login"),
    path("registration/", views.registration, name="registration"),
    path("registration/pending/", views.registration_pending, name="registration_pending"),
    path("registration/activate/<int:uid>/<str:token>/", views.activate_registration, name="activate"),
    path("google/link/", views.link_google, name="google_link"),
    path("profile/", views.profile, name="profile"),
    path("profile/password/", views.profile_password_request, name="profile_password_request"),
    path("profile/password/confirm/<uidb64>/<token>/", ProfilePasswordConfirmView.as_view(), name="profile_password_confirm"),
    path("profile/password/done/", auth_views.PasswordResetCompleteView.as_view(template_name="password_reset_done.html"), name="profile_password_done"),
    path("main/", Main.as_view(), name="main"),
    path("core/", include("core.urls", namespace="core")),
    path("login/", views.login, name="login"),
    path("logout/", views.logout, name="logout"),
]
