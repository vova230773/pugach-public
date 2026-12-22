from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.core.exceptions import PermissionDenied

from users.models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ("username", "first_name", "last_name", "email", "inn", "akod", "special_rights")
    search_fields = ("username", "first_name", "last_name", "email", "inn", "akod")
    list_filter = ("special_rights",)
    fieldsets = DjangoUserAdmin.fieldsets + (
        ("Додаткові поля", {"fields": ("image", "phone_number", "inn", "akod", "special_rights")}),
    )
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ("Додаткові поля", {"fields": ("phone_number", "inn", "akod", "special_rights")}),
    )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            fields.extend(("special_rights", "is_superuser", "is_staff", "groups", "user_permissions"))
        return fields

    def save_model(self, request, obj, form, change):
        if not request.user.is_superuser:
            previous = User.objects.filter(pk=obj.pk).first() if change else None
            for field in ("special_rights", "is_superuser", "is_staff"):
                if bool(getattr(obj, field)) != bool(previous and getattr(previous, field)):
                    raise PermissionDenied
        super().save_model(request, obj, form, change)
