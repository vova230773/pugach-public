from django.apps import AppConfig


def license_record_to_dict(license_item):
    return {
        "id": license_item.pk,
        "guid": license_item.guid,
        "create_at": license_item.create_at.isoformat() if license_item.create_at else None,
        "data_po": license_item.data_po.isoformat() if license_item.data_po else None,
        "okpo": license_item.okpo,
        "contragent": license_item.contragent,
    }


def install_local_license_lookup():
    from core.models import licenss
    from core import license_api

    if getattr(license_api, "_local_license_lookup_installed", False):
        return

    original_fetch_license_by_okpo = license_api.fetch_license_by_okpo
    original_fetch_license_by_auth_code = license_api.fetch_license_by_auth_code

    def local_license_by_okpo(okpo):
        okpo = str(okpo or "").strip()
        if not okpo:
            return None
        license_item = (
            licenss.objects.filter(okpo=okpo)
            .order_by("-data_po", "-create_at", "-pk")
            .first()
        )
        if not license_item:
            return None
        return license_record_to_dict(license_item)

    def local_license_by_auth_code(auth_code):
        auth_code = license_api.normalize_license_auth_code(auth_code)
        if not auth_code:
            return None
        for license_item in licenss.objects.only(
            "pk",
            "guid",
            "create_at",
            "data_po",
            "okpo",
            "contragent",
        ):
            if license_api.license_auth_code_matches(license_item.guid, auth_code):
                return license_record_to_dict(license_item)
        return None

    def fetch_license_by_okpo(okpo):
        return local_license_by_okpo(okpo) or original_fetch_license_by_okpo(okpo)

    def fetch_license_by_auth_code(auth_code):
        return local_license_by_auth_code(auth_code) or original_fetch_license_by_auth_code(auth_code)

    license_api.local_license_by_okpo = local_license_by_okpo
    license_api.local_license_by_auth_code = local_license_by_auth_code
    license_api.fetch_license_by_okpo = fetch_license_by_okpo
    license_api.fetch_license_by_auth_code = fetch_license_by_auth_code
    license_api._local_license_lookup_installed = True

    try:
        from documentflow import views as documentflow_views
    except Exception:
        documentflow_views = None
    if documentflow_views is not None:
        documentflow_views.fetch_license_by_okpo = fetch_license_by_okpo
        documentflow_views.fetch_license_by_auth_code = fetch_license_by_auth_code

    try:
        from core import signals as core_signals
    except Exception:
        core_signals = None
    if core_signals is not None:
        core_signals.fetch_license_by_okpo = fetch_license_by_okpo


def install_order_access_guards():
    from django.contrib.auth.decorators import login_required

    from news.decorators import employee_cabinet_required, my_cabinet_required
    try:
        from order import views as order_views
    except ModuleNotFoundError as exc:
        if exc.name != "order":
            raise
        return

    if getattr(order_views.order, "_cabinet_access_wrapped", False):
        return

    order_views.order = employee_cabinet_required(order_views.order)
    order_views.order._cabinet_access_wrapped = True
    order_views.order2 = login_required(order_views.order2)
    order_views.order2._cabinet_access_wrapped = True
    order_views.orderss = my_cabinet_required(order_views.orderss)
    order_views.orderss._cabinet_access_wrapped = True

    try:
        from order import urls as order_urls
    except Exception:
        return

    replacements = {
        "orders": order_views.order,
        "orders2": order_views.order2,
        "orderss": order_views.orderss,
    }
    for pattern in order_urls.urlpatterns:
        replacement = replacements.get(getattr(pattern, "name", None))
        if replacement is not None:
            pattern._callback = replacement


class NewsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "news"
    verbose_name = "\u041d\u043e\u0432\u0438\u043d\u0438"

    def ready(self):
        install_local_license_lookup()
        install_order_access_guards()
