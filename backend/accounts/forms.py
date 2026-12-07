from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm

from core.crud import BootstrapFormMixin
from core.models import Department

from . import roles
from .models import User


class LoginForm(BootstrapFormMixin, AuthenticationForm):
    error_messages = {
        "invalid_login": "Incorrect username or password. After 5 failed attempts the account is locked for 15 minutes.",
        "inactive": "This account has been deactivated. Contact the ICT administrator.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password"].required = False   # contracted personnel: access code in the username box, no password

    def clean(self):
        username, password = self.cleaned_data.get("username"), self.cleaned_data.get("password")
        if username and not password:
            from django.contrib.auth import authenticate

            self.user_cache = authenticate(self.request, username=username, password="")
            if self.user_cache is None:
                raise forms.ValidationError("Incorrect username or password, or the access code is not valid.", code="invalid_login")
            self.confirm_login_allowed(self.user_cache)
            return self.cleaned_data
        return super().clean()


class ContractForm(BootstrapFormMixin, forms.Form):
    """Head of department: engage contracted personnel for the department's work."""

    department = forms.ChoiceField(choices=Department.choices)
    engagement = forms.ChoiceField(label="Engaged as")
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(label="Surname", max_length=150)
    national_id = forms.CharField(label="National ID number", max_length=30)
    phone = forms.CharField(label="Mobile number", max_length=30)
    email = forms.EmailField(required=False)
    position = forms.CharField(label="Position / assignment", max_length=120, required=False,
                               help_text="Leave blank to use the engagement.")
    firm = forms.CharField(label="Contracting firm (if any)", max_length=150, required=False)
    scope_of_work = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False)
    deliverables = forms.CharField(label="Deliverables / targets", widget=forms.Textarea(attrs={"rows": 2}), required=False)
    supervisor = forms.ModelChoiceField(queryset=User.objects.none(), required=False, help_text="Confirms the work reports with the head of department.")
    start_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    end_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    currency = forms.ChoiceField(choices=[("USD", "USD"), ("ZWG", "ZWG")], initial="USD")
    rate = forms.DecimalField(label="Rate", max_digits=12, decimal_places=2, required=False, min_value=0)
    rate_basis = forms.ChoiceField(label="Paid", required=False)
    contract_value = forms.DecimalField(label="Contract value", max_digits=14, decimal_places=2, required=False, min_value=0)
    features = forms.MultipleChoiceField(label="Duties", widget=forms.CheckboxSelectMultiple)

    def __init__(self, *args, issuer=None, editing=False, department=None, **kwargs):
        super().__init__(*args, **kwargs)
        from . import contracts as ct

        dept = department or (self.data.get("department") if self.is_bound and issuer and issuer.is_ceo else None) or (
            self.initial.get("department")) or issuer.department
        if dept not in Department.values:
            dept = issuer.department
        self.department_code = dept
        if issuer.is_ceo and not editing:
            self.fields["department"].initial = dept
            self.fields["department"].help_text = "Changing the department changes the engagements and duties offered."
        else:
            self.fields["department"].choices = [(dept, Department(dept).label)]
            self.fields["department"].initial = dept
            self.fields["department"].disabled = True
            self.fields["department"].required = False
        self.fields["engagement"].choices = [("", "---------")] + [(k, label) for k, label, _f, _d in ct.engagements(dept)]
        self.fields["features"].choices = ct.feature_choices(department=dept)
        self.fields["supervisor"].queryset = ct.supervisor_choices(dept)
        self.fields["supervisor"].label_from_instance = lambda u: f"{u.get_full_name()} – {u.role_label}"
        self.fields["rate_basis"].choices = [("", "---------")] + ct.RateBasis.CHOICES
        self.engagement_options = ct.engagement_options(dept)
        if editing:
            for f in ("first_name", "last_name", "national_id", "start_date"):
                self.fields[f].disabled = True
                self.fields[f].required = False

    def clean(self):
        data = super().clean()
        if data.get("rate") is not None and not data.get("rate_basis"):
            self.add_error("rate_basis", "Choose how the rate is paid.")
        if not (data.get("position") or "").strip() and data.get("engagement") == "other":
            self.add_error("position", "This field is required.")
        data["department"] = self.department_code
        return data


