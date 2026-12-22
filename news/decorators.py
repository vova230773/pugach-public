from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect


def user_has_special_rights(user):
    return bool(
        getattr(user, "has_special_rights", getattr(user, "special_rights", False))
    )


def special_rights_required(view_func):
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not user_has_special_rights(request.user):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)

    return wrapped


NEWS_ACCESS_PERMISSION = "news.can_use_news_journal"
MY_CABINET_PERMISSION = "news.can_use_my_cabinet"
EMPLOYEE_CABINET_PERMISSION = "news.can_use_employee_cabinet"


def direct_user_permission_required(permission_name, redirect_url=None):
    permission_app_label, permission_codename = permission_name.split(".", 1)

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            has_access = (
                request.user.has_perm(permission_name)
                or request.user.user_permissions.filter(
                    codename=permission_codename,
                    content_type__app_label=permission_app_label,
                ).exists()
            )
            if not has_access:
                if redirect_url:
                    return redirect(redirect_url)
                raise PermissionDenied
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator


news_user_required = direct_user_permission_required(NEWS_ACCESS_PERMISSION)
my_cabinet_required = direct_user_permission_required(
    MY_CABINET_PERMISSION,
    redirect_url="order:orders2",
)
employee_cabinet_required = direct_user_permission_required(EMPLOYEE_CABINET_PERMISSION)
