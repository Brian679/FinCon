from django import forms

from core.crud import BaseModelForm, BootstrapFormMixin
from departments.models import StandApplication
from finance.models import Licence, Receipt, RevenueHead
from workflow.models import Complaint, ServiceRequest


class PayForm(BootstrapFormMixin, forms.Form):
    account = forms.ChoiceField()
    revenue_head = forms.ModelChoiceField(queryset=RevenueHead.objects.alive().filter(is_active=True, payable_online=True), label="Paying for")
    amount = forms.DecimalField(max_digits=12, decimal_places=2, min_value=1)
    method = forms.ChoiceField(label="Pay with", choices=[(Receipt.Method.ECOCASH, "EcoCash"), (Receipt.Method.INNBUCKS, "InnBucks")])
    phone = forms.CharField(max_length=20, help_text="Mobile money number to receive the payment prompt")

    def __init__(self, *args, accounts=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].choices = [(str(a.pk), f"{a.account_number} – {a.name} (owes USD {a.balance:,.2f})") for a in accounts]


class ClientLicenceForm(BaseModelForm):
    stand_number = forms.CharField(label="Stand number", max_length=40, required=False,
                                   help_text="The stand / shop where you trade (it must be registered to you). Leave blank if you have none.")

    class Meta:
        model = Licence
        fields = ["licence_type", "business_name", "business_activity", "premises", "ward"]

    field_order = ["stand_number", "licence_type", "business_name", "business_activity", "premises", "ward"]


class ClientComplaintForm(BaseModelForm):
    class Meta:
        model = Complaint
        fields = ["kind", "department", "subject", "details", "ward"]


class ClientRequestForm(BaseModelForm):
    class Meta:
        model = ServiceRequest
        fields = ["category", "description", "location", "ward"]


