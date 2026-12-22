from django.urls import path

from enterprise import views


app_name = "enterprise"

urlpatterns = [
    path("", views.infobase_select, name="index"),
    path("infobases/", views.infobase_select, name="infobase_select"),
    path("databases/create/", views.database_create, name="database_create"),
    path("infobases/add/", views.infobase_add, name="infobase_add"),
    path("infobases/<int:pk>/edit/", views.infobase_edit, name="infobase_edit"),
    path("accounting/", views.accounting_entry, name="accounting_entry"),
    path("accounting/workspace/", views.accounting_workspace, name="accounting_workspace"),
    path("journals/", views.journals_index, name="journals_index"),
    path("journals/<str:journal_identifier>/", views.journal_runtime, name="journal_runtime"),
    path("documents/<str:metadata_identifier>/new/", views.document_instance_create, name="document_instance_create"),
    path("documents/<str:metadata_identifier>/<int:pk>/", views.document_instance_detail, name="document_instance_detail"),
]
