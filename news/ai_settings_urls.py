from django.urls import path
from news import ai_settings_views as views

app_name = "ai_settings"
urlpatterns = [
    path("", views.settings_page, name="index"),
    path("<slug:key>/save/", views.save_prompt, name="save"),
    path("<slug:key>/reset/", views.reset_prompt, name="reset"),
    path("<slug:key>/history/", views.prompt_history, name="history"),
]
