from django.contrib import admin

from enterprise.models import EnterpriseDatabase, InformationBase


@admin.register(EnterpriseDatabase)
class EnterpriseDatabaseAdmin(admin.ModelAdmin):
    list_display = ("display_name", "alias", "name", "is_active", "updated_at")
    list_filter = ("is_active", "engine")
    search_fields = ("display_name", "alias", "name")
    readonly_fields = ("engine",)


@admin.register(InformationBase)
class InformationBaseAdmin(admin.ModelAdmin):
    list_display = ("display_name", "database_alias", "is_active", "sort_order", "updated_at")
    list_filter = ("is_active", "database_alias")
    search_fields = ("display_name", "database_alias")
    ordering = ("sort_order", "display_name")
