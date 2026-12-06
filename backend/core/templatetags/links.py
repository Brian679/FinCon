from django import template
from django.urls import NoReverseMatch, resolve, reverse

register = template.Library()


@register.simple_tag(takes_context=True)
def open_url(context, name, *args):
    """The URL for ``name`` if the signed-in user may open that page, else "" (show plain text instead of a link that ends on "not allowed")."""
    request = context.get("request")
    try:
        url = reverse(name, args=args)
    except NoReverseMatch:
        return ""
    view = resolve(url).func
    caps = getattr(getattr(view, "view_class", None), "required_caps", ()) or getattr(view, "required_caps", ())
    if request is None or (caps and not request.user.has_cap(*caps)):
        return ""
    return url
