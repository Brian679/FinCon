from django import forms

from core.crud import BootstrapFormMixin

from .models import GisLayer


class LayerForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = GisLayer
        fields = ["name", "kind", "colour", "department", "visible", "description"]
        widgets = {"colour": forms.TextInput(attrs={"type": "color", "class": "form-control form-control-color"}), "description": forms.Textarea(attrs={"rows": 3})}


class ImportForm(BootstrapFormMixin, forms.Form):
    file = forms.FileField(label="File", widget=forms.ClearableFileInput(attrs={"accept": ".geojson,.json,.kml,.kmz,.zip"}))
    layer = forms.ModelChoiceField(queryset=GisLayer.objects.none(), required=False, empty_label="New layer")
    new_name = forms.CharField(label="New layer name", max_length=120, required=False)
    replace = forms.BooleanField(label="Replace what the layer has", required=False)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["layer"].queryset = GisLayer.objects.alive()

    def clean(self):
        d = super().clean()
        if not d.get("layer"):
            name = (d.get("new_name") or "").strip()
            if not name:
                self.add_error("new_name", "Enter a name for the new layer.")
            elif GisLayer.objects.alive().filter(name__iexact=name).exists():
                self.add_error("new_name", "A layer with this name already exists.")
        return d
