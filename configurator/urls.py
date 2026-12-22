from django.urls import path

from configurator import views


app_name = "configurator"

urlpatterns = [
    path("", views.index, name="index"),
    path("constants/save/", views.save_constant, name="constant_save"),
    path("constants/delete/", views.delete_constant, name="constant_delete"),
    path("enumerations/save/", views.save_enumeration, name="enumeration_save"),
    path("enumerations/delete/", views.delete_enumeration, name="enumeration_delete"),
    path("enumerations/values/save/", views.save_enumeration_value, name="enumeration_value_save"),
    path("enumerations/values/delete/", views.delete_enumeration_value, name="enumeration_value_delete"),
    path("enumerations/values/move/", views.move_enumeration_value, name="enumeration_value_move"),
    path("enumerations/values/sort/", views.sort_enumeration_values, name="enumeration_values_sort"),
    path("directories/save/", views.save_directory, name="directory_save"),
    path("directories/list-form/save/", views.save_directory_list_form, name="directory_list_form_save"),
    path("directories/delete/", views.delete_directory, name="directory_delete"),
    path("directories/attributes/save/", views.save_directory_attribute, name="directory_attribute_save"),
    path("directories/attributes/delete/", views.delete_directory_attribute, name="directory_attribute_delete"),
    path("directories/attributes/move/", views.move_directory_attribute, name="directory_attribute_move"),
    path("directories/element-form/open/", views.open_directory_element_form, name="directory_element_form_open"),
    path("directories/element-form/save/", views.save_directory_element_form, name="directory_element_form_save"),
    path("directories/element-form/items/save/", views.save_directory_element_form_item, name="directory_element_form_item_save"),
    path("directories/element-form/items/delete/", views.delete_directory_element_form_item, name="directory_element_form_item_delete"),
    path("directories/element-form/items/move/", views.move_directory_element_form_item, name="directory_element_form_item_move"),
    path("documents/save/", views.save_document, name="document_save"),
    path("documents/copy/", views.copy_document, name="document_copy"),
    path("documents/delete/", views.delete_document, name="document_delete"),
    path("documents/fields/save/", views.save_document_field, name="document_field_save"),
    path("documents/fields/delete/", views.delete_document_field, name="document_field_delete"),
    path("documents/fields/move/", views.move_document_field, name="document_field_move"),
    path("documents/form/open/", views.open_document_form, name="document_form_open"),
    path("documents/form/save/", views.save_document_form, name="document_form_save"),
    path("documents/form/items/save/", views.save_document_form_item, name="document_form_item_save"),
    path("documents/form/items/delete/", views.delete_document_form_item, name="document_form_item_delete"),
    path("documents/form/items/move/", views.move_document_form_item, name="document_form_item_move"),
    path("journals/save/", views.save_journal, name="journal_save"),
    path("journals/copy/", views.copy_journal, name="journal_copy"),
    path("journals/delete/", views.delete_journal, name="journal_delete"),
    path("journals/documents/add/", views.add_journal_document, name="journal_document_add"),
    path("journals/documents/remove/", views.remove_journal_document, name="journal_document_remove"),
    path("journals/documents/move/", views.move_journal_document, name="journal_document_move"),
    path("journals/columns/save/", views.save_journal_column, name="journal_column_save"),
    path("journals/columns/delete/", views.delete_journal_column, name="journal_column_delete"),
    path("journals/columns/move/", views.move_journal_column, name="journal_column_move"),
]