class StyledPasswordChangeForm(BootstrapFormMixin, PasswordChangeForm):
    pass


class StaffUserForm(BootstrapFormMixin, forms.ModelForm):
    """Used by the System Administrator to register council employees."""

    temporary_password = forms.CharField(
        required=False, widget=forms.PasswordInput(render_value=False),
        help_text="Leave blank when editing to keep the current password. The user must change it at first login.",
    )

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "phone", "employee_number", "national_id", "role", "department",
                  "annual_leave_days", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"] = forms.ChoiceField(label="Role", choices=roles.role_choices(), widget=forms.Select(attrs={"class": "form-select"}))
        if self.instance.pk and self.instance.role and not any(
                self.instance.role == c for _g, opts in self.fields["role"].choices[1:] for c, _l in opts):
            # a made role that has since been switched off stays selectable for the people who still hold it
            self.fields["role"].choices += [(self.instance.role, self.instance.role_label)]
        if not self.instance.pk:
            self.fields["temporary_password"].required = True
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True
        self.fields["annual_leave_days"].required = False
        self.fields["department"].required = False
        self.fields["department"].help_text = "Only for interns – other roles belong to their role's department."

    def clean(self):
        data = super().clean()
        role = data.get("role")
        if role in roles.ANY_DEPARTMENT_ROLES and not data.get("department"):
            self.add_error("department", "Choose the department this intern works in.")
        return data

    def clean_annual_leave_days(self):
        return self.cleaned_data.get("annual_leave_days") or 22

    def save(self, commit=True):
        user = super().save(commit=False)
        user.user_type = User.UserType.STAFF
        user.department = roles.role_department(user.role) or self.cleaned_data.get("department") or ""
        pwd = self.cleaned_data.get("temporary_password")
        if pwd:
            user.set_password(pwd)
            user.must_change_password = True
        if commit:
            user.save()
        return user


class ClientRegistrationForm(BootstrapFormMixin, forms.ModelForm):
    password1 = forms.CharField(label="Password", widget=forms.PasswordInput)
    password2 = forms.CharField(label="Confirm password", widget=forms.PasswordInput)
    class Meta:
        model = User
        fields = ["first_name", "last_name", "username", "email", "phone", "national_id"]
        labels = {"username": "Username (you will log in with this)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in ("first_name", "last_name", "phone", "national_id"):
            self.fields[f].required = True
        self.order_fields(["first_name", "last_name", "username", "email", "phone", "national_id", "password1", "password2"])

    def clean(self):
        data = super().clean()
        if data.get("password1") != data.get("password2"):
            raise forms.ValidationError("The passwords do not match.")
        from django.contrib.auth.password_validation import validate_password

        if data.get("password1"):
            validate_password(data["password1"])
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.user_type = User.UserType.CLIENT
        user.role = ""
        user.department = ""
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
        return user


class CustomRoleForm(BootstrapFormMixin, forms.ModelForm):
    """The Roles page: a role's name, department, level and the capabilities it holds."""

    start_from = forms.ChoiceField(label="Start from", required=False)
    capabilities = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        from .models import CustomRole

        model = CustomRole
        fields = ["name", "department", "level", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["capabilities"].choices = [(c, c) for c in roles.all_capabilities()]
        self.fields["start_from"].choices = [c for c in roles.role_choices() if c[0] != ""]
        self.fields["start_from"].choices.insert(0, ("", "---------"))
        self.fields["start_from"].widget.attrs["class"] = "form-select"
        if self.instance.pk:
            self.initial["capabilities"] = list(self.instance.capabilities)
            del self.fields["start_from"]

    def save(self, commit=True):
        role = super().save(commit=False)
        role.capabilities = self.cleaned_data.get("capabilities") or []
        if commit:
            role.save()
        return role