class ClientStandForm(BaseModelForm):
    area = forms.ModelChoiceField(queryset=None, required=False, label="Area you want",
                                  empty_label="Any area – offer me the first stand that comes out",
                                  help_text="You can apply even if there are no stands in that area yet: you join the waiting list and are told "
                                            "when stands come out there (or in another area).")

    class Meta:
        model = StandApplication
        fields = ["stand_type", "area", "preferred_location", "ward", "national_id", "phone"]
        labels = {"preferred_location": "Or type the place if it is not in the list"}

    field_order = ["stand_type", "area", "preferred_location", "ward", "national_id", "phone"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from departments.services import stand_areas
        from finance.models import TradingArea

        self.fields["preferred_location"].required = False
        self.fields["area"].queryset = TradingArea.objects.alive().filter(is_active=True).order_by("name")
        free = {a.pk: n for a, n in stand_areas()}
        self.fields["area"].label_from_instance = lambda a: f"{a.name} – {free[a.pk]} stand{'s' if free[a.pk] != 1 else ''} available" if a.pk in free \
            else f"{a.name} – none yet (waiting list)"


class StandMeetingForm(BootstrapFormMixin, forms.Form):
    purpose = forms.CharField(label="What is the meeting about?", max_length=255)
    preferred_date = forms.DateField(label="Day", widget=forms.DateInput(attrs={"type": "date"}))
    preferred_time = forms.TimeField(label="Time (optional)", required=False, widget=forms.TimeInput(attrs={"type": "time"}))
    phone = forms.CharField(max_length=30)


class ClaimForm(BaseModelForm):
    class Meta:
        from finance.models import AccountClaim

        model = AccountClaim
        fields = ["claim_type", "stand_number", "area", "location", "business_name", "id_number", "phone", "notes"]
        labels = {"area": "Shopping centre / township / growth point"}
        help_texts = {"notes": "Anything that helps us find your stand: previous owner, agreement number, licence number…"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from finance.models import TradingArea

        self.fields["area"].queryset = TradingArea.objects.alive().filter(is_active=True)
        self.fields["phone"].required = True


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
    files = MultipleFileField(label="Plan files (you can choose several)", required=True,
                              help_text="Drawings, site plan, title deeds, photos – PDF, JPG, PNG, DWG, DXF or ZIP, up to 25 MB each.")


class ClientPlanForm(BaseModelForm):
    files = MultipleFileField(label="Plan files (you can choose several)", required=False,
                              help_text="Drawings, site plan, title deeds, photos – PDF, JPG, PNG, DWG, DXF or ZIP, up to 25 MB each.")

    class Meta:
        from departments.models import BuildingPlan

        model = BuildingPlan
        fields = ["stand_number", "location", "ward", "development_type", "description", "floor_area", "phone"]


class CertificateRequestForm(BootstrapFormMixin, forms.Form):
    """Same choices as the client app's "Request a letter or certificate" screen."""

    from finance.models import CertificateRequest as _CR, StandBeneficiary as _SB

    kind = forms.ChoiceField(label="Letter / certificate", choices=[c for c in _CR.Kind.choices if c[0] != "BURIAL"])
    stand_number = forms.CharField(label="Stand number", max_length=40, required=False)
    letter_for = forms.ChoiceField(label="Letter for", required=False)
    first_name = forms.CharField(label="Name", max_length=100, required=False)
    last_name = forms.CharField(label="Surname", max_length=100, required=False)
    id_number = forms.CharField(label="ID number", max_length=30, required=False)
    phone = forms.CharField(max_length=30, required=False)
    relationship = forms.ChoiceField(choices=_SB.Relationship.choices, required=False, initial="CHILD")
    address = forms.CharField(label="Where I live (village, street, stand)", max_length=255, required=False)
    other_party_name = forms.CharField(label="Full name", max_length=200, required=False)
    other_party_id = forms.CharField(label="National ID", max_length=30, required=False)
    event_date = forms.DateField(label="Date", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    purpose = forms.CharField(label="What it is for (bank, school, passport, sale …)", max_length=255, required=False)

    def __init__(self, *args, people=(), user=None, **kwargs):
        super().__init__(*args, **kwargs)
        me = f"Me ({user.get_full_name() or user.username})" if user else "Me"
        self.fields["letter_for"].choices = ([("ME", me)] + [(str(b.pk), f"{b.full_name} – {b.get_relationship_display().split(' (')[0]} (stand {b.property.stand_number})")
                                                             for b in people] + [("NEW", "Someone else on this stand")])


class StandPersonForm(BaseModelForm):
    class Meta:
        from finance.models import StandBeneficiary

        model = StandBeneficiary
        fields = ["full_name", "relationship", "national_id", "phone", "date_of_birth", "lives_here", "notes"]
        widgets = {"date_of_birth": forms.DateInput(attrs={"type": "date"})}


class FindFineForm(BootstrapFormMixin, forms.Form):
    reference = forms.CharField(label="Fine number", max_length=30)
    id_or_phone = forms.CharField(label="Phone number or National ID", max_length=40)


class PermitApplyForm(BootstrapFormMixin, forms.Form):
    from social.models import ResourcePermit as _RP

    permit_type = forms.ChoiceField(label="What do you want to collect?", choices=[c for c in _RP.PermitType.choices])
    location = forms.CharField(label="Where (river, pit, forest, village)", max_length=200)
    ward = forms.IntegerField(required=False, min_value=1, max_value=99)
    quantity = forms.DecimalField(label="How much", max_digits=12, decimal_places=2, min_value=0.01)
    collection_date = forms.DateField(label="Date you will collect", widget=forms.DateInput(attrs={"type": "date"}))
    days = forms.IntegerField(label="Permit valid for (days)", min_value=1, max_value=365, initial=7)
    purpose = forms.CharField(label="What is it for?", required=False, widget=forms.Textarea(attrs={"rows": 2}))


class ProfileForm(BootstrapFormMixin, forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(label="Surname", max_length=150)
    phone = forms.CharField(label="Mobile number", max_length=20)
    email = forms.EmailField(required=False)
    national_id = forms.CharField(label="National ID", max_length=30, required=False)
    ward = forms.IntegerField(required=False, min_value=1, max_value=99)
