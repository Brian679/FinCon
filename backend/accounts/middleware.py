from django.shortcuts import redirect
from django.urls import reverse


class ForcePasswordChangeMiddleware:
    """Users created by the administrator must set their own password first."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and user.must_change_password:
            allowed = {reverse("accounts:password_change"), reverse("accounts:logout")}
            if request.path not in allowed and not request.path.startswith(("/static/", "/api/")):
                return redirect("accounts:password_change")
        return self.get_response(request)


class ContractorActivityMiddleware:
    """Every page a contracted person opens on the staff website is recorded in the audit trail (what they change is
    recorded anyway). They have no password, so the password page is closed to them."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and user.role == "CONTRACTOR":
            if request.path == reverse("accounts:password_change"):
                return redirect("accounts:home")
            if request.method == "GET" and not request.path.startswith(("/static/", "/media/", "/api/")):
                from core import audit
                from core.models import AuditLog

                audit.log(AuditLog.Action.OTHER, user=user, request=request, message=f"Opened {request.path}")
        return self.get_response(request)
