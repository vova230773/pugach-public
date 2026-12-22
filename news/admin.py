from datetime import date

from django import forms
from django.contrib import admin
from django.contrib.admin.sites import NotRegistered
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import UserChangeForm as DjangoUserChangeForm
from django.contrib.auth.models import Permission
from import_export.admin import ImportExportModelAdmin

from core.models import licenss
from news.decorators import (
    EMPLOYEE_CABINET_PERMISSION,
    MY_CABINET_PERMISSION,
    NEWS_ACCESS_PERMISSION,
)
from news.models import NewsNote, RSSNewsItem, RSSSource, UserNews
from users.admin import UserAdmin as ProjectUserAdmin


ACCOUNTING_ACCESS_PERMISSION = "accounting.can_use_accounting"

USER_PERMISSION_FIELDS = {
    "is_news_user": (NEWS_ACCESS_PERMISSION, "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043d\u043e\u0432\u0438\u043d"),
    "is_my_cabinet_user": (
        MY_CABINET_PERMISSION,
        "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043f\u0456\u0434\u0441\u0438\u0441\u0442\u0435\u043c\u0438 \u041c\u0456\u0439 \u041a\u0430\u0431\u0456\u043d\u0435\u0442",
    ),
    "is_employee_cabinet_user": (
        EMPLOYEE_CABINET_PERMISSION,
        "\u041a\u043e\u0440\u0438\u0441\u0442\u0443\u0432\u0430\u0447 \u043f\u0456\u0434\u0441\u0438\u0441\u0442\u0435\u043c\u0438 \u041a\u0430\u0431\u0456\u043d\u0435\u0442 \u041f\u0440\u0430\u0446\u0456\u0432\u043d\u0438\u043a\u0430",
    ),
    "is_accounting_user": (
        ACCOUNTING_ACCESS_PERMISSION,
        "Доступ до бухгалтерії",
    ),
}
User = get_user_model()
USER_MODEL_FIELDS = {field.name for field in User._meta.get_fields()}
USER_SPECIAL_RIGHTS_FIELD = (
    "has_special_rights"
    if "has_special_rights" in USER_MODEL_FIELDS
    else "special_rights"
)


def permission_parts(permission_name):
    return permission_name.split(".", 1)


def user_has_direct_permission(user, permission_name):
    app_label, codename = permission_parts(permission_name)
    return user.user_permissions.filter(
        codename=codename,
        content_type__app_label=app_label,
    ).exists()


class UserSubsystemAdminForm(DjangoUserChangeForm):
    is_news_user = forms.BooleanField(
        label=USER_PERMISSION_FIELDS["is_news_user"][1],
        required=False,
    )
    is_my_cabinet_user = forms.BooleanField(
        label=USER_PERMISSION_FIELDS["is_my_cabinet_user"][1],
        required=False,
    )
    is_employee_cabinet_user = forms.BooleanField(
        label=USER_PERMISSION_FIELDS["is_employee_cabinet_user"][1],
        required=False,
    )
    is_accounting_user = forms.BooleanField(
        label=USER_PERMISSION_FIELDS["is_accounting_user"][1],
        required=False,
    )

    class Meta:
        model = User
        fields = "__all__"

    def __init__(self, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request
        for field_name, (permission_name, _label) in USER_PERMISSION_FIELDS.items():
            if self.instance and self.instance.pk:
                self.fields[field_name].initial = user_has_direct_permission(
                    self.instance,
                    permission_name,
                )
            if request is not None and not request.user.is_superuser:
                self.fields[field_name].disabled = True
                self.fields[field_name].help_text = (
                    "\u0417\u043c\u0456\u043d\u044e\u0432\u0430\u0442\u0438 \u043c\u043e\u0436\u0435 \u0442\u0456\u043b\u044c\u043a\u0438 \u0430\u0434\u043c\u0456\u043d\u0456\u0441\u0442\u0440\u0430\u0442\u043e\u0440 \u0441\u0438\u0441\u0442\u0435\u043c\u0438."
                )

    def sync_subsystem_permissions(self, user):
        if self.request is not None and not self.request.user.is_superuser:
            return user

        for field_name, (permission_name, _label) in USER_PERMISSION_FIELDS.items():
            app_label, codename = permission_parts(permission_name)
            try:
                permission = Permission.objects.get(
                    codename=codename,
                    content_type__app_label=app_label,
                )
            except Permission.DoesNotExist:
                continue
            if self.cleaned_data.get(field_name):
                user.user_permissions.add(permission)
            else:
                user.user_permissions.remove(permission)
        return user

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            self.sync_subsystem_permissions(user)
        else:
            save_m2m = self.save_m2m

            def save_m2m_with_subsystem_permissions():
                save_m2m()
                self.sync_subsystem_permissions(user)

            self.save_m2m = save_m2m_with_subsystem_permissions
        return user


try:
    admin.site.unregister(User)
except NotRegistered:
    pass


@admin.register(User)
class SubsystemUserAdmin(ProjectUserAdmin):
    form = UserSubsystemAdminForm
    list_display = [
        "username",
        "first_name",
        "last_name",
        "email",
        *[
            field_name
            for field_name in ("inn", "akod", USER_SPECIAL_RIGHTS_FIELD)
            if field_name in USER_MODEL_FIELDS
        ],
        "is_news_user_display",
        "is_my_cabinet_user_display",
        "is_employee_cabinet_user_display",
        "is_accounting_user_display",
    ]
    list_filter = [
        *[field_name for field_name in (USER_SPECIAL_RIGHTS_FIELD,) if field_name in USER_MODEL_FIELDS],
        "user_permissions",
    ]
    search_fields = [
        field_name
        for field_name in ("username", "first_name", "last_name", "email", "inn", "akod")
        if field_name in USER_MODEL_FIELDS
    ]
    _extra_user_fields = tuple(
        field_name
        for field_name in ("image", "phone_number", "inn", "akod", USER_SPECIAL_RIGHTS_FIELD, "can_use_accounting")
        if field_name in USER_MODEL_FIELDS
    )
    fieldsets = DjangoUserAdmin.fieldsets + (
        (
            "Додаткові поля",
            {
                "fields": _extra_user_fields,
            },
        ),
        (
            "Підсистеми",
            {
                "fields": (
                    "is_news_user",
                    "is_my_cabinet_user",
                    "is_employee_cabinet_user",
                    "is_accounting_user",
                )
            },
        ),
    )

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)

        class RequestAwareForm(form):
            def __init__(self, *args, **form_kwargs):
                if issubclass(form, UserSubsystemAdminForm):
                    form_kwargs["request"] = request
                super().__init__(*args, **form_kwargs)

        return RequestAwareForm

    @admin.display(boolean=True, description=USER_PERMISSION_FIELDS["is_news_user"][1])
    def is_news_user_display(self, obj):
        return user_has_direct_permission(obj, NEWS_ACCESS_PERMISSION)

    @admin.display(boolean=True, description=USER_PERMISSION_FIELDS["is_my_cabinet_user"][1])
    def is_my_cabinet_user_display(self, obj):
        return user_has_direct_permission(obj, MY_CABINET_PERMISSION)

    @admin.display(boolean=True, description=USER_PERMISSION_FIELDS["is_employee_cabinet_user"][1])
    def is_employee_cabinet_user_display(self, obj):
        return user_has_direct_permission(obj, EMPLOYEE_CABINET_PERMISSION)

    @admin.display(boolean=True, description=USER_PERMISSION_FIELDS["is_accounting_user"][1])
    def is_accounting_user_display(self, obj):
        return user_has_direct_permission(obj, ACCOUNTING_ACCESS_PERMISSION)


