from django import template
from django.urls import reverse

from core import deletion

register = template.Library()


@register.simple_tag(takes_context=True)
def delete_url(context, obj, next_url=""):
    """The delete link for ``obj`` if the signed-in user may delete it, else "" (so the button is simply not shown)."""
    request = context.get("request")
    if request is None or obj is None or not deletion.can_delete(request.user, obj):
        return ""
    url = reverse("core:delete", args=[obj._meta.label, obj.pk])
    return f"{url}?next={next_url or request.get_full_path()}"


@register.inclusion_tag("generic/_delete_button.html", takes_context=True)
def delete_button(context, obj, next_url="", label="Delete", css="btn btn-sm btn-outline-danger"):
    request = context.get("request")
    ok = request is not None and obj is not None and deletion.can_delete(request.user, obj)
    return {"ok": ok, "obj": obj, "label": label, "css": css, "csrf_token": context.get("csrf_token"),
            "action": reverse("core:delete", args=[obj._meta.label, obj.pk]) if ok else "",
            "next": next_url or (request.get_full_path() if request else "")}
