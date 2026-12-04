from django import forms

from core.crud import BaseModelForm, BootstrapFormMixin
from departments.models import StandApplication
from finance.models import Receipt, RevenueHead
from workflow.models import Complaint, ServiceRequest


class PayForm(BootstrapFormMixin, forms.Form):
    account = forms.ChoiceField()
    revenue_head = forms.ModelChoiceField(queryset=RevenueHead.objects.alive().filter(is_active=True, payable_online=True), label="Description")
    amount = forms.DecimalField(max_digits=12, decimal_places=2, min_value=1)
    method = forms.ChoiceField(label="Payment method", choices=[(Receipt.Method.ECOCASH, "EcoCash"), (Receipt.Method.INNBUCKS, "InnBucks")])
    phone = forms.CharField(label="Mobile number", max_length=20)

    def __init__(self, *args, accounts=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].choices = [(str(a.pk), f"{a.account_number} – {a.name} (owes USD {a.balance:,.2f})") for a in accounts]




class ClientComplaintForm(BaseModelForm):
    class Meta:
        model = Complaint
        fields = ["kind", "department", "subject", "details", "ward"]


class ClientRequestForm(BaseModelForm):
    class Meta:
        model = ServiceRequest
        fields = ["category", "description", "location", "ward"]


class ClientStandForm(BaseModelForm):
    area = forms.ModelChoiceField(queryset=None, required=False, label="Area", empty_label="Any area")

    class Meta:
        model = StandApplication
        fields = ["stand_type", "area", "preferred_location", "ward", "national_id", "phone"]
        labels = {"preferred_location": "Other location"}

    field_order = ["stand_type", "area", "preferred_location", "ward", "national_id", "phone"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from departments.services import stand_areas
        from finance.models import TradingArea

        self.fields["preferred_location"].required = False
        self.fields["area"].queryset = TradingArea.objects.alive().filter(is_active=True).order_by("name")
        free = {a.pk: n for a, n in stand_areas()}
        self.fields["area"].label_from_instance = lambda a: f"{a.name} – {free[a.pk]} stand{'s' if free[a.pk] != 1 else ''} available" if a.pk in free \
            else f"{a.name} – none available"




class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"multiple": True, "accept": ".pdf,.jpg,.jpeg,.png,.dwg,.dxf,.zip"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        if isinstance(data, (list, tuple)):
            return [super(MultipleFileField, self).clean(d, initial) for d in data if d]
        return [super().clean(data, initial)] if data else []


class PlanFilesForm(BootstrapFormMixin, forms.Form):
    files = MultipleFileField(label="Files", required=True, help_text="PDF, JPG, PNG, DWG, DXF or ZIP, max. 25 MB each")


class ClientPlanForm(BaseModelForm):
    files = MultipleFileField(label="Files", required=False, help_text="PDF, JPG, PNG, DWG, DXF or ZIP, max. 25 MB each")

    class Meta:
        from departments.models import BuildingPlan

        model = BuildingPlan
        fields = ["stand_number", "location", "ward", "development_type", "description", "floor_area", "phone"]


class CertificateRequestForm(BootstrapFormMixin, forms.Form):
    """Same choices as the client app's "Request a letter or certificate" screen."""

    from finance.models import CertificateRequest as _CR, StandBeneficiary as _SB

    PURPOSES = ["Bank account", "School enrolment", "Passport / national ID", "Employment", "Mobile line registration", "Court / legal",
                "Utility connection", "Other"]

    kind = forms.ChoiceField(label="Document", choices=[c for c in _CR.Kind.choices if c[0] != "BURIAL"])
    stand_number = forms.CharField(label="Stand number", max_length=40, required=False)
    letter_for = forms.ChoiceField(label="Issued to", required=False)
    first_name = forms.CharField(label="First name", max_length=100, required=False)
    last_name = forms.CharField(label="Surname", max_length=100, required=False)
    id_number = forms.CharField(label="National ID number", max_length=30, required=False)
    phone = forms.CharField(label="Mobile number", max_length=30, required=False)
    relationship = forms.ChoiceField(label="Relationship to holder", choices=_SB.Relationship.choices, required=False, initial="CHILD")
    address = forms.CharField(label="Residential address", max_length=255, required=False)
    other_party_name = forms.CharField(label="Full name", max_length=200, required=False)
    other_party_id = forms.CharField(label="National ID", max_length=30, required=False)
    event_date = forms.DateField(label="Date", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    purpose = forms.ChoiceField(label="Purpose", choices=[("", "—")] + [(p, p) for p in PURPOSES], required=False)
    purpose_other = forms.CharField(label="Purpose (other)", max_length=255, required=False)

    def clean(self):
        d = super().clean()
        if d.get("purpose") == "Other":
            d["purpose"] = (d.get("purpose_other") or "").strip()
        return d

    def __init__(self, *args, people=(), user=None, **kwargs):
        super().__init__(*args, **kwargs)
        me = f"Me ({user.get_full_name() or user.username})" if user else "Me"
        self.fields["letter_for"].choices = ([("ME", me)] + [(str(b.pk), f"{b.full_name} – {b.get_relationship_display().split(' (')[0]} (stand {b.property.stand_number})")
                                                             for b in people] + [("NEW", "Another person on the property")])


class StandPersonForm(BaseModelForm):
    class Meta:
        from finance.models import StandBeneficiary

        model = StandBeneficiary
        fields = ["full_name", "relationship", "national_id", "phone", "date_of_birth", "lives_here", "notes"]
        widgets = {"date_of_birth": forms.DateInput(attrs={"type": "date"})}


class FindFineForm(BootstrapFormMixin, forms.Form):
    reference = forms.CharField(label="Fine number", max_length=30)
    id_or_phone = forms.CharField(label="Mobile number or National ID number", max_length=40)


class PermitApplyForm(BootstrapFormMixin, forms.Form):
    from social.models import ResourcePermit as _RP

    permit_type = forms.ChoiceField(label="Resource", choices=[c for c in _RP.PermitType.choices])
    location = forms.CharField(label="Site", max_length=200)
    ward = forms.IntegerField(required=False, min_value=1, max_value=99)
    quantity = forms.DecimalField(label="Quantity", max_digits=12, decimal_places=2, min_value=0.01)
    collection_date = forms.DateField(label="Collection date", widget=forms.DateInput(attrs={"type": "date"}))
    days = forms.IntegerField(label="Validity (days)", min_value=1, max_value=365, initial=7)
    purpose = forms.CharField(label="Purpose", required=False, max_length=255)
    vehicle_reg = forms.CharField(label="Vehicle registration", max_length=20, required=False)
    vehicle_type = forms.ChoiceField(label="Vehicle type", required=False, choices=[("", "—")] + list(_RP._meta.get_field("vehicle_type").choices))
    driver_name = forms.CharField(label="Driver name", max_length=120, required=False)
    driver_id = forms.CharField(label="Driver National ID", max_length=30, required=False)
    driver_phone = forms.CharField(label="Driver mobile number", max_length=30, required=False)
    destination = forms.CharField(label="Destination", max_length=200, required=False)


class ProfileForm(BootstrapFormMixin, forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(label="Surname", max_length=150)
    phone = forms.CharField(label="Mobile number", max_length=20)
    email = forms.EmailField(required=False)
    national_id = forms.CharField(label="National ID", max_length=30, required=False)
    ward = forms.IntegerField(required=False, min_value=1, max_value=99)


def _plain(form_class):
    """Resident forms show labels only – no explanatory help text from the models."""
    keep = {name for name, f in getattr(form_class, "declared_fields", {}).items() if f.help_text}
    init = form_class.__init__

    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        for name, f in self.fields.items():
            if name not in keep:
                f.help_text = ""

    form_class.__init__ = __init__
    return form_class


for _cls in list(globals().values()):
    if isinstance(_cls, type) and issubclass(_cls, forms.BaseForm) and _cls.__module__ == __name__:
        _plain(_cls)