def parse_admin_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


class LicenseDateFromFilter(admin.SimpleListFilter):
    title = "???????? ??? ?? ?"
    parameter_name = "data_po_from"

    def lookups(self, request, model_admin):
        return ()

    def queryset(self, request, queryset):
        selected_date = parse_admin_date(self.value())
        if selected_date:
            return queryset.filter(data_po__date__gte=selected_date)
        return queryset


class LicenseDateToFilter(admin.SimpleListFilter):
    title = "???????? ??? ?? ??"
    parameter_name = "data_po_to"

    def lookups(self, request, model_admin):
        return ()

    def queryset(self, request, queryset):
        selected_date = parse_admin_date(self.value())
        if selected_date:
            return queryset.filter(data_po__date__lte=selected_date)
        return queryset


try:
    admin.site.unregister(licenss)
except NotRegistered:
    pass


@admin.register(licenss)
class LicenseDateRangeAdmin(ImportExportModelAdmin):
    change_list_template = "admin/core/licenss/change_list.html"
    list_display = ["okpo", "data_po", "create_at", "guid", "contragent"]
    list_filter = (LicenseDateFromFilter, LicenseDateToFilter)
    search_fields = ["okpo", "data_po", "contragent"]

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        date_from = parse_admin_date(request.GET.get("data_po_from"))
        date_to = parse_admin_date(request.GET.get("data_po_to"))
        if date_from:
            queryset = queryset.filter(data_po__date__gte=date_from)
        if date_to:
            queryset = queryset.filter(data_po__date__lte=date_to)
        return queryset

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context["data_po_from"] = request.GET.get("data_po_from", "")
        extra_context["data_po_to"] = request.GET.get("data_po_to", "")
        return super().changelist_view(request, extra_context=extra_context)



@admin.register(UserNews)
class UserNewsAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "created_by",
        "created_at",
        "updated_by",
        "updated_at",
        "is_editing_locked",
    )
    search_fields = ("title", "sentence_summary", "paragraph_summary")
    list_select_related = ("created_by", "updated_by")


@admin.register(NewsNote)
class NewsNoteAdmin(admin.ModelAdmin):
    list_display = ("article", "author", "created_at")
    search_fields = ("article__title", "text", "author__username")
    list_select_related = ("article", "author")


@admin.register(RSSSource)
class RSSSourceAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "feed_url",
        "site_url",
        "is_active",
        "last_fetch_status",
        "last_fetch_at",
        "sort_order",
    )
    list_filter = ("is_active",)
    search_fields = ("name", "feed_url", "site_url")
    ordering = ("sort_order", "name", "id")


@admin.register(RSSNewsItem)
class RSSNewsItemAdmin(admin.ModelAdmin):
    list_display = ("title", "source", "original_source_name", "published_at", "is_selected")
    list_filter = ("is_selected", "source")
    search_fields = ("title", "description", "link", "source__name", "original_source_name")
    list_select_related = ("source",)
    ordering = ("-published_at", "-id")
