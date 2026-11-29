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
    """Head of department: engage contracted personnel and choose what they may use."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(label="Surname", max_length=150)
    national_id = forms.CharField(label="National ID number", max_length=30)
    phone = forms.CharField(label="Mobile number", max_length=30)
    email = forms.EmailField(required=False)
    position = forms.CharField(label="Position / assignment", max_length=120)
    firm = forms.CharField(label="Contracting firm (if any)", max_length=150, required=False)
    scope_of_work = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False)
    start_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    end_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    features = forms.MultipleChoiceField(label="Features they may use", widget=forms.CheckboxSelectMultiple)

    def __init__(self, *args, issuer=None, editing=False, **kwargs):
        super().__init__(*args, **kwargs)
        from .contracts import feature_choices

        self.fields["features"].choices = feature_choices(issuer)
        if editing:
            for f in ("first_name", "last_name", "national_id", "start_date"):
                self.fields[f].disabled = True
                self.fields[f].required = False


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
        self.fields["role"].required = True
        self.fields["role"].choices = [c for c in self.fields["role"].choices if c[0] != "CONTRACTOR"]
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True
        self.fields["annual_leave_days"].required = False
        grouped = {}
        for code, (label, dept, _lvl) in roles.ROLES.items():
            grouped.setdefault(Department(dept).label if dept else "Any department", []).append((code, label))
        self.fields["role"].choices = [("", "---------")] + list(grouped.items())
        self.fields["department"].required = False
        self.fields["department"].help_text = "Only for interns – other roles belong to their role's department."

    def clean(self):
        data = super().clean()
        role = data.get("role")
        if role in roles.ANY_DEPARTMENT_ROLES and not data.get("department"):
            self.add_error("department", "Choose the department this intern works in.")
        return data
        if not self.instance.pk:
            self.fields["temporary_password"].required = True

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
