from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from core.models import Department

from . import roles


class User(AbstractUser):
    """Council staff member or registered client (ratepayer / resident).

    Staff accounts can only be created by the System Administrator through the
    restricted administration pages; there is no staff self-registration.
    """

    class UserType(models.TextChoices):
        STAFF = "STAFF", "Council staff"
        CLIENT = "CLIENT", "Client / community member"

    user_type = models.CharField(max_length=6, choices=UserType.choices, default=UserType.STAFF, db_index=True)
    department = models.CharField(max_length=10, choices=Department.choices, blank=True, db_index=True)
    role = models.CharField(max_length=30, blank=True, db_index=True)   # a code from roles.ROLES or a CustomRole
    employee_number = models.CharField(max_length=30, unique=True, null=True, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    national_id = models.CharField("National ID", max_length=30, blank=True)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    must_change_password = models.BooleanField(default=False)
    annual_leave_days = models.PositiveSmallIntegerField("Annual leave days a year", default=22)
    tokens_valid_after = models.DateTimeField(null=True, blank=True, editable=False,
                                              help_text="App logins issued before this time no longer work (password changed, user deactivated …)")
    failed_login_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["department", "last_name", "first_name"]

    def __str__(self):
        name = self.get_full_name() or self.username
        if self.is_staff_member and self.role:
            return f"{name} ({self.role_label})"
        return name

    # ------------------------------------------------------------------ RBAC
    @property
    def is_staff_member(self):
        return self.user_type == self.UserType.STAFF

    @property
    def is_client(self):
        return self.user_type == self.UserType.CLIENT

    @property
    def role_label(self):
        return roles.role_label(self.role)

    def get_role_display(self):
        return self.role_label

    @property
    def level(self):
        return roles.role_level(self.role)

    @property
    def is_head(self):
        return self.level in (roles.Level.HEAD, roles.Level.EXECUTIVE)

    @property
    def is_ceo(self):
        return self.role == "CEO"

    @property
    def is_sysadmin(self):
        return self.is_superuser or self.role == "SYSADMIN"

    @property
    def capabilities(self):
        if not self.is_active:
            return set()
        if self.is_client:
            return set(roles.CLIENT_CAPS)
        if self.role == "CONTRACTOR":
            contract = getattr(self, "contract", None) if self.pk else None
            return set(contract.caps) | {"dashboard", "tasks.view", "contracts.report"} if contract is not None and contract.is_current else set()
        caps = roles.capabilities_for(self.role)
        if self.is_superuser:
            caps |= {"users.manage", "audit.view_trail", "audit.view_all", "system.settings"}
        return caps

    def has_cap(self, *caps):
        """True if the user holds ANY of the capabilities given."""
        mine = self.capabilities
        return any(c in mine for c in caps)

    def sees_all_departments(self):
        return self.is_ceo or self.has_cap("audit.view_all")

    def clean(self):
        if self.user_type == self.UserType.STAFF and self.role in roles.ANY_DEPARTMENT_ROLES and not self.department:
            raise ValidationError({"department": "Choose the department this person works in."})
        if self.user_type == self.UserType.STAFF and self.role:
            expected = roles.role_department(self.role)
            if self.department and expected and self.department != expected:
                raise ValidationError({"role": f"The role '{self.role_label}' belongs to the {Department(expected).label} department."})
            self.department = expected or self.department
        if self.user_type == self.UserType.CLIENT:
            self.department = ""
            self.role = ""

    def save(self, *args, **kwargs):
        if self.user_type == self.UserType.STAFF and self.role and not self.department:
            self.department = roles.role_department(self.role) or ""
        super().save(*args, **kwargs)

    # ------------------------------------------------------------- lockout
    MAX_FAILED_LOGINS = 5
    LOCKOUT_MINUTES = 15

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())

    def register_failed_login(self):
        self.failed_login_attempts += 1
        if self.failed_login_attempts >= self.MAX_FAILED_LOGINS:
            self.locked_until = timezone.now() + timezone.timedelta(minutes=self.LOCKOUT_MINUTES)
            self.failed_login_attempts = 0
        User.objects.filter(pk=self.pk).update(
            failed_login_attempts=self.failed_login_attempts, locked_until=self.locked_until
        )

    def register_successful_login(self):
        if self.failed_login_attempts or self.locked_until:
            User.objects.filter(pk=self.pk).update(failed_login_attempts=0, locked_until=None)

    # ------------------------------------------------------------ navigation
    def nav_items(self):
        from .navigation import build_nav

        return build_nav(self)


