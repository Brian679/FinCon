"""Record options, laid out like the Django admin.

Lists – a row opens with one click or tap; a long press (touch or mouse) or a right-click pops up its options:

    <tr data-href="{{ url }}" data-more><th>{% row_menu obj open=url edit=edit_url share=url %}<a href="…">Other action</a>{% endrow_menu %}…

Record pages – admin object-tools pills (Edit, the record's own actions, Print, Share):

    {% object_tools obj edit=edit_url print=True share=request.path %}<a href="…">Other action</a>{% endobject_tools %}

Delete is never a loose button: it is the last item of a row's options, and the red link in the submit row at the bottom
of the record's change form (``{% delete_link obj next %}``), as in the admin."""
from django import template
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from core import deletion

register = template.Library()


def _delete_url(request, obj, nxt=None):
    if obj is None or request is None or not getattr(obj, "pk", None) or not deletion.can_delete(request.user, obj):
        return ""
    nxt = nxt or request.get_full_path()
    return reverse("core:delete", args=[obj._meta.label, obj.pk]) + "?next=" + escape(nxt)


class _Node(template.Node):
    def __init__(self, nodelist, obj, kwargs, mode):
        self.nodelist, self.obj, self.kwargs, self.mode = nodelist, obj, kwargs, mode

    def render(self, context):
        obj = self.obj.resolve(context) if self.obj is not None else None
        kw = {k: v.resolve(context) for k, v in self.kwargs.items()}
        request = context.get("request")
        inner = self.nodelist.render(context).strip()
        share = ""
        if kw.get("share"):
            url = request.build_absolute_uri(kw["share"]) if request else kw["share"]
            share = format_html('<a href="#" data-share-url="{}" data-share-title="{}">Share</a>', url, str(obj or ""))
        if self.mode == "tools":
            items = []
            if kw.get("edit"):
                items.append(format_html('<a href="{}" class="changelink">Edit</a>', kw["edit"]))
            if inner:
                items.append(inner)
            if kw.get("print"):
                items.append('<a href="#" data-print>Print</a>')
            if share:
                items.append(share)
            if not items:
                return ""
            return mark_safe('<ul class="object-tools no-print">' + "".join(f'<li class="ot-group">{i}</li>' for i in items) + "</ul>")
        # row options: hidden; shown at the pointer on long press / right-click
        items = []
        if kw.get("open"):
            items.append(format_html('<a href="{}" class="ctx-open">Open</a>', kw["open"]))
        if kw.get("edit"):
            items.append(format_html('<a href="{}">Edit</a>', kw["edit"]))
        if inner:
            items.append(inner)
        if kw.get("print"):
            items.append('<a href="#" data-print>Print</a>')
        if share:
            items.append(share)
        dl = _delete_url(request, obj, kw.get("next"))
        if dl:
            items.append(format_html('<hr><a href="{}" class="ctx-danger">Delete</a>', mark_safe(dl)))
        if not items:
            return ""
        return mark_safe('<div class="row-menu" hidden>' + "".join(items) + "</div>")


def _parse(parser, token, end, mode):
    bits = token.split_contents()[1:]
    obj, kwargs = None, {}
    for b in bits:
        if "=" in b:
            k, v = b.split("=", 1)
            kwargs[k] = parser.compile_filter(v)
        else:
            obj = parser.compile_filter(b)
    nodelist = parser.parse((end,))
    parser.delete_first_token()
    return _Node(nodelist, obj, kwargs, mode)


@register.tag
def row_menu(parser, token):
    return _parse(parser, token, "endrow_menu", "row")


@register.tag
def object_tools(parser, token):
    return _parse(parser, token, "endobject_tools", "tools")


@register.simple_tag(takes_context=True)
def delete_link(context, obj, next_url=None, label="Delete"):
    """The admin's red Delete link for the submit row, or nothing when the record may not be deleted."""
    url = _delete_url(context.get("request"), obj, next_url)
    return format_html('<a href="{}" class="deletelink">{}</a>', mark_safe(url), label) if url else ""


@register.filter
def model_label(value):
    """'accounts.User' -> 'User'; any app.Model label -> the model's verbose name."""
    from django.apps import apps

    try:
        m = apps.get_model(value)
        return str(m._meta.verbose_name).capitalize()
    except (LookupError, ValueError, TypeError):
        return value
