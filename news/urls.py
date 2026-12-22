from django.urls import path

from news import views
from news import telegram_views


app_name = "news"

urlpatterns = [
    path("telegram/", telegram_views.telegram_journal, name="telegram_journal"),
    path("telegram/channels/", telegram_views.telegram_channel_save, name="telegram_channel_create"),
    path("telegram/channels/<int:pk>/", telegram_views.telegram_channel_save, name="telegram_channel_update"),
    path("telegram/channels/<int:pk>/toggle/", telegram_views.telegram_channel_toggle, name="telegram_channel_toggle"),
    path("telegram/channels/<int:pk>/delete/", telegram_views.telegram_channel_delete, name="telegram_channel_delete"),
    path("telegram/refresh/start/", telegram_views.telegram_refresh_start, name="telegram_refresh_start"),
    path("telegram/refresh/status/", telegram_views.telegram_refresh_status, name="telegram_refresh_status"),
    path("telegram/items/<int:pk>/select/", telegram_views.telegram_item_select, name="telegram_item_select"),
    path("telegram/transfer-selected/", telegram_views.telegram_transfer_selected, name="telegram_transfer_selected"),
    path("", views.journal, name="journal"),
    path("rss/", views.rss_journal, name="rss_journal"),
    path("rss/sources/", views.rss_source_create, name="rss_source_create"),
    path("rss/sources/<int:pk>/", views.rss_source_update, name="rss_source_update"),
    path("rss/sources/<int:pk>/toggle/", views.rss_source_toggle, name="rss_source_toggle"),
    path("rss/sources/<int:pk>/delete/", views.rss_source_delete, name="rss_source_delete"),
    path("rss/refresh/start/", views.rss_refresh_start, name="rss_refresh_start"),
    path("rss/refresh/status/", views.rss_refresh_status, name="rss_refresh_status"),
    path("rss/delete-duplicates/", views.rss_delete_duplicate_items, name="rss_delete_duplicate_items"),
    path("rss/keyword-sets/", views.rss_keyword_set_create, name="rss_keyword_set_create"),
    path("rss/keyword-sets/<int:pk>/", views.rss_keyword_set_update, name="rss_keyword_set_update"),
    path("rss/keyword-sets/<int:pk>/delete/", views.rss_keyword_set_delete, name="rss_keyword_set_delete"),
    path("rss/items/<int:pk>/select/", views.rss_item_select, name="rss_item_select"),
    path("rss/ai-select/", views.rss_ai_select, name="rss_ai_select"),
    path("rss/transfer-selected/", views.rss_transfer_selected, name="rss_transfer_selected"),
    path("rss/clear-items/", views.rss_clear_items, name="rss_clear_items"),
    path("rss/items/<int:pk>/translate-title/", views.rss_item_translate_title, name="rss_item_translate_title"),
    path("rss/translate-titles/", views.rss_translate_titles, name="rss_translate_titles"),
    path("rss/translate-titles/status/", views.rss_translate_status, name="rss_translate_status"),
    path("rss/undo/", views.rss_undo, name="rss_undo"),
    path("rss/clear-selection/", views.rss_clear_selection, name="rss_clear_selection"),
    path("rss/import-opml/", views.rss_opml_import, name="rss_opml_import"),
    path("rss/export-opml/", views.rss_opml_export, name="rss_opml_export"),
    path("journal-word/", views.journal_export_word, name="journal_export_word"),
    path("journal-pdf/", views.journal_export_pdf, name="journal_export_pdf"),
    path("selected-txt/", views.selected_articles_txt, name="selected_articles_txt"),
    path("compare-visible/", views.compare_visible_news, name="compare_visible_news"),
    path(
        "selected-short-word/",
        views.selected_short_descriptions_word,
        name="selected_short_descriptions_word",
    ),
    path(
        "selected-short-presentation/",
        views.selected_short_descriptions_presentation,
        name="selected_short_descriptions_presentation",
    ),
    path("syntax-control/", views.syntax_control, name="syntax_control"),
    path("field-text-action/", views.field_text_action, name="field_text_action"),
    path("final-news-variant/", views.final_news_variant, name="final_news_variant"),
    path("process-source/", views.process_source, name="process_source"),
    path("source-image/", views.source_image, name="source_image"),
    path("export-word/", views.export_word, name="export_word"),
    path("bulk-action/", views.bulk_action, name="bulk_action"),
    path("new/", views.article_create, name="article_create"),
    path("<int:pk>/short-output/", views.update_short_output, name="update_short_output"),
    path("<int:pk>/wide-output/", views.update_wide_output, name="update_wide_output"),
    path("<int:pk>/rate/", views.rate_article, name="rate_article"),
    path("<int:pk>/delete/", views.delete_article, name="delete_article"),
    path("<int:pk>/move/", views.move_article, name="move_article"),
    path("<int:pk>/notes/new/", views.note_create, name="note_create"),
    path("<int:pk>/edit/", views.article_edit, name="article_edit"),
    path("<int:pk>/edit-lease/", views.article_edit_lease, name="article_edit_lease"),
]


# Reuse the same views with an explicit, non-user-controlled journal scope.
from news.journals import scoped
from news.models import UserNews

presentation_routes = [
    ("", views.journal, "journal"),
    ("new/", views.article_create, "article_create"),
    ("bulk-action/", views.bulk_action, "bulk_action"),
    ("compare-visible/", views.compare_visible_news, "compare_visible_news"),
    ("syntax-control/", views.syntax_control, "syntax_control"),
    ("field-text-action/", views.field_text_action, "field_text_action"),
    ("final-news-variant/", views.final_news_variant, "final_news_variant"),
    ("process-source/", views.process_source, "process_source"),
    ("source-image/", views.source_image, "source_image"),
    ("export/", views.presentation_export, "export"),
    ("<int:pk>/edit/", views.article_edit, "article_edit"),
    ("<int:pk>/edit-lease/", views.article_edit_lease, "article_edit_lease"),
    ("<int:pk>/notes/new/", views.note_create, "note_create"),
    ("<int:pk>/rate/", views.rate_article, "rate_article"),
    ("<int:pk>/delete/", views.delete_article, "delete_article"),
    ("<int:pk>/move/", views.move_article, "move_article"),
]
urlpatterns += [path("presentations/" + suffix, scoped(view, UserNews.PRESENTATIONS),
                     name="presentation_" + name) for suffix, view, name in presentation_routes]
urlpatterns += [
    path("rss/transfer-to-presentations/", views.rss_transfer_to_presentations, name="rss_transfer_to_presentations"),
    path("telegram/transfer-to-presentations/", telegram_views.telegram_transfer_to_presentations, name="telegram_transfer_to_presentations"),
]
