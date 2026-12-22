from datetime import timezone as datetime_timezone
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from configurator.models import (
    Constant,
    Directory,
    DirectoryAttribute,
    DirectoryElementFormItem,
    DirectoryElementFormMetadata,
    DocumentFieldMetadata,
    DocumentFormItem,
    DocumentFormMetadata,
    DocumentInstance,
    DocumentMetadata,
    MetadataEnumeration,
    MetadataEnumerationValue,
    MetadataJournal,
    MetadataJournalColumn,
    MetadataJournalDocument,
)
from enterprise.services.document_registry import document_registry
from enterprise.services.journal_runtime import JournalRuntimeService
from configurator.services.enumerations import enumeration_service
from configurator.views import _build_configuration_tree
from enterprise.models import InformationBase
from enterprise.views import SESSION_INFOBASE_ID


class ConfiguratorAccessTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="configurator-user",
            password="pass12345",
        )
        self.infobase = InformationBase.objects.create(
            display_name="Основна база",
            database_alias="default",
        )

    def test_permission_required(self):
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_INFOBASE_ID] = self.infobase.pk
        session.save()

        response = self.client.get(reverse("configurator:index"))

        self.assertEqual(response.status_code, 403)

    def test_configurator_page_with_permission(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_INFOBASE_ID] = self.infobase.pk
        session.save()

        response = self.client.get(reverse("configurator:index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Конфігуратор - configurator-user - Основна база")
        self.assertContains(response, "Довідники")
        self.assertContains(response, "Документи")
        self.assertContains(response, "Користувачі")
        self.assertContains(response, "Права")
        self.assertContains(response, "configurator-details-data")
        self.assertContains(response, "Поле</th><th>Системне ім’я</th><th>Тип</th><th>Обов’язкове</th><th>Зв’язок")
        self.assertNotContains(response, "Підсистема Django")
        self.assertNotContains(response, "Django app")

        tree, _details, _active_node_id = _build_configuration_tree()
        node_kinds = {node["kind"] for branch in tree for node in branch["children"]}
        self.assertNotIn("app", node_kinds)
        self.assertNotIn("model", node_kinds)

    def test_object_forms_use_shared_draft_state(self):
        template_path = Path(settings.BASE_DIR) / "configurator" / "templates" / "configurator" / "index.html"
        source = template_path.read_text(encoding="utf-8")

        self.assertIn("function objectFormItem(formId, source, defaults)", source)
        self.assertIn("return applyStoredDraftsToPayload(payload);", source)
        for form_id in (
            "constant-form",
            "directory-form",
            "document-form",
            "journal-form",
            "enumeration-form",
        ):
            self.assertIn(f'const item = objectFormItem("{form_id}"', source)
        self.assertIn("data-open-document-form", source)
        self.assertIn("function renderDocumentFormBuilder(document, selectedItemId)", source)
        self.assertIn("data-add-document-form-field", source)
        self.assertIn("saveDocumentFormUrl", source)
        self.assertNotIn("Не вдалося автоматично зберегти зміни", source)

    def test_constant_create_edit_delete(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_INFOBASE_ID] = self.infobase.pk
        session.save()

        create_response = self.client.post(
            reverse("configurator:constant_save"),
            {
                "identifier": "ОсновнаОрганізація",
                "synonym": "Основна організація",
                "comment": "Головна організація обліку",
                "value_type": "string",
                "length": "80",
                "precision": "0",
            },
        )

        self.assertEqual(create_response.status_code, 200)
        constant = Constant.objects.get(identifier="ОсновнаОрганізація")
        self.assertEqual(constant.synonym, "Основна організація")
        self.assertEqual(Constant.objects.count(), 1)

        duplicate_response = self.client.post(
            reverse("configurator:constant_save"),
            {
                "identifier": "ОсновнаОрганізація",
                "synonym": "Дублікат",
                "value_type": "string",
                "length": "10",
                "precision": "0",
            },
        )

        self.assertEqual(duplicate_response.status_code, 400)
        self.assertEqual(Constant.objects.count(), 1)

        edit_response = self.client.post(
            reverse("configurator:constant_save"),
            {
                "id": constant.pk,
                "identifier": "ВалютаОбліку",
                "synonym": "Валюта обліку",
                "comment": "",
                "value_type": "number",
                "length": "12",
                "precision": "2",
            },
        )

        self.assertEqual(edit_response.status_code, 200)
        constant.refresh_from_db()
        self.assertEqual(constant.identifier, "ВалютаОбліку")
        self.assertEqual(constant.value_type, Constant.VALUE_TYPE_NUMBER)
        self.assertFalse(constant.unlimited)

        page_response = self.client.get(reverse("configurator:index"))
        self.assertContains(page_response, "Валюта обліку")

        delete_response = self.client.post(
            reverse("configurator:constant_delete"),
            {"id": constant.pk},
        )

        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(Constant.objects.exists())

    def test_constant_identifier_validation(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("configurator:constant_save"),
            {
                "identifier": "Невірна Константа",
                "value_type": "string",
                "length": "10",
                "precision": "0",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Constant.objects.exists())

    def test_directory_create_edit_delete(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_INFOBASE_ID] = self.infobase.pk
        session.save()

        create_response = self.client.post(
            reverse("configurator:directory_save"),
            {
                "identifier": "Номенклатура",
                "synonym": "Номенклатура",
                "comment": "Товари та послуги",
                "levels": "3",
                "code_length": "8",
                "name_length": "80",
                "code_series": "global",
                "code_type": "number",
                "main_presentation": "name",
                "auto_numbering": "1",
                "unique_control": "1",
            },
        )

        self.assertEqual(create_response.status_code, 200)
        directory = Directory.objects.get(identifier="Номенклатура")
        self.assertEqual(directory.synonym, "Номенклатура")
        self.assertEqual(directory.attributes, [])
        self.assertIn("item_form", directory.forms_metadata)

        duplicate_response = self.client.post(
            reverse("configurator:directory_save"),
            {
                "identifier": "Номенклатура",
                "levels": "1",
                "code_length": "5",
                "name_length": "25",
                "code_series": "global",
                "code_type": "number",
                "main_presentation": "name",
            },
        )

        self.assertEqual(duplicate_response.status_code, 400)
        self.assertEqual(Directory.objects.count(), 1)

        edit_response = self.client.post(
            reverse("configurator:directory_save"),
            {
                "id": directory.pk,
                "identifier": "Контрагенти",
                "synonym": "Контрагенти",
                "levels": "2",
                "code_length": "10",
                "name_length": "120",
                "code_series": "by_parent",
                "code_type": "text",
                "main_presentation": "code",
                "groups_on_top": "1",
                "shared_item_group_form": "1",
            },
        )

        self.assertEqual(edit_response.status_code, 200)
        directory.refresh_from_db()
        self.assertEqual(directory.identifier, "Контрагенти")
        self.assertEqual(directory.code_series, Directory.CODE_SERIES_BY_PARENT)
        self.assertEqual(directory.code_type, Directory.CODE_TYPE_TEXT)
        self.assertEqual(directory.main_presentation, Directory.PRESENTATION_CODE)
        self.assertTrue(directory.groups_on_top)
        self.assertFalse(directory.auto_numbering)
        self.assertFalse(directory.unique_control)

        page_response = self.client.get(reverse("configurator:index"))
        self.assertContains(page_response, "Контрагенти")
        self.assertContains(page_response, "Новий довідник")

        delete_response = self.client.post(
            reverse("configurator:directory_delete"),
            {"id": directory.pk},
        )

        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(Directory.objects.exists())

    def test_directory_validation_and_delete_dependencies(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)

        invalid_response = self.client.post(
            reverse("configurator:directory_save"),
            {
                "identifier": "Поганий Довідник",
                "levels": "0",
                "code_length": "0",
                "name_length": "0",
                "code_series": "global",
                "code_type": "number",
                "main_presentation": "name",
            },
        )

        self.assertEqual(invalid_response.status_code, 400)
        self.assertFalse(Directory.objects.exists())

        parent = Directory.objects.create(identifier="Власники")
        Directory.objects.create(identifier="Підлеглі", parent=parent)

        delete_response = self.client.post(
            reverse("configurator:directory_delete"),
            {"id": parent.pk},
        )

        self.assertEqual(delete_response.status_code, 400)
        self.assertTrue(Directory.objects.filter(pk=parent.pk).exists())

    def test_directory_attribute_create_edit_delete_and_move(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        directory = Directory.objects.create(identifier="Номенклатура")
        related = Directory.objects.create(identifier="ВидиНоменклатури")

        create_response = self.client.post(
            reverse("configurator:directory_attribute_save"),
            {
                "directory": directory.pk,
                "identifier": "Артикул",
                "synonym": "Артикул",
                "comment": "Код постачальника",
                "value_type": "string",
                "length": "30",
                "precision": "0",
            },
        )

        self.assertEqual(create_response.status_code, 200)
        self.assertEqual(create_response.json()["directory"]["attributes"][0]["identifier"], "Артикул")
        attribute = DirectoryAttribute.objects.get(directory=directory, identifier="Артикул")
        self.assertEqual(attribute.position, 1)

        duplicate_response = self.client.post(
            reverse("configurator:directory_attribute_save"),
            {
                "directory": directory.pk,
                "identifier": "Артикул",
                "value_type": "string",
                "length": "10",
                "precision": "0",
            },
        )

        self.assertEqual(duplicate_response.status_code, 400)

        edit_response = self.client.post(
            reverse("configurator:directory_attribute_save"),
            {
                "directory": directory.pk,
                "id": attribute.pk,
                "identifier": "Вид",
                "synonym": "Вид",
                "value_type": "directory",
                "related_directory": related.pk,
                "length": "10",
                "precision": "0",
            },
        )

        self.assertEqual(edit_response.status_code, 200)
        attribute.refresh_from_db()
        self.assertEqual(attribute.identifier, "Вид")
        self.assertEqual(attribute.value_type, Constant.VALUE_TYPE_DIRECTORY)
        self.assertEqual(attribute.related_directory, related)
        self.assertEqual(attribute.length, 0)

        second = DirectoryAttribute.objects.create(
            directory=directory,
            identifier="Ціна",
            value_type=Constant.VALUE_TYPE_NUMBER,
            length=10,
            precision=2,
            position=2,
        )
        move_response = self.client.post(
            reverse("configurator:directory_attribute_move"),
            {"directory": directory.pk, "id": second.pk, "direction": "up"},
        )

        self.assertEqual(move_response.status_code, 200)
        self.assertEqual(list(directory.requisites.order_by("position").values_list("identifier", flat=True)), ["Ціна", "Вид"])

        delete_response = self.client.post(
            reverse("configurator:directory_attribute_delete"),
            {"directory": directory.pk, "id": attribute.pk},
        )

        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(DirectoryAttribute.objects.filter(pk=attribute.pk).exists())

    def test_directory_attribute_validation_and_delete_dependencies(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        directory = Directory.objects.create(identifier="Контрагенти")

        invalid_response = self.client.post(
            reverse("configurator:directory_attribute_save"),
            {
                "directory": directory.pk,
                "identifier": "Сума",
                "value_type": "number",
                "length": "5",
                "precision": "6",
            },
        )

        self.assertEqual(invalid_response.status_code, 400)
        self.assertFalse(DirectoryAttribute.objects.exists())

        attribute = DirectoryAttribute.objects.create(
            directory=directory,
            identifier="КодЕДРПОУ",
            value_type=Constant.VALUE_TYPE_STRING,
            length=10,
            position=1,
        )
        directory.forms_metadata = {"list_forms": [{"attribute_identifier": "КодЕДРПОУ"}]}
        directory.save(update_fields=["forms_metadata"])

        delete_response = self.client.post(
            reverse("configurator:directory_attribute_delete"),
            {"directory": directory.pk, "id": attribute.pk},
        )

        self.assertEqual(delete_response.status_code, 400)
        self.assertTrue(DirectoryAttribute.objects.filter(pk=attribute.pk).exists())

    def test_directory_element_form_builder_crud_and_move(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        directory = Directory.objects.create(identifier="Номенклатура", synonym="Номенклатура")
        related_directory = Directory.objects.create(identifier="Виробники", synonym="Виробники")
        attribute = DirectoryAttribute.objects.create(
            directory=directory,
            identifier="Артикул",
            synonym="Артикул",
            value_type=Constant.VALUE_TYPE_STRING,
            length=20,
            position=1,
        )
        producer_attribute = DirectoryAttribute.objects.create(
            directory=directory,
            identifier="Виробник",
            synonym="Виробник",
            value_type=Constant.VALUE_TYPE_DIRECTORY,
            related_directory=related_directory,
            position=2,
        )

        open_response = self.client.post(
            reverse("configurator:directory_element_form_open"),
            {"directory": directory.pk},
        )

        self.assertEqual(open_response.status_code, 200)
        element_form = DirectoryElementFormMetadata.objects.get(directory=directory)
        self.assertEqual(element_form.items.count(), 4)
        self.assertEqual(open_response.json()["directory"]["element_form"]["items"][0]["system_field"], "code")
        producer_item = element_form.items.get(attribute=producer_attribute)
        self.assertEqual(producer_item.control_type, DirectoryElementFormItem.CONTROL_DIRECTORY_SELECT)

        late_attribute = DirectoryAttribute.objects.create(
            directory=directory,
            identifier="Країна",
            synonym="Країна",
            value_type=Constant.VALUE_TYPE_STRING,
            length=60,
            position=3,
        )
        refresh_response = self.client.post(
            reverse("configurator:directory_element_form_open"),
            {"directory": directory.pk},
        )
        available_late_attribute = next(
            field
            for field in refresh_response.json()["directory"]["element_form"]["available_fields"]
            if field["field_kind"] == "attribute" and field["value"] == late_attribute.pk
        )
        self.assertEqual(available_late_attribute["title"], "Країна")
        self.assertTrue(available_late_attribute["used"])
        element_form.refresh_from_db()
        self.assertTrue(element_form.items.filter(attribute=late_attribute).exists())

        attribute_item = element_form.items.get(attribute=attribute)
        edit_response = self.client.post(
            reverse("configurator:directory_element_form_item_save"),
            {
                "form": element_form.pk,
                "id": attribute_item.pk,
                "field_kind": "attribute",
                "attribute": attribute.pk,
                "label": "Внутрішній артикул",
                "control_type": "input",
                "required": "1",
                "visible": "1",
                "width": "half",
                "position_y": "7",
            },
        )

        self.assertEqual(edit_response.status_code, 200)
        attribute_item.refresh_from_db()
        self.assertEqual(attribute_item.label, "Внутрішній артикул")
        self.assertTrue(attribute_item.required)
        self.assertEqual(attribute_item.width, DirectoryElementFormItem.WIDTH_HALF)
        self.assertEqual(attribute_item.position_y, 7)

        name_item = element_form.items.get(system_field=DirectoryElementFormItem.SYSTEM_FIELD_NAME)
        move_response = self.client.post(
            reverse("configurator:directory_element_form_item_move"),
            {"form": element_form.pk, "id": name_item.pk, "direction": "up"},
        )

        self.assertEqual(move_response.status_code, 200)
        self.assertEqual(list(element_form.items.order_by("position").values_list("system_field", flat=True))[:2], ["name", "code"])

        delete_response = self.client.post(
            reverse("configurator:directory_element_form_item_delete"),
            {"form": element_form.pk, "id": attribute_item.pk},
        )

        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(DirectoryElementFormItem.objects.filter(pk=attribute_item.pk).exists())
        available_attribute = next(
            field
            for field in delete_response.json()["directory"]["element_form"]["available_fields"]
            if field["field_kind"] == "attribute" and field["value"] == attribute.pk
        )
        self.assertFalse(available_attribute["used"])
        reopen_response = self.client.post(
            reverse("configurator:directory_element_form_open"),
            {"directory": directory.pk},
        )
        reopened_attribute = next(
            field
            for field in reopen_response.json()["directory"]["element_form"]["available_fields"]
            if field["field_kind"] == "attribute" and field["value"] == attribute.pk
        )
        self.assertFalse(reopened_attribute["used"])

        add_back_response = self.client.post(
            reverse("configurator:directory_element_form_item_save"),
            {
                "form": element_form.pk,
                "field_kind": "attribute",
                "attribute": attribute.pk,
                "label": "Артикул",
                "control_type": "input",
                "visible": "1",
                "width": "auto",
                "position_y": "9",
            },
        )

        self.assertEqual(add_back_response.status_code, 200)
        self.assertTrue(DirectoryElementFormItem.objects.filter(form=element_form, attribute=attribute).exists())
        added_attribute = next(
            field
            for field in add_back_response.json()["directory"]["element_form"]["available_fields"]
            if field["field_kind"] == "attribute" and field["value"] == attribute.pk
        )
        self.assertTrue(added_attribute["used"])

    def test_directory_element_form_rejects_foreign_attribute_and_blocks_requisite_delete(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        directory = Directory.objects.create(identifier="Контрагенти")
        other_directory = Directory.objects.create(identifier="Номенклатура")
        foreign_attribute = DirectoryAttribute.objects.create(
            directory=other_directory,
            identifier="Артикул",
            value_type=Constant.VALUE_TYPE_STRING,
            length=20,
            position=1,
        )
        local_attribute = DirectoryAttribute.objects.create(
            directory=directory,
            identifier="КодЕДРПОУ",
            value_type=Constant.VALUE_TYPE_STRING,
            length=10,
            position=1,
        )
        element_form = DirectoryElementFormMetadata.objects.create(directory=directory)

        invalid_response = self.client.post(
            reverse("configurator:directory_element_form_item_save"),
            {
                "form": element_form.pk,
                "field_kind": "attribute",
                "attribute": foreign_attribute.pk,
                "control_type": "input",
                "visible": "1",
                "width": "auto",
            },
        )

        self.assertEqual(invalid_response.status_code, 400)
        self.assertEqual(element_form.items.count(), 0)

        DirectoryElementFormItem.objects.create(
            form=element_form,
            field_kind=DirectoryElementFormItem.FIELD_KIND_ATTRIBUTE,
            attribute=local_attribute,
            label="Код ЄДРПОУ",
            control_type=DirectoryElementFormItem.CONTROL_INPUT,
            position=1,
        )

        delete_response = self.client.post(
            reverse("configurator:directory_attribute_delete"),
            {"directory": directory.pk, "id": local_attribute.pk},
        )

        self.assertEqual(delete_response.status_code, 400)
        self.assertTrue(DirectoryAttribute.objects.filter(pk=local_attribute.pk).exists())

    def test_metadata_enumeration_crud_values_order_sort_and_service(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_INFOBASE_ID] = self.infobase.pk
        session.save()

        create_response = self.client.post(
            reverse("configurator:enumeration_save"),
            {
                "identifier": "ВидиАмортизації",
                "synonym": "Методи нарахування амортизації",
                "comment": "Методи розрахунку амортизації",
                "description": "Опис методів амортизації",
            },
        )

        self.assertEqual(create_response.status_code, 200)
        enumeration = MetadataEnumeration.objects.get(identifier="ВидиАмортизації")
        self.assertContains(self.client.get(reverse("configurator:index")), "Перечислення")

        value_response = self.client.post(
            reverse("configurator:enumeration_value_save"),
            {
                "enumeration": enumeration.pk,
                "identifier": "ЗменшенняЗалишку",
                "comment": "Розрахунок зносу до залишкової вартості",
                "synonym": "Регресивний",
                "is_active": "1",
            },
        )

        self.assertEqual(value_response.status_code, 200)
        value = MetadataEnumerationValue.objects.get(enumeration=enumeration, identifier="ЗменшенняЗалишку")
        self.assertEqual(value.synonym, "Регресивний")
        self.assertEqual(value.sort_order, 1)

        duplicate_response = self.client.post(
            reverse("configurator:enumeration_value_save"),
            {
                "enumeration": enumeration.pk,
                "identifier": "ЗменшенняЗалишку",
                "synonym": "Дубль",
            },
        )
        self.assertEqual(duplicate_response.status_code, 400)

        linear = MetadataEnumerationValue.objects.create(
            enumeration=enumeration,
            identifier="Лінійний",
            synonym="Лінійний",
            sort_order=2,
        )
        move_response = self.client.post(
            reverse("configurator:enumeration_value_move"),
            {"enumeration": enumeration.pk, "id": linear.pk, "direction": "up"},
        )

        self.assertEqual(move_response.status_code, 200)
        self.assertEqual(list(enumeration.values.order_by("sort_order").values_list("identifier", flat=True)), ["Лінійний", "ЗменшенняЗалишку"])

        sort_response = self.client.post(
            reverse("configurator:enumeration_values_sort"),
            {"enumeration": enumeration.pk},
        )

        self.assertEqual(sort_response.status_code, 200)
        self.assertEqual(list(enumeration.values.order_by("sort_order").values_list("identifier", flat=True)), ["Лінійний", "ЗменшенняЗалишку"])
        self.assertEqual(enumeration_service.get("ВидиАмортизації"), enumeration)
        self.assertEqual(enumeration_service.get_value("ВидиАмортизації", "ЗменшенняЗалишку"), value)
        self.assertEqual(enumeration_service.get_choices("ВидиАмортизації"), [(str(linear.pk), "Лінійний"), (str(value.pk), "Регресивний")])

        edit_response = self.client.post(
            reverse("configurator:enumeration_value_save"),
            {
                "enumeration": enumeration.pk,
                "id": value.pk,
                "identifier": "ЗменшенняЗалишку",
                "comment": "Новий коментар",
                "synonym": "Метод зменшення залишку",
                "is_active": "1",
            },
        )

        self.assertEqual(edit_response.status_code, 200)
        value.refresh_from_db()
        self.assertEqual(value.synonym, "Метод зменшення залишку")
        self.assertEqual(value.comment, "Новий коментар")

    def test_enumeration_requisites_dependencies_and_runtime_select(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        enumeration = MetadataEnumeration.objects.create(identifier="СтатусиДокумента", synonym="Статуси документа")
        draft = MetadataEnumerationValue.objects.create(
            enumeration=enumeration,
            identifier="Чернетка",
            synonym="Чернетка",
            sort_order=1,
        )
        done = MetadataEnumerationValue.objects.create(
            enumeration=enumeration,
            identifier="Проведений",
            synonym="Проведений",
            sort_order=2,
        )
        directory = Directory.objects.create(identifier="Контрагенти")

        attribute_response = self.client.post(
            reverse("configurator:directory_attribute_save"),
            {
                "directory": directory.pk,
                "identifier": "Статус",
                "synonym": "Статус",
                "value_type": "enum",
                "related_enumeration": enumeration.pk,
                "length": "0",
                "precision": "0",
            },
        )

        self.assertEqual(attribute_response.status_code, 200)
        attribute = DirectoryAttribute.objects.get(directory=directory, identifier="Статус")
        self.assertEqual(attribute.related_enumeration, enumeration)

        document = DocumentMetadata.objects.create(identifier="Рахунок")
        field_response = self.client.post(
            reverse("configurator:document_field_save"),
            {
                "document": document.pk,
                "section": "header",
                "identifier": "Статус",
                "synonym": "Статус",
                "data_type": "enum",
                "related_enumeration": enumeration.pk,
                "length": "0",
                "precision": "0",
            },
        )

        self.assertEqual(field_response.status_code, 200)
        field = DocumentFieldMetadata.objects.get(document=document, identifier="Статус")
        self.assertEqual(field.related_enumeration, enumeration)

        delete_enumeration_response = self.client.post(
            reverse("configurator:enumeration_delete"),
            {"id": enumeration.pk},
        )
        self.assertEqual(delete_enumeration_response.status_code, 400)

        instance = DocumentInstance.objects.create(metadata=document, header_values={"Статус": str(done.pk)})
        runtime_response = self.client.get(
            reverse("enterprise:document_instance_detail", kwargs={"metadata_identifier": document.identifier, "pk": instance.pk})
        )

        self.assertContains(runtime_response, '<select class="form-select" id="field-Статус" name="Статус">', html=False)
        self.assertContains(runtime_response, "Проведений")

        delete_value_response = self.client.post(
            reverse("configurator:enumeration_value_delete"),
            {"enumeration": enumeration.pk, "id": done.pk},
        )
        self.assertEqual(delete_value_response.status_code, 400)
        self.assertTrue(MetadataEnumerationValue.objects.filter(pk=done.pk).exists())

        draft.synonym = "Початкова чернетка"
        draft.save(update_fields=["synonym"])
        self.assertEqual(instance.header_values["Статус"], str(done.pk))

    def test_document_metadata_create_edit_copy_delete(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_INFOBASE_ID] = self.infobase.pk
        session.save()

        create_response = self.client.post(
            reverse("configurator:document_save"),
            {
                "identifier": "Рахунок",
                "synonym": "Рахунок",
                "comment": "Рахунок покупцю",
                "journal": "Продажі",
                "numerator": "Продажі",
                "periodicity": "month",
                "number_type": "number",
                "number_length": "9",
                "auto_numbering": "1",
                "unique_control": "1",
                "allow_posting": "1",
                "auto_delete_movements": "1",
                "auto_row_numbering": "1",
                "operational_accounting": "1",
            },
        )

        self.assertEqual(create_response.status_code, 200)
        document = DocumentMetadata.objects.get(identifier="Рахунок")
        self.assertEqual(document.journal, "Продажі")
        self.assertTrue(document.allow_posting)
        self.assertIn("document_form", document.forms_metadata)

        duplicate_response = self.client.post(
            reverse("configurator:document_save"),
            {
                "identifier": "Рахунок",
                "periodicity": "none",
                "number_type": "number",
                "number_length": "9",
            },
        )
        self.assertEqual(duplicate_response.status_code, 400)

        edit_response = self.client.post(
            reverse("configurator:document_save"),
            {
                "id": document.pk,
                "identifier": "ВидатковаНакладна",
                "synonym": "Видаткова накладна",
                "journal": "Склад",
                "periodicity": "year",
                "number_type": "text",
                "number_length": "12",
                "auto_numbering": "1",
            },
        )
        self.assertEqual(edit_response.status_code, 200)
        document.refresh_from_db()
        self.assertEqual(document.identifier, "ВидатковаНакладна")
        self.assertEqual(document.number_type, DocumentMetadata.NUMBER_TYPE_TEXT)
        self.assertFalse(document.unique_control)

        field = DocumentFieldMetadata.objects.create(
            document=document,
            section=DocumentFieldMetadata.SECTION_HEADER,
            identifier="Сума",
            data_type=DocumentFieldMetadata.TYPE_NUMBER,
            length=10,
            precision=2,
            position=1,
        )
        copy_response = self.client.post(reverse("configurator:document_copy"), {"id": document.pk})
        self.assertEqual(copy_response.status_code, 200)
        copied = DocumentMetadata.objects.get(identifier="ВидатковаНакладнаКопія1")
        self.assertEqual(copied.fields.count(), 1)
        self.assertEqual(copied.fields.first().identifier, field.identifier)

        page_response = self.client.get(reverse("configurator:index"))
        self.assertContains(page_response, "Документи")
        self.assertContains(page_response, "Додати")
        self.assertContains(page_response, "Видаткова накладна")

        delete_response = self.client.post(reverse("configurator:document_delete"), {"id": document.pk})
        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(DocumentMetadata.objects.filter(pk=document.pk).exists())

    def test_document_field_create_edit_delete_and_move(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        document = DocumentMetadata.objects.create(identifier="Замовлення")
        directory = Directory.objects.create(identifier="Номенклатура")

        create_response = self.client.post(
            reverse("configurator:document_field_save"),
            {
                "document": document.pk,
                "section": "header",
                "identifier": "Контрагент",
                "synonym": "Контрагент",
                "data_type": "directory",
                "related_directory": directory.pk,
                "default_value": "",
                "required": "1",
            },
        )
        self.assertEqual(create_response.status_code, 200)
        self.assertEqual(create_response.json()["document"]["header_fields"][0]["identifier"], "Контрагент")
        field = DocumentFieldMetadata.objects.get(document=document, identifier="Контрагент")
        self.assertEqual(field.position, 1)
        self.assertTrue(field.required)

        duplicate_response = self.client.post(
            reverse("configurator:document_field_save"),
            {
                "document": document.pk,
                "section": "header",
                "identifier": "Контрагент",
                "data_type": "string",
                "length": "10",
            },
        )
        self.assertEqual(duplicate_response.status_code, 400)

        edit_response = self.client.post(
            reverse("configurator:document_field_save"),
            {
                "document": document.pk,
                "id": field.pk,
                "section": "header",
                "identifier": "Сума",
                "synonym": "Сума",
                "data_type": "number",
                "length": "10",
                "precision": "2",
                "default_value": "0",
            },
        )
        self.assertEqual(edit_response.status_code, 200)
        field.refresh_from_db()
        self.assertEqual(field.identifier, "Сума")
        self.assertEqual(field.precision, 2)
        self.assertFalse(field.required)

        second = DocumentFieldMetadata.objects.create(
            document=document,
            section=DocumentFieldMetadata.SECTION_HEADER,
            identifier="ДатаОплати",
            data_type=DocumentFieldMetadata.TYPE_DATE,
            position=2,
        )
        move_response = self.client.post(
            reverse("configurator:document_field_move"),
            {"document": document.pk, "id": second.pk, "direction": "up"},
        )
        self.assertEqual(move_response.status_code, 200)
        self.assertEqual(
            list(document.fields.filter(section="header").order_by("position").values_list("identifier", flat=True)),
            ["ДатаОплати", "Сума"],
        )

        delete_response = self.client.post(
            reverse("configurator:document_field_delete"),
            {"document": document.pk, "id": field.pk, "section": "header"},
        )
        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(DocumentFieldMetadata.objects.filter(pk=field.pk).exists())

    def test_document_delete_blocked_when_instances_exist(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        document = DocumentMetadata.objects.create(identifier="Акт")
        DocumentInstance.objects.create(metadata=document, number="1")

        delete_response = self.client.post(reverse("configurator:document_delete"), {"id": document.pk})

        self.assertEqual(delete_response.status_code, 400)
        self.assertTrue(DocumentMetadata.objects.filter(pk=document.pk).exists())

    def test_metadata_journal_create_composition_column_and_runtime(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_INFOBASE_ID] = self.infobase.pk
        session.save()

        invoice = DocumentMetadata.objects.create(identifier="Рахунок", synonym="Рахунок")
        act = DocumentMetadata.objects.create(identifier="Акт", synonym="Акт")
        DocumentFieldMetadata.objects.create(
            document=invoice,
            section=DocumentFieldMetadata.SECTION_HEADER,
            identifier="Контрагент",
            synonym="Контрагент",
            data_type=DocumentFieldMetadata.TYPE_STRING,
            length=80,
            position=1,
        )

        create_response = self.client.post(
            reverse("configurator:journal_save"),
            {
                "identifier": "РозрахунковіДокументи",
                "synonym": "Розрахункові документи",
                "comment": "Спільний журнал",
                "journal_type": "normal",
                "description": "",
            },
        )
        self.assertEqual(create_response.status_code, 200)
        journal = MetadataJournal.objects.get(identifier="РозрахунковіДокументи")
        self.assertEqual(journal.forms_metadata["journal_list"], "standard")

        add_invoice = self.client.post(reverse("configurator:journal_document_add"), {"journal": journal.pk, "document_type": invoice.pk})
        add_act = self.client.post(reverse("configurator:journal_document_add"), {"journal": journal.pk, "document_type": act.pk})
        self.assertEqual(add_invoice.status_code, 200)
        self.assertEqual(add_act.status_code, 200)
        self.assertEqual(journal.documents.count(), 2)

        date_column = self.client.post(
            reverse("configurator:journal_column_save"),
            {
                "journal": journal.pk,
                "identifier": "Дата",
                "title": "Дата",
                "source_type": "system",
                "source_field": "date",
                "width": "110",
                "is_visible": "1",
            },
        )
        number_column = self.client.post(
            reverse("configurator:journal_column_save"),
            {
                "journal": journal.pk,
                "identifier": "Номер",
                "title": "Номер",
                "source_type": "system",
                "source_field": "number",
                "width": "100",
                "is_visible": "1",
            },
        )
        self.assertEqual(date_column.status_code, 200)
        self.assertEqual(number_column.status_code, 200)
        self.assertEqual(journal.columns.count(), 2)

        first = DocumentInstance.objects.create(metadata=invoice, number="125", date=timezone.datetime(2026, 9, 1, 10, tzinfo=datetime_timezone.utc), header_values={"Контрагент": "ТОВ Альфа"})
        second = DocumentInstance.objects.create(metadata=act, number="33", date=timezone.datetime(2026, 9, 2, 10, tzinfo=datetime_timezone.utc))

        runtime = JournalRuntimeService(journal.identifier, self.user).context()
        self.assertEqual([row.object_id for row in runtime["rows"]], [second.pk, first.pk])
        self.assertEqual(runtime["rows"][0].document_identifier, "Акт")
        self.assertEqual(
            runtime["rows"][0].edit_url,
            reverse("enterprise:document_instance_detail", kwargs={"metadata_identifier": "Акт", "pk": second.pk}),
        )

        response = self.client.get(reverse("enterprise:journal_runtime", kwargs={"journal_identifier": journal.identifier}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Розрахункові документи")
        self.assertContains(response, "125")
        self.assertContains(response, "33")

        detail_response = self.client.get(runtime["rows"][0].edit_url)
        self.assertEqual(detail_response.status_code, 200)

    def test_metadata_journal_permissions_and_delete_keeps_documents(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        document = DocumentMetadata.objects.create(identifier="ПлатіжнеДоручення")
        journal = MetadataJournal.objects.create(identifier="БанківськіДокументи", synonym="Банківські документи")
        MetadataJournalDocument.objects.create(journal=journal, document_type=document, sort_order=1)
        MetadataJournalColumn.objects.create(journal=journal, identifier="Номер", title="Номер", source_type="system", source_field="number", sort_order=1)
        instance = DocumentInstance.objects.create(metadata=document, number="1")

        self.assertTrue(document_registry.user_can_view(self.user, document))
        delete_response = self.client.post(reverse("configurator:journal_delete"), {"id": journal.pk})

        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(MetadataJournal.objects.filter(pk=journal.pk).exists())
        self.assertTrue(DocumentInstance.objects.filter(pk=instance.pk).exists())

    def test_new_metadata_journal_uses_same_runtime_url(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        session = self.client.session
        session[SESSION_INFOBASE_ID] = self.infobase.pk
        session.save()
        document = DocumentMetadata.objects.create(identifier="АвансовийЗвіт")
        journal = MetadataJournal.objects.create(identifier="АвансовіЗвіти", synonym="Авансові звіти")
        MetadataJournalDocument.objects.create(journal=journal, document_type=document, sort_order=1)
        MetadataJournalColumn.objects.create(journal=journal, identifier="Документ", title="Документ", source_type="system", source_field="document", sort_order=1)

        response = self.client.get(reverse("enterprise:journal_runtime", kwargs={"journal_identifier": "АвансовіЗвіти"}))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "enterprise/journal_runtime.html")
        self.assertContains(response, "Авансові звіти")

    def test_document_form_builder_crud_reorder_and_restore(self):
        permission = Permission.objects.get(
            codename="access_configurator",
            content_type__app_label="configurator",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        document = DocumentMetadata.objects.create(identifier="InvoiceForm")
        header = DocumentFieldMetadata.objects.create(
            document=document,
            section=DocumentFieldMetadata.SECTION_HEADER,
            identifier="Customer",
            synonym="Customer",
            position=1,
        )
        table = DocumentFieldMetadata.objects.create(
            document=document,
            section=DocumentFieldMetadata.SECTION_TABLE,
            identifier="Quantity",
            synonym="Quantity",
            position=1,
        )

        opened = self.client.post(reverse("configurator:document_form_open"), {"document": document.pk})
        self.assertEqual(opened.status_code, 200)
        document_form = DocumentFormMetadata.objects.get(document=document)
        self.assertEqual(
            {field["id"] for field in opened.json()["document"]["document_form"]["available_fields"]},
            {header.pk, table.pk, "number", "date"},
        )

        saved_form = self.client.post(
            reverse("configurator:document_form_save"),
            {"id": document_form.pk, "title": "Invoice", "columns": "2"},
        )
        self.assertEqual(saved_form.status_code, 200)
        document_form.refresh_from_db()
        self.assertEqual(document_form.columns, 2)

        first = self.client.post(
            reverse("configurator:document_form_item_save"),
            {"form": document_form.pk, "field": header.pk, "title": "Buyer", "width": "240", "visible": "1"},
        )
        second = self.client.post(
            reverse("configurator:document_form_item_save"),
            {"form": document_form.pk, "field": table.pk, "title": "Qty", "width": "120", "visible": "1"},
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        header_item = DocumentFormItem.objects.get(form=document_form, field=header)
        duplicate = self.client.post(
            reverse("configurator:document_form_item_save"),
            {"form": document_form.pk, "field": header.pk, "title": "Duplicate", "width": "180"},
        )
        self.assertEqual(duplicate.status_code, 400)

        delete_response = self.client.post(
            reverse("configurator:document_form_item_delete"),
            {"form": document_form.pk, "id": header_item.pk},
        )
        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(DocumentFormItem.objects.filter(pk=header_item.pk).exists())
        reopened = self.client.post(reverse("configurator:document_form_open"), {"document": document.pk})
        self.assertEqual(reopened.status_code, 200)
        self.assertEqual(reopened.json()["document"]["document_form"]["title"], "Invoice")
        self.assertEqual(len(reopened.json()["document"]["document_form"]["table_items"]), 1)