class ContractAccess(models.Model):
    """Contracted personnel engaged by a department. The head of department issues an access code; the person logs in with the
    code alone, sees only the features chosen here, and loses access when the contract ends or is revoked."""

    reference = models.CharField(max_length=20, unique=True, editable=False)
    user = models.OneToOneField(User, on_delete=models.PROTECT, related_name="contract")
    department = models.CharField(max_length=10, choices=Department.choices, db_index=True)
    position = models.CharField("Position / assignment", max_length=120)
    firm = models.CharField("Contracting firm (if any)", max_length=150, blank=True)
    scope_of_work = models.TextField("Scope of work", blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    features = models.JSONField(default=list, help_text="Feature keys chosen by the head of department")
    caps = models.JSONField(default=list, editable=False, help_text="Capabilities granted (never more than the issuer holds)")
    code_hash = models.CharField(max_length=64, unique=True, editable=False)
    code_hint = models.CharField(max_length=4, editable=False)
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="contracts_issued")
    issued_at = models.DateTimeField(default=timezone.now)
    code_issued_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    revoke_reason = models.CharField(max_length=255, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    engagement = models.CharField(max_length=40, blank=True)
    supervisor = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="contracts_supervised")
    rate = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    rate_basis = models.CharField(max_length=6, blank=True, choices=[("DAY", "Per day"), ("HOUR", "Per hour"), ("MONTH", "Per month"),
                                                                     ("JOB", "Per job / item"), ("LUMP", "Lump sum")])
    currency = models.CharField(max_length=3, default="USD")
    contract_value = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    deliverables = models.TextField(blank=True)

    class Meta:
        ordering = ["-issued_at"]
        verbose_name = "contracted personnel access"

    @property
    def engagement_label(self):
        from .contracts import engagement_label

        return engagement_label(self.department, self.engagement) if self.engagement else ""

    @property
    def unit(self):
        return {"DAY": "days", "HOUR": "hours", "MONTH": "months", "JOB": "jobs", "LUMP": "milestones"}.get(self.rate_basis, "units")

    def __str__(self):
        return f"{self.reference} {self.user.get_full_name()}"

    @property
    def status(self):
        today = timezone.localdate()
        if self.revoked_at:
            return "REVOKED"
        if today < self.start_date:
            return "PENDING"
        if today > self.end_date:
            return "EXPIRED"
        return "ACTIVE"

    @property
    def status_label(self):
        return {"REVOKED": "Revoked", "PENDING": "Not yet started", "EXPIRED": "Contract ended", "ACTIVE": "Active"}[self.status]

    @property
    def is_current(self):
        return self.status == "ACTIVE" and self.user.is_active


class ContractReport(models.Model):
    """Work done by contracted personnel, confirmed (or returned) by the supervisor or head of department."""

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Awaiting confirmation"
        CONFIRMED = "CONFIRMED", "Confirmed"
        RETURNED = "RETURNED", "Returned"

    contract = models.ForeignKey(ContractAccess, on_delete=models.PROTECT, related_name="reports")
    date = models.DateField()
    work_done = models.TextField()
    location = models.CharField(max_length=150, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED, db_index=True)
    submitted_at = models.DateTimeField(default=timezone.now)
    reviewed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-date", "-submitted_at"]

    def __str__(self):
        return f"{self.contract.reference} {self.date}"


def safe_reverse(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return "#"



from django.db.models.signals import pre_save  # noqa: E402
from django.dispatch import receiver  # noqa: E402


@receiver(pre_save, sender=User)
def _sign_out_devices(sender, instance, **kwargs):
    """A new password, a deactivated account or a new role ends every app session (lost / stolen phone)."""
    if not instance.pk:
        return
    old = sender.objects.filter(pk=instance.pk).values("password", "is_active", "role").first()
    if old and (old["password"] != instance.password or (old["is_active"] and not instance.is_active) or old["role"] != instance.role):
        now = timezone.now()
        instance.tokens_valid_after = now
        # also written directly, because callers often save with update_fields=["password", …]
        sender.objects.filter(pk=instance.pk).update(tokens_valid_after=now)


class CustomRole(models.Model):
    """A role made by the ICT administrator on the Roles page: a name, a department, a level and what it may do.

    Built-in roles live in roles.ROLES; these are added to them at run time (see roles.custom_roles)."""

    class Level(models.TextChoices):
        HEAD = roles.Level.HEAD, "Head of department"
        OFFICER = roles.Level.OFFICER, "Officer"
        CLERK = roles.Level.CLERK, "Clerk / assistant"

    code = models.CharField(max_length=30, unique=True, editable=False)
    name = models.CharField("Role name", max_length=120, unique=True)
    department = models.CharField(max_length=10, choices=Department.choices)
    level = models.CharField(max_length=10, choices=Level.choices, default=Level.OFFICER)
    capabilities = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField("Active", default=True)
    created_by = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["department", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.code:
            import re

            base = "C_" + (re.sub(r"[^A-Z0-9]+", "_", self.name.upper()).strip("_") or "ROLE")[:24]
            code, n = base, 2
            while code in roles.ROLES or CustomRole.objects.filter(code=code).exists():
                code, n = f"{base[:26]}_{n}", n + 1
            self.code = code
        self.capabilities = sorted(set(self.capabilities) - roles.NOT_GRANTABLE)
        super().save(*args, **kwargs)
        roles.reset_custom_roles()

    def delete(self, *args, **kwargs):
        out = super().delete(*args, **kwargs)
        roles.reset_custom_roles()
        return out

    @property
    def users(self):
        return User.objects.filter(role=self.code)
