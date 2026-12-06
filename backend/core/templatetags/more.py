"""The ⋮ "more options" menu used on lists, cards and record pages (website). Usage:

    {% more_menu obj edit=url print=True share=url next=url %}<a href="…">Other action</a>{% endmore_menu %}

Edit, Print, Share and Delete are added for the record when they apply (Delete only when the signed-in person may delete it).
Right-click or a long press on an element marked ``data-more`` opens its menu."""
from django import template
from django.urls import reverse
from django.utils.html import escape, format_html

from core import deletion

register = template.Library()


class MoreMenuNode(template.Node):
    def __init__(self, nodelist, obj, kwargs):
        self.nodelist, self.obj, self.kwargs = nodelist, obj, kwargs

    def render(self, context):
        obj = self.obj.resolve(context) if self.obj is not None else None
        kw = {k: v.resolve(context) for k, v in self.kwargs.items()}
        request = context.get("request")
        inner = self.nodelist.render(context).strip()
        items = [inner] if inner else []
        if kw.get("edit"):
            items.append(format_html('<a class="dropdown-item" href="{}">Edit</a>', kw["edit"]))
        if kw.get("print"):
            items.append('<a class="dropdown-item" href="#" data-print>Print</a>')
        if kw.get("share"):
            url = request.build_absolute_uri(kw["share"]) if request else kw["share"]
            items.append(format_html('<a class="dropdown-item" href="#" data-share-url="{}" data-share-title="{}">Share</a>', url, str(obj or "")))
        if obj is not None and request is not None and deletion.can_delete(request.user, obj):
            nxt = kw.get("next") or request.get_full_path()
            url = reverse("core:delete", args=[obj._meta.label, obj.pk]) + "?next=" + escape(nxt)
            items.append('<div class="dropdown-divider"></div>' + format_html('<a class="dropdown-item text-danger" href="{}">Delete</a>', url))
        if not items:
            return ""
        label = kw.get("label", "")
        btn = (f'<button class="btn btn-sm btn-light border more-btn" type="button" data-bs-toggle="dropdown" aria-expanded="false" '
               f'aria-label="More options" title="More options"><span aria-hidden="true">&#8942;</span>{" " + escape(label) if label else ""}</button>')
        return (f'<div class="dropdown more-menu d-inline-block no-print">{btn}'
                f'<div class="dropdown-menu dropdown-menu-end shadow">{"".join(items)}</div></div>')


@register.tag
def more_menu(parser, token):
    bits = token.split_contents()[1:]
    obj, kwargs = None, {}
    for b in bits:
        if "=" in b:
            k, v = b.split("=", 1)
            kwargs[k] = parser.compile_filter(v)
        else:
            obj = parser.compile_filter(b)
    nodelist = parser.parse(("endmore_menu",))
    parser.delete_first_token()
    return MoreMenuNode(nodelist, obj, kwargs)
