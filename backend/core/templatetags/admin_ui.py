"""Admin-style building blocks for record pages.

    {% field "Department" %}{{ obj.get_department_display }}{% endfield %}   – a read-only row in a fieldset.module.aligned
"""
from django import template
from django.utils.html import format_html

register = template.Library()


class FieldNode(template.Node):
    def __init__(self, label, nodelist):
        self.label, self.nodelist = label, nodelist

    def render(self, context):
        value = self.nodelist.render(context).strip() or "–"
        return format_html('<div class="form-row"><div class="flex-container"><label>{}:</label><div class="readonly">{}</div></div></div>',
                           self.label.resolve(context), _safe(value))


def _safe(v):
    from django.utils.safestring import mark_safe

    return mark_safe(v)


@register.tag
def field(parser, token):
    bits = token.split_contents()
    if len(bits) != 2:
        raise template.TemplateSyntaxError("{% field \"Label\" %}…{% endfield %}")
    nodelist = parser.parse(("endfield",))
    parser.delete_first_token()
    return FieldNode(parser.compile_filter(bits[1]), nodelist)
