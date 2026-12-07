"""Department-specific registers for Administration (HR), Social Services,
Technical Services and Internal Audit."""
import builtins

from django.conf import settings
from django.db import models

from core.geo import validate_gps, validate_route
from django.utils import timezone

from core.validators import validate_document
from core.models import Department, SequenceCounter, SyncModel


class LeaveRequest(SyncModel):
    class LeaveType(models.TextChoices):
        ANNUAL = "ANNUAL", "Annual / vacation"
        SICK = "SICK", "Sick"
        MATERNITY = "MATERNITY", "Maternity"
        COMPASSIONATE = "COMPASS", "Compassionate"
        STUDY = "STUDY", "Study"
        UNPAID = "UNPAID", "Unpaid"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="leave_requests")
    leave_type = models.CharField(max_length=10, choices=LeaveType.choices, default=LeaveType.ANNUAL)
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    stage = models.CharField(max_length=6, blank=True, choices=[("HOD", "Head of Department"), ("HR", "HR & Administration"),
                                                                 ("CEO", "Chief Executive Officer")],
                             help_text="Who the application is waiting for")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_comment = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"{self.employee} {self.get_leave_type_display()} {self.start_date} - {self.end_date}"

    def save(self, *args, **kwargs):
        if self._state.adding:
            from django.core.exceptions import ValidationError

            if self.end_date < self.start_date:
                raise ValidationError("End date is before the start date.")
            clash = LeaveRequest.objects.alive().filter(employee_id=self.employee_id, status__in=[self.Status.PENDING, self.Status.APPROVED],
                                                       start_date__lte=self.end_date, end_date__gte=self.start_date)
            if clash.exists():
                raise ValidationError("You already have leave applied for or approved on some of these days.")
            if self.leave_type == self.LeaveType.ANNUAL:
                from payroll.services import leave_balance

                left = leave_balance(self.employee, self.start_date.year)["left"]
                if self.days > left:
                    raise ValidationError(f"Not enough annual leave: you asked for {self.days} working day(s) but have {left} left this year.")
        super().save(*args, **kwargs)

    @property
    def days(self):
        from core.sla import is_working_day

        n, d = 0, self.start_date
        while d <= self.end_date:
            n += 1 if is_working_day(d) else 0
            d += timezone.timedelta(days=1)
        return n


class StandApplication(SyncModel):
    """Housing development / stand allocation (Social Services)."""

    class StandType(models.TextChoices):
        RESIDENTIAL = "RES", "Residential"
        COMMERCIAL = "COM", "Commercial"
        INSTITUTIONAL = "INST", "Institutional / church / school"
        INDUSTRIAL = "IND", "Industrial"

    class Status(models.TextChoices):
        FEE_DUE = "FEE_DUE", "Not submitted – pay the waiting-list fee"
        RECEIVED = "RECEIVED", "On the waiting list"
        SHORTLISTED = "SHORTLISTED", "Shortlisted"
        APPROVED = "APPROVED", "Approved – pay for the stand"
        ALLOCATED = "ALLOCATED", "Stand allocated"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    applicant = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="stand_applications")
    applicant_name = models.CharField(max_length=200)
    national_id = models.CharField("National ID", max_length=30)
    phone = models.CharField(max_length=30, blank=True)
    stand_type = models.CharField(max_length=4, choices=StandType.choices, default=StandType.RESIDENTIAL)
    preferred_location = models.CharField(max_length=200)
    area = models.ForeignKey("finance.TradingArea", null=True, blank=True, on_delete=models.SET_NULL, related_name="stand_applications",
                             help_text="Business centre with stands available that the applicant chose")
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RECEIVED, db_index=True)
    allocated_stand = models.CharField(max_length=60, blank=True)
    allocated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    allocated_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    account = models.ForeignKey("finance.ClientAccount", null=True, blank=True, on_delete=models.SET_NULL, related_name="stand_applications")
    fee_bill = models.ForeignKey("finance.Bill", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 help_text="Application / waiting-list fee")
    deposit_bill = models.ForeignKey("finance.Bill", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                     help_text="Deposit billed when a stand is allocated")
    joined_waiting_list_at = models.DateTimeField(null=True, blank=True)
    # Approval: the applicant gets an approval letter and pays for the stand; the stand number is issued once
    # ``issue_percent`` of the price is paid (the rest is paid off afterwards).
    issue_percent = models.PositiveSmallIntegerField("Percentage to pay before a stand is allocated", null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    letter_number = models.CharField("Approval letter number", max_length=30, blank=True)
    pay_by = models.DateField("Pay the required amount by", null=True, blank=True)

    def __str__(self):
        return f"{self.reference} {self.applicant_name} ({self.get_stand_type_display()})"

    @property
    def waiting_position(self):
        """Place in the queue for this type of stand (first come, first served from the day the fee was paid)."""
        if self.status not in (self.Status.RECEIVED, self.Status.SHORTLISTED) or not self.joined_waiting_list_at:
            return None
        return StandApplication.objects.alive().filter(stand_type=self.stand_type, status__in=[self.Status.RECEIVED, self.Status.SHORTLISTED],
                                                      joined_waiting_list_at__lt=self.joined_waiting_list_at).count() + 1

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("STA", 5)
        super().save(*args, **kwargs)


class Project(SyncModel):
    """Capital / infrastructure projects (roads, boreholes, schools, clinics, lighting)."""

    class Category(models.TextChoices):
        ROADS = "ROADS", "Roads construction / rehabilitation"
        WATER = "WATER", "Water supply / boreholes"
        BUILDINGS = "BUILDINGS", "Schools & clinics development"
        LIGHTING = "LIGHTING", "Public lighting"
        HOUSING = "HOUSING", "Housing development / servicing"
        ENVIRONMENT = "ENV", "Environment / land reclamation"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        PROCUREMENT = "PROCUREMENT", "Procurement"
        ONGOING = "ONGOING", "Ongoing"
        COMPLETED = "COMPLETED", "Completed"
        SUSPENDED = "SUSPENDED", "Suspended"

    code = models.CharField(max_length=30, unique=True, editable=False)
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=10, choices=Category.choices)
    department = models.CharField(max_length=10, choices=Department.choices, default=Department.TECHNICAL_SERVICES)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    location = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    budget = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    budget_line = models.ForeignKey("finance.BudgetLine", null=True, blank=True, on_delete=models.SET_NULL, related_name="projects")
    funder = models.CharField(max_length=120, blank=True, help_text="e.g. Council, ZINARA, Devolution funds, Partner")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    progress = models.PositiveSmallIntegerField(default=0, help_text="Percent complete")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PLANNED)
    manager = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="projects")

    class Meta:
        ordering = ["status", "name"]

    def __str__(self):
        return f"{self.code} {self.name}"

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = SequenceCounter.next("PRJ", 4)
        super().save(*args, **kwargs)


class AuditFinding(SyncModel):
    """Internal Audit: risk management, compliance audits, systems reviews,
    performance audits."""

    class AuditType(models.TextChoices):
        COMPLIANCE = "COMPLIANCE", "Compliance audit"
        RISK = "RISK", "Risk management review"
        SYSTEMS = "SYSTEMS", "Systems review"
        PERFORMANCE = "PERFORMANCE", "Performance audit"
        CASH = "CASH", "Cash / revenue audit"

    class Risk(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        CRITICAL = "CRITICAL", "Critical"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open - awaiting management response"
        RESPONDED = "RESPONDED", "Management responded"
        IMPLEMENTING = "IMPLEMENTING", "Being implemented"
        CLOSED = "CLOSED", "Closed / verified"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    audit_type = models.CharField(max_length=12, choices=AuditType.choices)
    department = models.CharField(max_length=10, choices=Department.choices)
    title = models.CharField(max_length=200)
    finding = models.TextField()
    risk_rating = models.CharField(max_length=8, choices=Risk.choices, default=Risk.MEDIUM)
    recommendation = models.TextField()
    management_response = models.TextField(blank=True)
    responded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    implementation_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    auditor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="audit_findings")

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("AUD", 4)
        super().save(*args, **kwargs)


# =====================================================================
# Assets & infrastructure (Finance: asset management; WASH: boreholes &
# public ablutions; Technical: roads, bridges, public lighting)
# =====================================================================
class Asset(SyncModel):
    class Category(models.TextChoices):
        VEHICLE = "VEHICLE", "Motor vehicle"
        PLANT = "PLANT", "Plant & earth-moving equipment"
        EQUIPMENT = "EQUIP", "Tools & equipment"
        ICT = "ICT", "ICT equipment"
        FURNITURE = "FURN", "Furniture & fittings"
        BUILDING = "BUILDING", "Building"
        LAND = "LAND", "Land"
        BOREHOLE = "BOREHOLE", "Borehole"
        WATER_SCHEME = "WATER", "Piped water scheme"
        ABLUTION = "ABLUTION", "Public ablution block"
        STREET_LIGHT = "LIGHT", "Street / high-mast light"
        ROAD = "ROAD", "Road"
        BRIDGE = "BRIDGE", "Bridge / culvert"
        OTHER = "OTHER", "Other"

    class Condition(models.TextChoices):
        GOOD = "GOOD", "Good / working"
        FAIR = "FAIR", "Fair"
        POOR = "POOR", "Poor – needs repair"
        BROKEN = "BROKEN", "Broken down / not working"

    class Status(models.TextChoices):
        IN_USE = "IN_USE", "In use"
        UNDER_REPAIR = "REPAIR", "Under repair"
        IDLE = "IDLE", "Idle / in store"
        DISPOSED = "DISPOSED", "Disposed"

    asset_number = models.CharField(max_length=30, unique=True, editable=False)
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=10, choices=Category.choices)
    department = models.CharField(max_length=10, choices=Department.choices)
    serial_number = models.CharField("Serial / registration no.", max_length=80, blank=True)
    location = models.CharField(max_length=200, blank=True)
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    acquisition_date = models.DateField(null=True, blank=True)
    cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    useful_life_years = models.PositiveSmallIntegerField(default=10)
    custodian = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assets")
    next_service_due = models.DateField(null=True, blank=True)
    condition = models.CharField(max_length=6, choices=Condition.choices, default=Condition.GOOD)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.IN_USE, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["category", "name"]

    def __str__(self):
        return f"{self.asset_number} {self.name}"

    def save(self, *args, **kwargs):
        if not self.asset_number:
            self.asset_number = SequenceCounter.next("AST", 5)
        super().save(*args, **kwargs)

    def book_value(self):
        """Straight-line depreciation."""
        from decimal import Decimal

        if not self.acquisition_date or not self.useful_life_years:
            return self.cost
        years = (timezone.localdate() - self.acquisition_date).days / 365.25
        remaining = max(0.0, 1 - years / self.useful_life_years)
        return (self.cost * Decimal(str(remaining))).quantize(Decimal("0.01"))


class AssetMaintenance(SyncModel):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="maintenance")
    date = models.DateField(default=timezone.localdate)
    work_done = models.TextField()
    cost = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    performed_by = models.CharField(max_length=200, blank=True)
    condition_after = models.CharField(max_length=6, choices=Asset.Condition.choices, default=Asset.Condition.GOOD)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.asset} {self.date}"


# =====================================================================
# Social Services: Public Safety (disaster risk), Natural Resources
# (fire, human-wildlife conflict), community programmes & campaigns
# =====================================================================
class Incident(SyncModel):
    class IncidentType(models.TextChoices):
        FIRE = "FIRE", "Veld / structure fire"
        FLOOD = "FLOOD", "Flood"
        STORM = "STORM", "Storm / cyclone"
        DROUGHT = "DROUGHT", "Drought"
        HWC = "HWC", "Human-wildlife conflict"
        DISEASE = "DISEASE", "Disease outbreak"
        ACCIDENT = "ACCIDENT", "Accident"
        COLLAPSE = "COLLAPSE", "Structure collapse"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        REPORTED = "REPORTED", "Reported"
        RESPONDING = "RESPONDING", "Response under way"
        CONTAINED = "CONTAINED", "Contained – recovery"
        CLOSED = "CLOSED", "Closed (HOD signed off)"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    incident_type = models.CharField(max_length=10, choices=IncidentType.choices)
    title = models.CharField(max_length=200)
    description = models.TextField()
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    location = models.CharField(max_length=200)
    occurred_at = models.DateTimeField(default=timezone.now)
    households_affected = models.PositiveIntegerField(default=0)
    people_injured = models.PositiveIntegerField(default=0)
    deaths = models.PositiveIntegerField(default=0)
    livestock_lost = models.PositiveIntegerField(default=0)
    crops_hectares = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    response = models.TextField(blank=True, help_text="Actions taken, relief distributed, agencies involved")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.REPORTED, db_index=True)
    reported_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    lead_officer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-occurred_at"]

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("INC", 5)
        super().save(*args, **kwargs)


class CommunityActivity(SyncModel):
    """Programmes delivered in the community: hygiene promotion, environmental
    campaigns, public-safety awareness, emergency drills, community services,
    stakeholder consultations (WDCs, village assemblies)."""

    class ActivityType(models.TextChoices):
        HYGIENE = "HYGIENE", "Hygiene promotion (WASH)"
        HEALTH = "HEALTH", "Public health programme"
        ENVIRONMENT = "ENV", "Environmental campaign"
        CONSERVATION = "CONSERVE", "Natural resource conservation"
        RECLAMATION = "RECLAIM", "Land reclamation"
        FIRE = "FIRE", "Fire management / fireguards"
        SAFETY = "SAFETY", "Public safety awareness"
        PREPAREDNESS = "PREPARE", "Emergency preparedness / drill"
        SECURITY = "SECURITY", "Community security programme"
        COMMUNITY = "COMMUNITY", "Community services"
        CONSULTATION = "CONSULT", "Community consultation / WDC / village assembly"
        TRAINING = "TRAINING", "Staff / stakeholder training"

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        DONE = "DONE", "Held – report submitted"
        VERIFIED = "VERIFIED", "Verified by Head of Department"
        CANCELLED = "CANCELLED", "Cancelled"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    activity_type = models.CharField(max_length=10, choices=ActivityType.choices)
    title = models.CharField(max_length=200)
    department = models.CharField(max_length=10, choices=Department.choices, default=Department.SOCIAL_SERVICES)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    venue = models.CharField(max_length=200, blank=True)
    date = models.DateField(default=timezone.localdate)
    participants = models.PositiveIntegerField(default=0)
    report = models.TextField(blank=True, help_text="Outcome, issues raised, follow-up actions")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLANNED, db_index=True)
    officer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="activities")
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date"]
        verbose_name_plural = "community activities"

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("ACT", 5)
        super().save(*args, **kwargs)


# =====================================================================
# Technical Services: development control (building plans)
# =====================================================================
class PlanFile(SyncModel):
    """One of the files sent with a building plan (drawings, site plan, title deeds, photos …)."""

    plan = models.ForeignKey("BuildingPlan", on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to="plans/%Y/")
    name = models.CharField(max_length=200)
    size = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return self.name


class BuildingPlan(SyncModel):
    class DevType(models.TextChoices):
        RESIDENTIAL = "RES", "Residential house"
        COMMERCIAL = "COM", "Commercial / shop"
        INDUSTRIAL = "IND", "Industrial"
        INSTITUTIONAL = "INST", "Institutional (school, clinic, church)"
        ALTERATION = "ALT", "Alteration / extension"
        CHANGE_OF_USE = "COU", "Change of use / subdivision"

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted – awaiting fee & review"
        UNDER_REVIEW = "REVIEW", "Under technical review"
        RECOMMENDED = "RECOMMEND", "Recommended – awaiting Engineer"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected / returned for corrections"
        CONSTRUCTION = "BUILDING", "Construction – inspections"
        COMPLETED = "COMPLETED", "Completion certificate issued"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    applicant = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="building_plans")
    applicant_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=30, blank=True)
    stand_number = models.CharField(max_length=40)
    location = models.CharField(max_length=200)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    development_type = models.CharField(max_length=4, choices=DevType.choices)
    description = models.TextField()
    floor_area = models.DecimalField("Floor area (m²)", max_digits=10, decimal_places=2, default=0)
    fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    bill = models.ForeignKey("finance.Bill", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    drawing = models.FileField(upload_to="plans/%Y/", blank=True, help_text="The building plan (PDF or photos of the drawings)")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED, db_index=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    review_notes = models.TextField(blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decision_notes = models.TextField(blank=True)
    inspection_log = models.TextField(blank=True)
    due_at = models.DateTimeField(null=True, blank=True, help_text="Charter: process applications within 30 working days")

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} {self.applicant_name} – stand {self.stand_number}"

    def save(self, *args, **kwargs):
        from core.sla import due_from_standard

        if not self.reference:
            self.reference = SequenceCounter.next("BP", 5)
        if self._state.adding and not self.due_at:
            self.due_at = due_from_standard("process-applications")
        super().save(*args, **kwargs)


# =====================================================================
# Internal Audit: risk management
# =====================================================================
class Risk(SyncModel):
    class Category(models.TextChoices):
        FINANCIAL = "FIN", "Financial"
        FRAUD = "FRAUD", "Fraud & corruption"
        OPERATIONAL = "OPS", "Operational / service delivery"
        COMPLIANCE = "COMPLY", "Legal & compliance"
        STRATEGIC = "STRAT", "Strategic"
        ICT = "ICT", "ICT & data"
        HEALTH_SAFETY = "OHS", "Health, safety & environment"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        MITIGATING = "MITIGATING", "Mitigation in progress"
        CLOSED = "CLOSED", "Closed / accepted"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    department = models.CharField(max_length=10, choices=Department.choices)
    title = models.CharField(max_length=200)
    description = models.TextField()
    category = models.CharField(max_length=6, choices=Category.choices)
    likelihood = models.PositiveSmallIntegerField(default=3, help_text="1 (rare) – 5 (almost certain)")
    impact = models.PositiveSmallIntegerField(default=3, help_text="1 (minor) – 5 (catastrophic)")
    existing_controls = models.TextField(blank=True)
    mitigation = models.TextField(blank=True, help_text="Planned actions")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="risks")
    review_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)

    class Meta:
        ordering = ["status", "-likelihood", "-impact"]

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("RSK", 4)
        super().save(*args, **kwargs)

    @property
    def score(self):
        return self.likelihood * self.impact

    @property
    def rating(self):
        s = self.score
        return "CRITICAL" if s >= 20 else "HIGH" if s >= 12 else "MEDIUM" if s >= 6 else "LOW"


# =====================================================================
# Administration: council secretariat, ICT services, policy development
# =====================================================================
class CouncilMeeting(SyncModel):
    class MeetingType(models.TextChoices):
        FULL_COUNCIL = "FULL", "Full council"
        FINANCE = "FIN", "Finance & General Purposes committee"
        HEALTH = "HEALTH", "Health, Housing & Social Services committee"
        WORKS = "WORKS", "Roads & Works committee"
        AUDIT = "AUDIT", "Audit committee"
        HR = "HR", "Human Resources committee"
        NATURAL = "NATRES", "Natural Resources committee"
        MANAGEMENT = "MGMT", "Management meeting"
        WDC = "WDC", "Ward Development Committee"

    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        HELD = "HELD", "Held – minutes recorded"
        CANCELLED = "CANCELLED", "Cancelled"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    meeting_type = models.CharField(max_length=6, choices=MeetingType.choices)
    title = models.CharField(max_length=200)
    date = models.DateTimeField()
    venue = models.CharField(max_length=200, default="Council Chamber, Chipinge")
    agenda = models.TextField(blank=True)
    minutes = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SCHEDULED)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("MTG", 4)
        super().save(*args, **kwargs)


class Resolution(SyncModel):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Not started"
        IN_PROGRESS = "IN_PROGRESS", "Being implemented"
        IMPLEMENTED = "DONE", "Implemented"
        RESCINDED = "RESCINDED", "Rescinded"

    number = models.CharField(max_length=30, unique=True, editable=False)
    meeting = models.ForeignKey(CouncilMeeting, on_delete=models.CASCADE, related_name="resolutions")
    text = models.TextField()
    department = models.CharField(max_length=10, choices=Department.choices)
    responsible = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="resolutions")
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=11, choices=Status.choices, default=Status.PENDING, db_index=True)
    progress_note = models.TextField(blank=True)

    class Meta:
        ordering = ["status", "due_date"]

    def __str__(self):
        return f"{self.number} {self.text[:60]}"

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = SequenceCounter.next("RES", 4)
        super().save(*args, **kwargs)


class ICTTicket(SyncModel):
    class Category(models.TextChoices):
        HARDWARE = "HW", "Computer / hardware"
        SOFTWARE = "SW", "Software / system"
        NETWORK = "NET", "Network / internet"
        ACCOUNT = "ACCT", "User account / password"
        PRINTER = "PRINT", "Printer / scanner"
        PHONE = "PHONE", "Telephone / mobile app"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        IN_PROGRESS = "IN_PROGRESS", "Being attended"
        RESOLVED = "RESOLVED", "Resolved"
        CLOSED = "CLOSED", "Closed"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    raised_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="ict_tickets")
    department = models.CharField(max_length=10, choices=Department.choices)
    category = models.CharField(max_length=5, choices=Category.choices)
    subject = models.CharField(max_length=200)
    description = models.TextField()
    priority = models.CharField(max_length=6, choices=[("LOW", "Low"), ("NORMAL", "Normal"), ("HIGH", "High"), ("URGENT", "Urgent")], default="NORMAL")
    status = models.CharField(max_length=11, choices=Status.choices, default=Status.OPEN, db_index=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    asset = models.ForeignKey(Asset, null=True, blank=True, on_delete=models.SET_NULL, related_name="tickets")
    resolution = models.TextField(blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["status", "-created_at"]

    def __str__(self):
        return f"{self.reference} {self.subject}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("ICT", 5)
        super().save(*args, **kwargs)


class Policy(SyncModel):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        CONSULTATION = "CONSULT", "Stakeholder consultation"
        COUNCIL = "COUNCIL", "Awaiting council adoption"
        ADOPTED = "ADOPTED", "Adopted / in force"
        RETIRED = "RETIRED", "Retired"

    title = models.CharField(max_length=200)
    kind = models.CharField(max_length=10, choices=[("POLICY", "Policy"), ("BYLAW", "By-law"), ("PROCEDURE", "Procedure / manual"),
                                                    ("STRATEGY", "Strategic plan")], default="POLICY")
    department = models.CharField(max_length=10, choices=Department.choices)
    version = models.CharField(max_length=20, default="1.0")
    summary = models.TextField(blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.DRAFT)
    adopted_on = models.DateField(null=True, blank=True)
    review_date = models.DateField(null=True, blank=True)
    document = models.FileField(upload_to="policies/", blank=True, validators=[validate_document])

    class Meta:
        ordering = ["department", "title"]
        verbose_name_plural = "policies"

    def __str__(self):
        return f"{self.title} v{self.version}"


# ================================================== Technical Services (charter: roads, lighting, engineering)
class Road(SyncModel):
    """Road network register: roads construction / rehabilitation and maintenance."""

    class Surface(models.TextChoices):
        TAR = "TAR", "Tarred / bitumen"
        GRAVEL = "GRAVEL", "Gravel"
        EARTH = "EARTH", "Earth / track"
        CONCRETE = "CONCRETE", "Concrete strip"

    class Condition(models.TextChoices):
        GOOD = "GOOD", "Good"
        FAIR = "FAIR", "Fair"
        POOR = "POOR", "Poor – needs rehabilitation"
        IMPASSABLE = "IMPASSABLE", "Impassable"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    name = models.CharField(max_length=150, help_text="e.g. Checheche – Chibuwe road")
    road_number = models.CharField(max_length=30, blank=True, help_text="District road number")
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    start_point = models.CharField("Starts at", max_length=120, help_text="Place name, e.g. Checheche business centre")
    start_gps = models.CharField("Start GPS", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    end_point = models.CharField("Ends at", max_length=120, help_text="Place name, e.g. Chibuwe clinic")
    end_gps = models.CharField("End GPS", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    route = models.TextField("Route points", blank=True, validators=[validate_route],
                             help_text="GPS points along the road between the start and the end, one per line (latitude, longitude), in order of travel.")
    # midpoint of the line, kept for map pins and lists that show one position
    gps = models.CharField("GPS position", max_length=60, blank=True, editable=False)
    length_km = models.DecimalField("Length (km)", max_digits=8, decimal_places=2, null=True, blank=True,
                                    help_text="Measured from the GPS line when left blank.")
    surface = models.CharField(max_length=10, choices=Surface.choices, default=Surface.GRAVEL)
    condition = models.CharField(max_length=10, choices=Condition.choices, default=Condition.FAIR, db_index=True)
    last_graded = models.DateField(null=True, blank=True, help_text="Last grading / maintenance")
    bridges_culverts = models.PositiveSmallIntegerField("Bridges / culverts", default=0)
    notes = models.TextField(blank=True, help_text="Potholes, washaways, drainage problems …")

    class Meta:
        ordering = ["ward", "name"]

    def __str__(self):
        return f"{self.reference} {self.name}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if bool(self.start_gps) != bool(self.end_gps):
            raise ValidationError({"end_gps" if self.start_gps else "start_gps": "Give the GPS position of both ends of the road."})
        if self.length_km in (None, "") and len(self.path()) < 2:
            raise ValidationError({"length_km": "Enter the length, or the GPS positions of both ends to measure it."})

    def path(self):
        """The road as a line: [(lat, lng), …] from the start, through the route points, to the end."""
        from core.geo import parse_gps, parse_route

        pts = [parse_gps(self.start_gps)] + parse_route(self.route) + [parse_gps(self.end_gps)]
        return [p for p in pts if p]

    def measured_km(self):
        from core.geo import line_km

        pts = self.path()
        return round(line_km(pts), 2) if len(pts) > 1 else None

    def save(self, *args, **kwargs):
        from core.geo import fmt, midpoint

        if not self.reference:
            self.reference = SequenceCounter.next("RD", 4)
        pts = self.path()
        self.gps = fmt(*midpoint(pts)) if pts else ""
        if self.length_km in (None, "") and len(pts) > 1:
            self.length_km = self.measured_km()
        super().save(*args, **kwargs)


class PublicLight(SyncModel):
    """Public lighting: street lights and high-mast lights."""

    class LightType(models.TextChoices):
        STREET = "STREET", "Street light"
        HIGHMAST = "HIGHMAST", "High-mast light"
        SOLAR = "SOLAR", "Solar street light"
        FLOOD = "FLOOD", "Flood light"

    class Status(models.TextChoices):
        WORKING = "WORKING", "Working"
        FAULTY = "FAULTY", "Faulty / not lighting"
        VANDALISED = "VANDAL", "Vandalised / stolen parts"
        REPAIR = "REPAIR", "Under repair"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    light_type = models.CharField(max_length=10, choices=LightType.choices, default=LightType.STREET)
    location = models.CharField(max_length=200, help_text="Street / growth point / landmark")
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    pole_number = models.CharField(max_length=30, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WORKING, db_index=True)
    last_checked = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["ward", "location"]

    def __str__(self):
        return f"{self.reference} {self.get_light_type_display()} – {self.location}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("PL", 4)
        super().save(*args, **kwargs)


class WorkOrder(SyncModel):
    """Engineering services job card: road maintenance, lighting repairs, council buildings, plant."""

    class Kind(models.TextChoices):
        ROAD = "ROAD", "Road maintenance / grading / patching"
        DRAINAGE = "DRAIN", "Drainage / culverts"
        LIGHTING = "LIGHT", "Public lighting repair"
        BUILDING = "BUILDING", "Council building maintenance"
        PLANT = "PLANT", "Plant & vehicle repair"
        WATER = "WATER", "Water / borehole repair"
        OTHER = "OTHER", "Other engineering work"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        DONE = "DONE", "Work done – awaiting sign-off"
        CLOSED = "CLOSED", "Signed off"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.ROAD)
    title = models.CharField(max_length=200)
    location = models.CharField(max_length=200)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    road = models.ForeignKey(Road, null=True, blank=True, on_delete=models.SET_NULL, related_name="work_orders")
    light = models.ForeignKey(PublicLight, null=True, blank=True, on_delete=models.SET_NULL, related_name="work_orders")
    description = models.TextField(blank=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="work_orders")
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN, db_index=True)
    materials = models.TextField(blank=True, help_text="Materials used")
    labour_days = models.DecimalField(max_digits=6, decimal_places=1, default=0)
    cost = models.DecimalField(max_digits=14, decimal_places=2, default=0, help_text="USD")
    completion_notes = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    signed_off_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["status", "due_date", "-created_at"]

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("WO", 5)
        super().save(*args, **kwargs)


# ================================================== Administration (charter: records management)
class RecordFile(SyncModel):
    """Registry: council files and records – where they are, who has them, how long to keep them."""

    class Status(models.TextChoices):
        IN_REGISTRY = "IN", "In the registry"
        ON_LOAN = "LOAN", "Out on loan"
        ARCHIVED = "ARCHIVED", "Archived"
        DISPOSED = "DISPOSED", "Disposed (retention ended)"

    file_number = models.CharField(max_length=40, unique=True)
    title = models.CharField(max_length=200)
    department = models.CharField(max_length=10, choices=Department.choices)
    category = models.CharField(max_length=60, blank=True, help_text="e.g. Personnel, Stands, Contracts, Council minutes")
    location = models.CharField(max_length=100, help_text="Cabinet / shelf / box")
    confidential = models.BooleanField(default=False)
    opened_on = models.DateField(default=timezone.localdate)
    retain_until = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.IN_REGISTRY, db_index=True)
    borrowed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    borrowed_at = models.DateTimeField(null=True, blank=True)
    due_back = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["file_number"]

    def __str__(self):
        return f"{self.file_number} {self.title}"


# ================================================== Administration – land & assets, community liaison
class LandParcel(SyncModel):
    """Council land bank: parcels, their use and status (Land & Asset Management Officer)."""

    class Use(models.TextChoices):
        RESIDENTIAL = "RES", "Residential"
        COMMERCIAL = "COM", "Commercial"
        INDUSTRIAL = "IND", "Industrial"
        INSTITUTIONAL = "INST", "Institutional (school, clinic, church)"
        AGRICULTURAL = "AGR", "Agricultural"
        OPEN_SPACE = "OPEN", "Open space / recreation"
        MIXED = "MIXED", "Mixed use"

    class Status(models.TextChoices):
        VACANT = "VACANT", "Vacant – available"
        PLANNED = "PLANNED", "Planned / being surveyed"
        ALLOCATED = "ALLOCATED", "Allocated / sold"
        LEASED = "LEASED", "Leased"
        RESERVED = "RESERVED", "Reserved for council use"
        ENCROACHED = "ENCROACHED", "Encroached / disputed"

    parcel_number = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=150, help_text="e.g. Checheche extension phase 2")
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    location = models.CharField(max_length=200)
    hectares = models.DecimalField(max_digits=10, decimal_places=2)
    land_use = models.CharField(max_length=6, choices=Use.choices, default=Use.RESIDENTIAL)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.VACANT, db_index=True)
    survey_diagram = models.CharField(max_length=60, blank=True, help_text="Survey diagram / general plan number")
    title_deed = models.CharField(max_length=60, blank=True)
    valuation = models.DecimalField(max_digits=14, decimal_places=2, default=0, help_text="USD")
    stands_planned = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["ward", "parcel_number"]

    def __str__(self):
        return f"{self.parcel_number} {self.name}"


class Engagement(SyncModel):
    """Stakeholder engagement: WADCO / VIDCO meetings, village assemblies, consultations, councillor and partner meetings."""

    class Kind(models.TextChoices):
        WARD = "WARD", "Ward development committee (WADCO)"
        VILLAGE = "VILLAGE", "Village assembly / VIDCO"
        BUDGET = "BUDGET", "Budget consultation"
        TRADITIONAL = "TRAD", "Traditional leaders"
        PARTNER = "PARTNER", "Development partner / NGO"
        BUSINESS = "BUSINESS", "Business community"
        MEDIA = "MEDIA", "Media / public relations"

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        HELD = "HELD", "Held – report written"
        FOLLOW_UP = "FOLLOWUP", "Held – follow-up actions open"
        CANCELLED = "CANCELLED", "Cancelled"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    title = models.CharField(max_length=200)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.WARD)
    date = models.DateField(default=timezone.localdate)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    venue = models.CharField(max_length=150)
    attendance = models.PositiveIntegerField(default=0)
    issues_raised = models.TextField(blank=True)
    resolutions = models.TextField(blank=True, help_text="What was agreed and who will do it")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLANNED, db_index=True)
    officer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("ENG", 4)
        super().save(*args, **kwargs)


class PublicNotice(SyncModel):
    """Notices to residents – shown in the client app (water cuts, meetings, tenders, deadlines)."""

    class Category(models.TextChoices):
        GENERAL = "GENERAL", "General notice"
        MEETING = "MEETING", "Public meeting / consultation"
        WATER = "WATER", "Water / service interruption"
        DEADLINE = "DEADLINE", "Payment / licence deadline"
        TENDER = "TENDER", "Tender / vacancy"
        HEALTH = "HEALTH", "Health alert"
        EMERGENCY = "EMERGENCY", "Emergency / disaster"

    title = models.CharField(max_length=150)
    category = models.CharField(max_length=10, choices=Category.choices, default=Category.GENERAL)
    body = models.TextField()
    ward = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Blank = whole district")
    publish_from = models.DateField(default=timezone.localdate)
    expires_on = models.DateField(null=True, blank=True)
    is_published = models.BooleanField(default=True)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-publish_from", "-created_at"]

    def __str__(self):
        return self.title


# ================================================== Internal audit – annual audit plan
class AuditEngagement(SyncModel):
    class AuditType(models.TextChoices):
        FINANCIAL = "FIN", "Financial audit"
        COMPLIANCE = "COMP", "Compliance audit"
        PERFORMANCE = "PERF", "Performance / value for money"
        SYSTEMS = "SYS", "Systems / ICT review"
        SPECIAL = "SPECIAL", "Special investigation"
        STOCK = "STOCK", "Stores / asset verification"

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        FIELDWORK = "FIELDWORK", "Fieldwork"
        REPORTING = "REPORTING", "Draft report"
        DONE = "DONE", "Final report issued"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    title = models.CharField(max_length=200)
    audit_type = models.CharField(max_length=10, choices=AuditType.choices, default=AuditType.COMPLIANCE)
    department = models.CharField(max_length=10, choices=Department.choices)
    quarter = models.CharField(max_length=7, help_text="e.g. 2026-Q4")
    auditor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLANNED, db_index=True)
    scope = models.TextField(blank=True)
    conclusion = models.TextField(blank=True, help_text="Overall opinion / key findings")

    class Meta:
        ordering = ["quarter", "department"]

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("AUD", 4)
        super().save(*args, **kwargs)



class AvailableStand(SyncModel):
    """A surveyed stand the council can allocate (Growth Point Manager's register). Residents applying for a stand choose an
    area that still has stands available; when an application is approved a stand is reserved for it and sold once paid."""

    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        RESERVED = "RESERVED", "Reserved – waiting for payment"
        SOLD = "SOLD", "Sold / allocated"

    stand_number = models.CharField(max_length=40)
    area = models.ForeignKey("finance.TradingArea", on_delete=models.PROTECT, related_name="available_stands")
    stand_type = models.CharField(max_length=4, choices=StandApplication.StandType.choices, default=StandApplication.StandType.RESIDENTIAL)
    size_sqm = models.DecimalField("Size (m²)", max_digits=10, decimal_places=2, null=True, blank=True)
    price = models.DecimalField(max_digits=14, decimal_places=2, default=0, help_text="Selling price (USD)")
    monthly_rates = models.DecimalField("Monthly rates once allocated (USD)", max_digits=14, decimal_places=2, default=0,
                                        help_text="Commercial, industrial and institutional stands – billed every six months. "
                                                  "Residential stands pay the standard annual levy.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.AVAILABLE, db_index=True)
    application = models.ForeignKey(StandApplication, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["area__name", "stand_number"]
        unique_together = [("area", "stand_number")]

    def __str__(self):
        return f"Stand {self.stand_number}, {self.area}"

    def clean(self):
        """A stand sold through an application keeps its number, centre and status: changing them here would let it be sold twice."""
        from django.core.exceptions import ValidationError

        if not self.pk:
            if self.status != self.Status.AVAILABLE:
                raise ValidationError({"status": "New stands are added as available – they are allocated through stand applications."})
            return
        old = type(self).objects.filter(pk=self.pk).first()
        if old is None:
            return
        if old.application_id and old.status == self.Status.SOLD:
            if (self.status, self.stand_number, self.area_id) != (old.status, old.stand_number, old.area_id):
                raise ValidationError("This stand has been allocated to an applicant – its number, centre and status cannot be changed here.")
        elif self.status == self.Status.RESERVED and old.status != self.Status.RESERVED:
            raise ValidationError({"status": "Stands are reserved only through an approved stand application."})


class StandLayout(SyncModel):
    """A layout plan for new stands at a business centre (Growth Point Manager). It follows the plan from the idea through the
    land survey, pegging on the ground and approval by the Department of Spatial Planning, until its stands are entered in the
    register of stands available for allocation."""

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        SUBMITTED = "SUBMITTED", "Submitted for approval"
        APPROVED = "APPROVED", "Layout approved"
        SURVEYED = "SURVEYED", "Surveyed"
        PEGGED = "PEGGED", "Pegged"
        SERVICED = "SERVICED", "Serviced"
        ALLOCATING = "ALLOCATING", "Open for allocation"
        CLOSED = "CLOSED", "Fully allocated"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    name = models.CharField("Layout name", max_length=120)
    area = models.ForeignKey("finance.TradingArea", on_delete=models.PROTECT, related_name="stand_layouts", verbose_name="Business centre")
    plan_number = models.CharField("Layout plan number", max_length=40, blank=True)
    stand_type = models.CharField("Type of stands", max_length=4, choices=StandApplication.StandType.choices,
                                  default=StandApplication.StandType.RESIDENTIAL)
    stands_planned = models.PositiveIntegerField("Number of stands", default=0)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PLANNED, db_index=True)
    surveyor = models.CharField("Land surveyor", max_length=120, blank=True)
    submitted_on = models.DateField("Submitted for approval on", null=True, blank=True)
    approved_on = models.DateField("Layout approved on", null=True, blank=True)
    surveyed_on = models.DateField("Survey completed on", null=True, blank=True)
    survey_cost = models.DecimalField("Survey cost (USD)", max_digits=14, decimal_places=2, null=True, blank=True)
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} {self.name}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("LP", 4)
        super().save(*args, **kwargs)


class DevelopmentInspection(SyncModel):
    """A site visit to an allocated stand to check that the owner is developing it within the period in the agreement of sale.
    Stands left undeveloped get a warning, then a final notice, then a recommendation to repossess and re-allocate."""

    class Stage(models.TextChoices):
        VACANT = "VACANT", "Vacant – no development"
        CLEARED = "CLEARED", "Site cleared / materials on site"
        FOUNDATION = "FOUNDATION", "Foundation"
        WALLS = "WALLS", "Walls (window level to wall plate)"
        ROOF = "ROOF", "Roofed"
        COMPLETE = "COMPLETE", "Complete"
        OCCUPIED = "OCCUPIED", "Occupied / trading"

    class Action(models.TextChoices):
        COMPLIANT = "COMPLIANT", "Compliant"
        WARNING = "WARNING", "Warning letter"
        FINAL = "FINAL", "Final notice"
        REPOSSESS = "REPOSSESS", "Repossession recommended"
        STOP = "STOP", "Stop order – no approved plan"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    area = models.ForeignKey("finance.TradingArea", on_delete=models.PROTECT, related_name="development_inspections",
                             verbose_name="Business centre")
    stand_number = models.CharField(max_length=40)
    owner_name = models.CharField("Stand owner", max_length=120)
    owner_phone = models.CharField("Owner phone", max_length=30, blank=True)
    date = models.DateField("Inspection date")
    stage = models.CharField("Building stage", max_length=12, choices=Stage.choices, default=Stage.VACANT)
    plan_approved = models.BooleanField("Building plan approved", default=False)
    develop_by = models.DateField("Development deadline (agreement of sale)", null=True, blank=True)
    action = models.CharField("Finding / action", max_length=10, choices=Action.choices, default=Action.COMPLIANT, db_index=True)
    follow_up_date = models.DateField("Follow-up visit", null=True, blank=True)
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    notes = models.TextField(blank=True)
    inspector = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.reference} stand {self.stand_number}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("DI", 4)
        if not self.plan_approved and self.area_id and self.stand_number:
            # Technical Services' register of building plans says whether the owner has an approved plan for this stand
            self.plan_approved = BuildingPlan.objects.alive().filter(
                stand_number__iexact=self.stand_number.strip(), location__icontains=self.area.name.split(" ")[0],
                status__in=[BuildingPlan.Status.APPROVED, BuildingPlan.Status.CONSTRUCTION, BuildingPlan.Status.COMPLETED]).exists()
        super().save(*args, **kwargs)


# ======================================================= Administration – HR, fleet, procurement
class StaffRecord(SyncModel):
    """HR file for an employee: employment terms, key dates and next of kin (HR only)."""

    class EmploymentType(models.TextChoices):
        PERMANENT = "PERM", "Permanent"
        CONTRACT = "CONTRACT", "Fixed-term contract"
        TEMPORARY = "TEMP", "Temporary / casual"
        INTERN = "INTERN", "Intern / attachment"

    employee = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_record")
    employment_type = models.CharField(max_length=10, choices=EmploymentType.choices, default=EmploymentType.PERMANENT)
    date_joined = models.DateField(null=True, blank=True)
    probation_end = models.DateField(null=True, blank=True)
    contract_end = models.DateField(null=True, blank=True)
    grade = models.CharField(max_length=20, blank=True)
    qualifications = models.TextField(blank=True)
    next_of_kin_name = models.CharField(max_length=120, blank=True)
    next_of_kin_phone = models.CharField(max_length=30, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["employee__first_name"]

    def __str__(self):
        return f"{self.employee.get_full_name()} – {self.get_employment_type_display()}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.employment_type == self.EmploymentType.CONTRACT and not self.contract_end:
            raise ValidationError({"contract_end": "Enter the contract end date."})
        if self.contract_end and self.date_joined and self.contract_end < self.date_joined:
            raise ValidationError({"contract_end": "The contract cannot end before the date joined."})


class Vehicle(SyncModel):
    """Council fleet: vehicles, plant and motorcycles."""

    class Kind(models.TextChoices):
        LIGHT = "LIGHT", "Light vehicle"
        TRUCK = "TRUCK", "Truck"
        PLANT = "PLANT", "Plant / earth-moving"
        MOTORCYCLE = "MOTO", "Motorcycle"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "In service"
        REPAIR = "REPAIR", "Under repair"
        GROUNDED = "GROUNDED", "Grounded"
        DISPOSED = "DISPOSED", "Disposed"

    reg_number = models.CharField("Registration number", max_length=20, unique=True)
    make_model = models.CharField("Make & model", max_length=100)
    kind = models.CharField(max_length=6, choices=Kind.choices, default=Kind.LIGHT)
    department = models.CharField(max_length=10, choices=Department.choices)
    driver = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="vehicles")
    odometer = models.PositiveIntegerField("Odometer (km)", default=0)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    next_service_km = models.PositiveIntegerField("Next service (km)", null=True, blank=True)
    next_service_date = models.DateField(null=True, blank=True)
    licence_expiry = models.DateField("Vehicle licence expiry", null=True, blank=True)
    insurance_expiry = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["reg_number"]

    def __str__(self):
        return f"{self.reg_number} {self.make_model}"


class VehicleTrip(SyncModel):
    """Vehicle log book: every trip with odometer readings."""

    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="trips")
    driver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="trips")
    date = models.DateField(default=timezone.localdate)
    purpose = models.CharField(max_length=200)
    destination = models.CharField(max_length=200)
    odometer_out = models.PositiveIntegerField("Odometer out (km)")
    odometer_in = models.PositiveIntegerField("Odometer in (km)", null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.vehicle.reg_number} – {self.date:%d %b %Y} – {self.destination}"

    @property
    def distance(self):
        return (self.odometer_in - self.odometer_out) if self.odometer_in is not None else None

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.odometer_in is not None and self.odometer_in < self.odometer_out:
            raise ValidationError({"odometer_in": "Odometer in cannot be lower than odometer out."})
        if self.vehicle_id and self.odometer_out < self.vehicle.odometer and self._state.adding:
            raise ValidationError({"odometer_out": f"Odometer out is below the last recorded reading ({self.vehicle.odometer} km)."})

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        reading = max(self.odometer_out, self.odometer_in or 0)
        Vehicle.objects.filter(pk=self.vehicle_id, odometer__lt=reading).update(odometer=reading, updated_at=timezone.now())


class FuelIssue(SyncModel):
    """Fuel issued to a vehicle – litres, cost, odometer and the request it was paid from."""

    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="fuel")
    date = models.DateField(default=timezone.localdate)
    litres = models.DecimalField(max_digits=8, decimal_places=2)
    cost = models.DecimalField("Cost (USD)", max_digits=10, decimal_places=2, default=0)
    odometer = models.PositiveIntegerField("Odometer (km)")
    issued_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="fuel_received")
    receipt_number = models.CharField(max_length=40, blank=True)
    funds_request = models.ForeignKey("workflow.FundsRequest", null=True, blank=True, on_delete=models.SET_NULL, related_name="fuel_issues")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.vehicle.reg_number} – {self.date:%d %b %Y} – {self.litres:,.2f} litres"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.litres is not None and self.litres <= 0:
            raise ValidationError({"litres": "Enter the litres issued."})
        if self.vehicle_id and self.odometer < self.vehicle.odometer and self._state.adding:
            raise ValidationError({"odometer": f"Odometer is below the last recorded reading ({self.vehicle.odometer} km)."})

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        Vehicle.objects.filter(pk=self.vehicle_id, odometer__lt=self.odometer).update(odometer=self.odometer, updated_at=timezone.now())

    @property
    def km_per_litre(self):
        prev = FuelIssue.objects.filter(vehicle_id=self.vehicle_id, odometer__lt=self.odometer, is_deleted=False).order_by("-odometer").first()
        if prev is None or not self.litres:
            return None
        return round((self.odometer - prev.odometer) / float(self.litres), 1)


class SupplierQuotation(SyncModel):
    """Quotations obtained for a purchase; one is selected with a reason."""

    requisition = models.ForeignKey("finance.Requisition", null=True, blank=True, on_delete=models.CASCADE, related_name="quotations")
    funds_request = models.ForeignKey("workflow.FundsRequest", null=True, blank=True, on_delete=models.CASCADE, related_name="quotations")
    supplier = models.ForeignKey("finance.Supplier", null=True, blank=True, on_delete=models.PROTECT, related_name="quotations")
    supplier_name = models.CharField(max_length=150)
    quote_number = models.CharField(max_length=40, blank=True)
    amount = models.DecimalField("Amount (USD)", max_digits=14, decimal_places=2)
    delivery_days = models.PositiveSmallIntegerField(null=True, blank=True)
    selected = models.BooleanField(default=False)
    selection_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["amount"]

    def __str__(self):
        return f"{self.quote_number or 'Quotation'} – {self.supplier_name}, USD {self.amount:,.2f}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if bool(self.requisition_id) == bool(self.funds_request_id):
            raise ValidationError("Link the quotation to one requisition or one request for funds.")
        if self.selected and not self.selection_reason:
            raise ValidationError({"selection_reason": "Give the reason the supplier was selected."})
        if self.supplier_id and not self.supplier_name:
            self.supplier_name = self.supplier.name

    def save(self, *args, **kwargs):
        if self.supplier_id and not self.supplier_name:
            self.supplier_name = self.supplier.name
        super().save(*args, **kwargs)
        if self.selected:   # only one selected quotation per purchase
            others = SupplierQuotation.objects.filter(requisition_id=self.requisition_id, funds_request_id=self.funds_request_id, selected=True, is_deleted=False)
            others.exclude(pk=self.pk).update(selected=False, updated_at=timezone.now())


class Vacancy(SyncModel):
    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        CLOSED = "CLOSED", "Closed – shortlisting"
        FILLED = "FILLED", "Filled"
        CANCELLED = "CANCELLED", "Cancelled"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    title = models.CharField("Post", max_length=150)
    department = models.CharField(max_length=10, choices=Department.choices)
    grade = models.CharField(max_length=20, blank=True)
    positions = models.PositiveSmallIntegerField(default=1)
    advertised_on = models.DateField(default=timezone.localdate)
    closing_date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    requirements = models.TextField(blank=True)

    class Meta:
        ordering = ["-advertised_on"]

    def __str__(self):
        return f"{self.reference} {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("VAC", 4)
        super().save(*args, **kwargs)


class Applicant(SyncModel):
    class Status(models.TextChoices):
        APPLIED = "APPLIED", "Applied"
        SHORTLISTED = "SHORTLIST", "Shortlisted"
        INTERVIEWED = "INTERVIEW", "Interviewed"
        APPOINTED = "APPOINTED", "Appointed"
        UNSUCCESSFUL = "UNSUCCESS", "Unsuccessful"

    vacancy = models.ForeignKey(Vacancy, on_delete=models.CASCADE, related_name="applicants")
    full_name = models.CharField(max_length=150)
    national_id = models.CharField("National ID", max_length=30, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    qualifications = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.APPLIED, db_index=True)
    interview_date = models.DateField(null=True, blank=True)
    score = models.PositiveSmallIntegerField("Interview score (%)", null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["vacancy", "-score", "full_name"]

    def __str__(self):
        return f"{self.full_name} – {self.vacancy.title}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.score is not None and self.score > 100:
            raise ValidationError({"score": "The score is a percentage (0–100)."})
        if self.status == self.Status.APPOINTED and self.vacancy_id:
            taken = Applicant.objects.filter(vacancy_id=self.vacancy_id, status=self.Status.APPOINTED, is_deleted=False).exclude(pk=self.pk).count()
            if taken >= self.vacancy.positions:
                raise ValidationError({"status": "All positions for this vacancy are already filled."})


class StaffTraining(SyncModel):
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trainings")
    course = models.CharField(max_length=200)
    provider = models.CharField(max_length=150, blank=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    cost = models.DecimalField("Cost (USD)", max_digits=10, decimal_places=2, default=0)
    certificate_obtained = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-start_date"]

    def __str__(self):
        return f"{self.employee.get_full_name()} – {self.course}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "The end date cannot be before the start date."})


class DisciplinaryCase(SyncModel):
    """Confidential: disciplinary cases and grievances (HR and the CEO only)."""

    class Kind(models.TextChoices):
        MISCONDUCT = "MISCONDUCT", "Misconduct"
        ABSENTEEISM = "ABSENT", "Absenteeism / lateness"
        PERFORMANCE = "PERFORM", "Poor performance"
        GRIEVANCE = "GRIEVANCE", "Grievance raised by employee"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open – investigation"
        HEARING = "HEARING", "Hearing scheduled"
        CLOSED = "CLOSED", "Closed"

    class Outcome(models.TextChoices):
        PENDING = "PENDING", "Pending"
        VERBAL = "VERBAL", "Verbal warning"
        WRITTEN = "WRITTEN", "Written warning"
        FINAL = "FINAL", "Final written warning"
        SUSPENSION = "SUSPEND", "Suspension"
        DISMISSAL = "DISMISS", "Dismissal"
        RESOLVED = "RESOLVED", "Resolved / no case"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="disciplinary_cases")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    opened_on = models.DateField(default=timezone.localdate)
    description = models.TextField()
    hearing_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN, db_index=True)
    outcome = models.CharField(max_length=8, choices=Outcome.choices, default=Outcome.PENDING)
    closed_on = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-opened_on"]

    def __str__(self):
        return f"{self.reference} {self.employee.get_full_name()}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.status == self.Status.CLOSED and self.outcome == self.Outcome.PENDING:
            raise ValidationError({"outcome": "Record the outcome before closing the case."})

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("DC", 4)
        if self.status == self.Status.CLOSED and not self.closed_on:
            self.closed_on = timezone.localdate()
        super().save(*args, **kwargs)


class Appointment(SyncModel):
    """The CEO's diary, kept by the Personal Assistant to the CEO."""

    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        CONFIRMED = "CONFIRMED", "Confirmed"
        POSTPONED = "POSTPONED", "Postponed"
        CANCELLED = "CANCELLED", "Cancelled"
        HELD = "HELD", "Held"

    date = models.DateField(db_index=True)
    start_time = models.TimeField()
    end_time = models.TimeField(null=True, blank=True)
    with_whom = models.CharField("With", max_length=150)
    organisation = models.CharField(max_length=150, blank=True)
    purpose = models.CharField(max_length=255)
    venue = models.CharField(max_length=150, default="CEO's office")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SCHEDULED, db_index=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    notes = models.TextField(blank=True, help_text="Briefing notes, documents to prepare, outcome")

    class Meta:
        ordering = ["date", "start_time"]

    def __str__(self):
        return f"{self.date:%d %b %Y} {self.start_time:%H:%M} – {self.with_whom}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.end_time and self.start_time and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "The appointment must end after it starts."})
        if self.date and self.start_time and self.status in (self.Status.SCHEDULED, self.Status.CONFIRMED):
            clash = Appointment.objects.alive().filter(date=self.date, status__in=[self.Status.SCHEDULED, self.Status.CONFIRMED]).exclude(pk=self.pk)
            for a in clash:
                a_end = a.end_time or a.start_time
                mine_end = self.end_time or self.start_time
                if a.start_time <= mine_end and self.start_time <= a_end:
                    raise ValidationError({"start_time": f"The CEO already has an appointment at that time: {a.with_whom} ({a.start_time:%H:%M})."})


# ---------------------------------------------------------------------------------------------------------------------
# Council business, cemeteries, the pound, dip tanks and stores – statutory functions of a rural district council
# (Rural District Councils Act [Chapter 29:13], First Schedule; Cemeteries Act; Animal Health Act).
# ---------------------------------------------------------------------------------------------------------------------

def _charge(account, head_code, head_name, category, amount, description, user=None):
    """Raise a bill on a council account, so the charge shows on the client's statement, in the apps and at the cash office."""
    from datetime import timedelta

    from finance.models import Bill, RevenueHead

    head, _ = RevenueHead.objects.get_or_create(code=head_code, defaults=dict(name=head_name, category=category, default_amount=amount))
    return Bill.objects.create(account=account, revenue_head=head, amount=amount, description=description,
                               due_date=timezone.localdate() + timedelta(days=14))


class Councillor(SyncModel):
    """Elected ward councillors and the committees they sit on."""

    class Position(models.TextChoices):
        CHAIR = "CHAIR", "Council Chairperson"
        VICE = "VICE", "Vice Chairperson"
        COMMITTEE_CHAIR = "CCHAIR", "Committee Chairperson"
        MEMBER = "MEMBER", "Councillor"
        PROPORTIONAL = "PR", "Proportional representation (women's quota)"

    name = models.CharField(max_length=150)
    ward = models.PositiveSmallIntegerField()
    position = models.CharField(max_length=6, choices=Position.choices, default=Position.MEMBER)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    committees = models.CharField(max_length=255, blank=True, help_text="Committees the councillor sits on, e.g. Finance; Roads & Works")
    term_start = models.DateField(null=True, blank=True)
    term_end = models.DateField(null=True, blank=True)
    is_active = models.BooleanField("Serving", default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["ward", "name"]

    def __str__(self):
        return f"Cllr {self.name} (Ward {self.ward})"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.term_start and self.term_end and self.term_end < self.term_start:
            raise ValidationError({"term_end": "The term cannot end before it starts."})
        if self.is_active and self.position != self.Position.PROPORTIONAL and Councillor.objects.alive().filter(
                ward=self.ward, is_active=True).exclude(position=self.Position.PROPORTIONAL).exclude(pk=self.pk).exists():
            raise ValidationError({"ward": f"Ward {self.ward} already has a serving councillor. Mark the previous councillor as no longer serving."})


class Burial(SyncModel):
    """Cemetery register: every grave, who is buried there and the burial fee."""

    reference = models.CharField(max_length=30, unique=True, editable=False)
    cemetery = models.CharField(max_length=120)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    grave_number = models.CharField(max_length=30)
    deceased_name = models.CharField(max_length=150)
    deceased_id = models.CharField("Deceased's National ID", max_length=30, blank=True)
    date_of_death = models.DateField()
    date_of_burial = models.DateField()
    death_certificate = models.CharField("Death certificate / burial order no.", max_length=40, blank=True)
    next_of_kin = models.CharField(max_length=150)
    next_of_kin_phone = models.CharField(max_length=20, blank=True)
    account = models.ForeignKey("finance.ClientAccount", null=True, blank=True, on_delete=models.PROTECT, related_name="burials",
                                help_text="Council account the burial fee is charged to (the family / next of kin)")
    fee = models.DecimalField("Burial fee (USD)", max_digits=10, decimal_places=2, default=0)
    bill = models.ForeignKey("finance.Bill", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-date_of_burial", "-created_at"]

    def __str__(self):
        return f"{self.cemetery} grave {self.grave_number} – {self.deceased_name}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.date_of_death and self.date_of_burial and self.date_of_burial < self.date_of_death:
            raise ValidationError({"date_of_burial": "The burial cannot be before the date of death."})
        if self.date_of_burial and self.date_of_burial > timezone.localdate() + timezone.timedelta(days=30):
            raise ValidationError({"date_of_burial": "Enter the date of burial."})
        if self.cemetery and self.grave_number and Burial.objects.alive().filter(
                cemetery__iexact=self.cemetery.strip(), grave_number__iexact=self.grave_number.strip()).exclude(pk=self.pk).exists():
            raise ValidationError({"grave_number": f"Grave {self.grave_number} at {self.cemetery} is already in use."})
        if self.fee and self.fee > 0 and not self.account_id and not self.bill_id:
            raise ValidationError({"account": "Choose the council account the burial fee is charged to."})

    @property
    def fee_status(self):
        if not self.bill_id:
            return "No fee" if not self.fee else "Not billed"
        return self.bill.get_status_display()

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("BUR", 5)
        self.cemetery, self.grave_number = self.cemetery.strip(), self.grave_number.strip().upper()
        if self.fee and self.fee > 0 and self.account_id and not self.bill_id:
            self.bill = _charge(self.account, "BURIAL", "Burial order / cemetery fee", "FEES", self.fee,
                                f"Burial fee – {self.deceased_name}, {self.cemetery} grave {self.grave_number}")
        super().save(*args, **kwargs)


class ImpoundedAnimal(SyncModel):
    """Pound register: stray livestock impounded under the Pound By-laws, fees charged on release."""

    class Status(models.TextChoices):
        IMPOUNDED = "IMPOUNDED", "In the pound"
        RELEASED = "RELEASED", "Released to the owner"
        SOLD = "SOLD", "Sold at public auction"
        DIED = "DIED", "Died"

    class Kind(models.TextChoices):
        CATTLE = "CATTLE", "Cattle"
        GOATS = "GOATS", "Goats"
        SHEEP = "SHEEP", "Sheep"
        DONKEYS = "DONKEYS", "Donkeys"
        PIGS = "PIGS", "Pigs"
        OTHER = "OTHER", "Other"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    date_impounded = models.DateField(default=timezone.localdate)
    kind = models.CharField("Animal", max_length=8, choices=Kind.choices)
    number = models.PositiveSmallIntegerField("Number of animals", default=1)
    marks = models.CharField("Brand / ear marks, colour", max_length=150, blank=True)
    where_found = models.CharField(max_length=150)
    ward = models.PositiveSmallIntegerField(null=True, blank=True)
    pound = models.CharField("Pound", max_length=100, default="Council pound")
    owner_name = models.CharField(max_length=150, blank=True)
    owner_phone = models.CharField(max_length=20, blank=True)
    account = models.ForeignKey("finance.ClientAccount", null=True, blank=True, on_delete=models.PROTECT, related_name="impounded_animals",
                                help_text="Owner's council account – the pound fees are charged to it on release")
    impounding_fee = models.DecimalField("Impounding fee per animal (USD)", max_digits=8, decimal_places=2, default=5)
    daily_fee = models.DecimalField("Keep per animal per day (USD)", max_digits=8, decimal_places=2, default=1)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.IMPOUNDED, db_index=True)
    released_on = models.DateField(null=True, blank=True)
    bill = models.ForeignKey("finance.Bill", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-date_impounded", "-created_at"]

    def __str__(self):
        return f"{self.reference} {self.number} {self.get_kind_display().lower()}"

    @property
    def days(self):
        end = self.released_on or timezone.localdate()
        return max((end - self.date_impounded).days, 1) if self.date_impounded else 0

    @property
    def fees_due(self):
        from decimal import Decimal

        return (self.impounding_fee + self.daily_fee * self.days) * Decimal(self.number or 0)

    @property
    def overdue(self):
        """By-laws: unclaimed animals may be sold at public auction after 14 days, once advertised."""
        return self.status == self.Status.IMPOUNDED and self.days > 14

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.status == self.Status.RELEASED:
            if not (self.owner_name and self.account_id):
                raise ValidationError({"account": "Enter the owner and their council account before releasing the animals – the pound fees are charged to it."})
        if self.released_on and self.date_impounded and self.released_on < self.date_impounded:
            raise ValidationError({"released_on": "The release date cannot be before the animals were impounded."})
        if self.status == self.Status.IMPOUNDED and self.released_on:
            raise ValidationError({"released_on": "Clear the release date while the animals are still in the pound."})

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("PND", 5)
        if self.status != self.Status.IMPOUNDED and not self.released_on:
            self.released_on = timezone.localdate()
        billed = False
        if self.status == self.Status.RELEASED and self.account_id and not self.bill_id and self.fees_due > 0:
            self.bill = _charge(self.account, "POUND", "Pound fees (impounded livestock)", "FINES", self.fees_due,
                                f"Pound fees – {self.number} {self.get_kind_display().lower()}, {self.days} day(s) ({self.reference})")
            billed = True
        super().save(*args, **kwargs)
        if billed and (self.owner_phone or self.account.phone):
            from core.messaging import notify_client

            notify_client(users=list(self.account.portal_users.all()), phone=self.owner_phone or self.account.phone, sent_by=None,
                          campaign="Pound", subject=f"Pound fees – {self.reference}",
                          body=f"{self.number} {self.get_kind_display().lower()} released from the {self.pound}. Pound fees USD {self.fees_due:.2f} "
                               f"(bill {self.bill.number}) are on council account {self.account.account_number}.")


class DipTank(SyncModel):
    """Dip tanks: livestock dipping against ticks (tick-borne diseases), one register per ward."""

    class Status(models.TextChoices):
        WORKING = "WORKING", "Working"
        REPAIR = "REPAIR", "Needs repair"
        NO_WATER = "NOWATER", "No water"
        NO_CHEMICAL = "NOCHEM", "No dipping chemical"
        CLOSED = "CLOSED", "Closed"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    name = models.CharField(max_length=120)
    ward = models.PositiveSmallIntegerField()
    village = models.CharField(max_length=120, blank=True)
    gps = models.CharField("GPS position", max_length=60, blank=True, validators=[validate_gps], help_text="Latitude, longitude")
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.WORKING, db_index=True)
    cattle_registered = models.PositiveIntegerField(default=0)
    cattle_last_dipped = models.PositiveIntegerField("Cattle at the last dipping", default=0)
    last_dipped = models.DateField(null=True, blank=True)
    dipping_interval_days = models.PositiveSmallIntegerField("Days between dippings", default=7)
    committee_chair = models.CharField("Dip tank committee chairperson", max_length=150, blank=True)
    chair_phone = models.CharField(max_length=20, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["ward", "name"]

    def __str__(self):
        return f"{self.name} dip tank (Ward {self.ward})"

    @property
    def coverage(self):
        return round(100 * self.cattle_last_dipped / self.cattle_registered) if self.cattle_registered else None

    @property
    def dipping_overdue(self):
        return self.status == self.Status.WORKING and (self.last_dipped is None or
                                                       (timezone.localdate() - self.last_dipped).days > self.dipping_interval_days)

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.cattle_last_dipped and self.cattle_registered and self.cattle_last_dipped > self.cattle_registered * 2:
            raise ValidationError({"cattle_last_dipped": "Check the number dipped – it is far above the cattle registered at this tank."})
        if self.last_dipped and self.last_dipped > timezone.localdate():
            raise ValidationError({"last_dipped": "The last dipping cannot be in the future."})

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("DIP", 4)
        super().save(*args, **kwargs)


class StoreItem(SyncModel):
    """Council stores: stationery, cleaning materials, spares, chemicals, road materials – the quantity on hand is kept
    from every receipt and issue."""

    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150)
    unit = models.CharField(max_length=20, default="each")
    category = models.CharField(max_length=60, blank=True, help_text="e.g. Stationery, Cleaning, Spares, Dipping chemicals, Road materials")
    reorder_level = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    location = models.CharField("Store", max_length=100, default="Main stores")
    quantity_on_hand = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False)
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.code} {self.name}"

    @property
    def below_reorder(self):
        return self.is_active and self.quantity_on_hand <= self.reorder_level

    def save(self, *args, **kwargs):
        self.code = (self.code or "").strip().upper()
        super().save(*args, **kwargs)


def _low_stock(item):
    from finance.services import notify, users_with_cap

    notify(users_with_cap("stores.manage"), f"Stores: {item.name} is low",
           f"{item.quantity_on_hand} {item.unit} left (reorder level {item.reorder_level}). Raise a requisition to restock.",
           "/staff/admin/stores-items/")


class StoreMovement(SyncModel):
    """Goods received into stores (from a purchase order) and issued out (to a department / officer)."""

    class Kind(models.TextChoices):
        RECEIVED = "IN", "Received into stores"
        ISSUED = "OUT", "Issued from stores"
        ADJUST = "ADJ", "Stock-take adjustment (+/-)"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    item = models.ForeignKey(StoreItem, on_delete=models.PROTECT, related_name="movements")
    date = models.DateField(default=timezone.localdate)
    kind = models.CharField(max_length=3, choices=Kind.choices)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, help_text="For a stock-take adjustment, a negative number reduces the stock")
    unit_cost = models.DecimalField("Unit cost (USD)", max_digits=12, decimal_places=2, default=0)
    department = models.CharField(max_length=10, choices=Department.choices, blank=True, help_text="Department the goods were issued to")
    issued_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="store_issues")
    purchase_order = models.ForeignKey("finance.PurchaseOrder", null=True, blank=True, on_delete=models.SET_NULL, related_name="store_receipts")
    funds_request = models.ForeignKey("workflow.FundsRequest", null=True, blank=True, on_delete=models.SET_NULL, related_name="store_issues")
    document_number = models.CharField("Delivery note / issue voucher no.", max_length=40, blank=True)
    balance_after = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return f"{self.reference} {self.get_kind_display()} {self.quantity} {self.item.unit} {self.item.name}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.quantity is None:
            return
        if self.kind in (self.Kind.RECEIVED, self.Kind.ISSUED) and self.quantity <= 0:
            raise ValidationError({"quantity": "Enter the quantity."})
        if self.kind == self.Kind.ADJUST and self.quantity == 0:
            raise ValidationError({"quantity": "Enter the adjustment."})
        if self.kind == self.Kind.ISSUED and not (self.department and self.issued_to_id):
            raise ValidationError({"issued_to": "Enter the department and the officer the goods were issued to."})
        if not self._state.adding:
            raise ValidationError("A stores entry cannot be changed. Record a stock-take adjustment instead.")
        if self.item_id:
            change = -self.quantity if self.kind == self.Kind.ISSUED else self.quantity
            if self.item.quantity_on_hand + change < 0:
                raise ValidationError({"quantity": f"Only {self.item.quantity_on_hand} {self.item.unit} of {self.item.name} in stores."})

    def save(self, *args, **kwargs):
        from django.db import transaction

        with transaction.atomic():
            if self._state.adding:
                if not self.reference:
                    self.reference = SequenceCounter.next("STR", 6)
                item = StoreItem.objects.select_for_update().get(pk=self.item_id)
                change = -self.quantity if self.kind == self.Kind.ISSUED else self.quantity
                if item.quantity_on_hand + change < 0:
                    from django.core.exceptions import ValidationError

                    raise ValidationError(f"Only {item.quantity_on_hand} {item.unit} of {item.name} in stores.")
                item.quantity_on_hand += change
                item.save(update_fields=["quantity_on_hand", "updated_at"])
                self.balance_after = item.quantity_on_hand
                self.item = item
            super().save(*args, **kwargs)
            if self.kind == self.Kind.ISSUED and self.item.below_reorder:
                item_ = self.item
                transaction.on_commit(lambda: _low_stock(item_))

    @property
    def value(self):
        return abs(self.quantity) * self.unit_cost


# ---------------------------------------------------------------------------------------------------------------------
# Finance controls and revenue: monthly bank reconciliation, the valuation roll (rates), livestock movement permits.
# ---------------------------------------------------------------------------------------------------------------------

def cashbook_balance(bank_account, as_at):
    """The council's own record of a bank account at the end of a day: opening balance + receipts banked to it − vouchers
    and salaries paid from it, up to that date."""
    from django.db.models import Sum

    from finance.models import PaymentVoucher, Receipt

    if as_at < bank_account.opening_date:
        return bank_account.opening_balance
    rec = bank_account.receipts.alive().filter(status__in=Receipt.COUNTABLE, created_at__date__lte=as_at).aggregate(t=Sum("base_amount"))["t"] or 0
    vou = bank_account.vouchers.alive().filter(status=PaymentVoucher.Status.PAID, paid_at__date__lte=as_at).aggregate(t=Sum("amount"))["t"] or 0
    sal = bank_account.salary_payments.filter(is_deleted=False, paid_on__lte=as_at).aggregate(t=Sum("amount"))["t"] or 0
    return bank_account.opening_balance + rec - vou - sal


class BankReconciliation(SyncModel):
    """Monthly bank reconciliation: the bank statement balance agreed to the cash book, with every reconciling item
    explained. Prepared by an accountant, reviewed by the Treasurer (a different person)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Being prepared"
        SUBMITTED = "SUBMITTED", "Submitted for review"
        APPROVED = "APPROVED", "Reviewed and approved"
        RETURNED = "RETURNED", "Returned for correction"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    bank_account = models.ForeignKey("finance.BankAccount", on_delete=models.PROTECT, related_name="reconciliations")
    period_end = models.DateField("Statement date (month end)")
    statement_balance = models.DecimalField("Balance on the bank statement", max_digits=14, decimal_places=2)
    cashbook_balance = models.DecimalField("Cash book balance", max_digits=14, decimal_places=2, default=0, editable=False)
    uncredited_deposits = models.DecimalField("Deposits not yet on the statement (+)", max_digits=14, decimal_places=2, default=0)
    unpresented_payments = models.DecimalField("Payments not yet through the bank (−)", max_digits=14, decimal_places=2, default=0)
    bank_charges = models.DecimalField("Bank charges not in the cash book", max_digits=14, decimal_places=2, default=0)
    bank_interest = models.DecimalField("Interest not in the cash book", max_digits=14, decimal_places=2, default=0)
    other_items = models.DecimalField("Other reconciling items (+/−)", max_digits=14, decimal_places=2, default=0)
    explanation = models.TextField("Reconciling items explained", blank=True,
                                   help_text="List the deposits, cheques / transfers and other items with their dates and references")
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.DRAFT, db_index=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False)
    reviewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    review_note = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["-period_end", "-created_at"]

    def __str__(self):
        return f"{self.reference} {self.bank_account.name} {self.period_end:%b %Y}"

    @property
    def adjusted_bank(self):
        return self.statement_balance + self.uncredited_deposits - self.unpresented_payments

    @property
    def adjusted_cashbook(self):
        return self.cashbook_balance - self.bank_charges + self.bank_interest + self.other_items

    @property
    def difference(self):
        return self.adjusted_bank - self.adjusted_cashbook

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.pk and BankReconciliation.objects.filter(pk=self.pk).exclude(status__in=[self.Status.DRAFT, self.Status.RETURNED]).exists():
            raise ValidationError("A submitted or approved reconciliation cannot be changed.")
        if self.period_end and self.period_end > timezone.localdate():
            raise ValidationError({"period_end": "The statement date cannot be in the future."})
        if self.bank_account_id and self.period_end and BankReconciliation.objects.alive().filter(
                bank_account_id=self.bank_account_id, period_end=self.period_end).exclude(pk=self.pk).exists():
            raise ValidationError({"period_end": "This bank account is already reconciled for that date."})
        for f in ("uncredited_deposits", "unpresented_payments", "bank_charges", "bank_interest"):
            if (getattr(self, f) or 0) < 0:
                raise ValidationError({f: "Enter a positive amount."})

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("BREC", 4)
        if self.status in (self.Status.DRAFT, self.Status.RETURNED) and self.bank_account_id and self.period_end:
            self.cashbook_balance = cashbook_balance(self.bank_account, self.period_end)
        super().save(*args, **kwargs)


def _this_year():
    return timezone.localdate().year


class ValuationEntry(SyncModel):
    """The valuation roll: each property's land and improvements value for a roll year and the rate in the dollar, which
    sets the rates charged. Approved by the Treasurer; the owner is told and may lodge an objection."""

    class Status(models.TextChoices):
        PROPOSED = "PROPOSED", "Proposed"
        OBJECTION = "OBJECTION", "Objection lodged"
        APPROVED = "APPROVED", "Approved – rates updated"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    property = models.ForeignKey("finance.Property", on_delete=models.PROTECT, related_name="valuations")
    roll_year = models.PositiveSmallIntegerField(default=_this_year)
    land_value = models.DecimalField("Land value (USD)", max_digits=14, decimal_places=2, default=0)
    improvements_value = models.DecimalField("Improvements value (USD)", max_digits=14, decimal_places=2, default=0)
    rate_in_dollar = models.DecimalField("Rate in the dollar (per year)", max_digits=7, decimal_places=5, default=0,
                                         help_text="e.g. 0.01 = 1 cent per dollar of value per year")
    valuer = models.CharField(max_length=150, blank=True)
    effective_from = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PROPOSED, db_index=True)
    objection = models.TextField("Owner's objection", blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False)
    approved_at = models.DateTimeField(null=True, blank=True, editable=False)
    previous_rates = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-roll_year", "property__location", "property__stand_number"]

    def __str__(self):
        return f"{self.reference} {self.property} ({self.roll_year})"

    @builtins.property
    def total_value(self):
        return (self.land_value or 0) + (self.improvements_value or 0)

    @builtins.property
    def annual_rates(self):
        from decimal import ROUND_HALF_UP, Decimal

        return (self.total_value * (self.rate_in_dollar or 0)).quantize(Decimal("0.01"), ROUND_HALF_UP)

    @builtins.property
    def monthly_rates(self):
        from decimal import ROUND_HALF_UP, Decimal

        return (self.annual_rates / 12).quantize(Decimal("0.01"), ROUND_HALF_UP)

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.pk and ValuationEntry.objects.filter(pk=self.pk, status=self.Status.APPROVED).exists():
            raise ValidationError("An approved valuation cannot be changed. Enter a new valuation instead.")
        if self.total_value <= 0:
            raise ValidationError({"land_value": "Enter the land and / or improvements value."})
        if self.rate_in_dollar is not None and not (0 <= self.rate_in_dollar < 1):
            raise ValidationError({"rate_in_dollar": "The rate in the dollar is a fraction, e.g. 0.01."})
        if self.property_id and ValuationEntry.objects.alive().filter(property_id=self.property_id, roll_year=self.roll_year).exclude(pk=self.pk).exists():
            raise ValidationError({"roll_year": "This property is already on that year's valuation roll."})

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("VAL", 5)
        super().save(*args, **kwargs)


class LivestockPermit(SyncModel):
    """Livestock movement permit: animals moved out of a ward for sale, slaughter, grazing or transfer. The council levy
    per head is billed to the owner's account; checkpoint monitors verify the permit on the road."""

    class Purpose(models.TextChoices):
        SALE = "SALE", "Sale"
        SLAUGHTER = "SLAUGHTER", "Slaughter"
        GRAZING = "GRAZING", "Grazing"
        TRANSFER = "TRANSFER", "Transfer to a new owner"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        ISSUED = "ISSUED", "Issued"
        USED = "USED", "Movement completed"
        CANCELLED = "CANCELLED", "Cancelled"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    account = models.ForeignKey("finance.ClientAccount", on_delete=models.PROTECT, related_name="livestock_permits",
                                help_text="Owner's council account – the movement levy is charged to it")
    kind = models.CharField("Animals", max_length=8, choices=ImpoundedAnimal.Kind.choices, default=ImpoundedAnimal.Kind.CATTLE)
    number = models.PositiveSmallIntegerField("Number of animals")
    marks = models.CharField("Brand / ear marks", max_length=150, blank=True)
    from_ward = models.PositiveSmallIntegerField("From ward")
    dip_tank = models.ForeignKey(DipTank, null=True, blank=True, on_delete=models.PROTECT, related_name="permits",
                                 help_text="Dip tank the animals are registered at")
    destination = models.CharField(max_length=150)
    purpose = models.CharField(max_length=9, choices=Purpose.choices)
    buyer = models.CharField("Buyer / receiver", max_length=150, blank=True)
    vet_permit_number = models.CharField("Veterinary movement permit no.", max_length=40, blank=True,
                                         help_text="Issued by the Department of Veterinary Services – needed for sale and slaughter")
    travel_date = models.DateField(default=timezone.localdate)
    valid_until = models.DateField(null=True, blank=True)
    levy_per_head = models.DecimalField("Council levy per animal (USD)", max_digits=8, decimal_places=2, default=2)
    bill = models.ForeignKey("finance.Bill", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.ISSUED, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-travel_date", "-created_at"]

    def __str__(self):
        return f"{self.reference} {self.number} {self.get_kind_display().lower()} to {self.destination}"

    @property
    def levy(self):
        from decimal import Decimal

        return (self.levy_per_head or 0) * Decimal(self.number or 0)

    @property
    def levy_paid(self):
        return not self.levy or (self.bill_id is not None and self.bill.status == "PAID")

    @property
    def valid_now(self):
        """What a checkpoint monitor needs to know: issued, levy paid and in date."""
        today = timezone.localdate()
        return self.status == self.Status.ISSUED and self.levy_paid and self.travel_date <= today <= (self.valid_until or self.travel_date)

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.number is not None and self.number < 1:
            raise ValidationError({"number": "Enter the number of animals."})
        if self.purpose in (self.Purpose.SALE, self.Purpose.SLAUGHTER) and not self.vet_permit_number:
            raise ValidationError({"vet_permit_number": "Animals moved for sale or slaughter need a veterinary movement permit."})
        if self.valid_until and self.travel_date and self.valid_until < self.travel_date:
            raise ValidationError({"valid_until": "The permit cannot expire before the travel date."})
        if self.valid_until and self.travel_date and (self.valid_until - self.travel_date).days > 14:
            raise ValidationError({"valid_until": "A movement permit is valid for at most 14 days."})
        if self.dip_tank_id and self.from_ward and self.dip_tank.ward != self.from_ward:
            raise ValidationError({"dip_tank": f"{self.dip_tank.name} dip tank is in ward {self.dip_tank.ward}, not ward {self.from_ward}."})
        if self.pk and LivestockPermit.objects.filter(pk=self.pk).exclude(status=self.Status.ISSUED).exists():
            raise ValidationError("A completed or cancelled permit cannot be changed.")
        if self.pk and self.bill_id and self.levy != self.bill.amount:
            raise ValidationError({"number": "The levy has been billed. Cancel this permit and issue a new one to change the number of animals."})

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("LMP", 5)
        if not self.valid_until:
            self.valid_until = self.travel_date + timezone.timedelta(days=3)
        if self.levy > 0 and not self.bill_id and self.status == self.Status.ISSUED:
            self.bill = _charge(self.account, "LIVESTOCK", "Livestock movement levy", "LEVY", self.levy,
                                f"Livestock movement levy – {self.number} {self.get_kind_display().lower()} to {self.destination} ({self.reference})")
        if self.status == self.Status.CANCELLED and self.bill_id and self.bill.status == "UNPAID":
            from finance.models import Bill

            Bill.objects.filter(pk=self.bill_id).update(status=Bill.Status.CANCELLED, cancel_reason=f"Permit {self.reference} cancelled",
                                                        updated_at=timezone.now())
        super().save(*args, **kwargs)


class ProcurementPlanItem(SyncModel):
    """Annual procurement plan: every department's planned purchases for the financial year, with the procurement
    method, as the Public Procurement and Disposal of Public Assets Act [Chapter 22:23] requires of procuring entities."""

    class Category(models.TextChoices):
        GOODS = "GOODS", "Goods"
        WORKS = "WORKS", "Works"
        SERVICES = "SERVICES", "Services"
        CONSULTANCY = "CONSULT", "Consultancy"

    class Method(models.TextChoices):
        COMPETITIVE = "CBID", "Competitive bidding"
        RESTRICTED = "RBID", "Restricted bidding"
        QUOTATIONS = "RFQ", "Request for quotations"
        DIRECT = "DIRECT", "Direct procurement"
        LOW_VALUE = "LOW", "Low-value procurement"

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        REQUISITIONED = "REQ", "Requisition raised"
        IN_PROGRESS = "PROGRESS", "Procurement in progress"
        AWARDED = "AWARDED", "Contract awarded"
        COMPLETED = "DONE", "Delivered / completed"
        CANCELLED = "CANCELLED", "Cancelled"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    year = models.PositiveSmallIntegerField("Financial year", default=_this_year)
    department = models.CharField(max_length=10, choices=Department.choices)
    description = models.CharField("Item / project", max_length=200)
    category = models.CharField(max_length=10, choices=Category.choices, default=Category.GOODS)
    quantity = models.CharField(max_length=60, blank=True, help_text="e.g. 4 tonnes, 1 lot")
    estimated_cost = models.DecimalField("Estimated cost (USD)", max_digits=14, decimal_places=2)
    budget_line = models.CharField("Budget line", max_length=60, blank=True)
    method = models.CharField("Procurement method", max_length=8, choices=Method.choices, default=Method.QUOTATIONS)
    quarter = models.PositiveSmallIntegerField("Planned quarter", choices=[(1, "Q1 (Jan–Mar)"), (2, "Q2 (Apr–Jun)"), (3, "Q3 (Jul–Sep)"), (4, "Q4 (Oct–Dec)")], default=1)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLANNED, db_index=True)
    requisition = models.ForeignKey("finance.Requisition", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    contract_value = models.DecimalField("Contract value (USD)", max_digits=14, decimal_places=2, null=True, blank=True)
    supplier_name = models.CharField("Supplier / contractor", max_length=150, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-year", "quarter", "department"]

    def __str__(self):
        return f"{self.reference} {self.description}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("APP", 4)
        super().save(*args, **kwargs)


class WelfareAssistance(SyncModel):
    """Social welfare: vulnerable households and the assistance given (drought relief, food aid, school fees, disaster
    relief), coordinated by Social Services with government and partners."""

    class Category(models.TextChoices):
        ELDERLY = "ELDERLY", "Elderly-headed household"
        CHILD = "CHILD", "Child-headed household / orphans"
        DISABILITY = "DISABLED", "Person with disability"
        ILLNESS = "ILL", "Chronic illness"
        FOOD = "FOOD", "Food insecure"
        DISASTER = "DISASTER", "Disaster-affected"

    class Assistance(models.TextChoices):
        FOOD = "FOOD", "Food aid (grain)"
        DROUGHT = "DROUGHT", "Drought relief"
        FEES = "FEES", "School fees (BEAM)"
        SHELTER = "SHELTER", "Shelter / building materials"
        MEDICAL = "MEDICAL", "Medical assistance"
        INPUTS = "INPUTS", "Agricultural inputs"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        ASSESSED = "ASSESSED", "Assessed – eligible"
        GIVEN = "GIVEN", "Assistance given"
        NOT_ELIGIBLE = "NOTELIG", "Not eligible"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    household_head = models.CharField(max_length=150)
    id_number = models.CharField("National ID", max_length=30, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    ward = models.PositiveSmallIntegerField()
    village = models.CharField("Village / headman", max_length=120)
    household_size = models.PositiveSmallIntegerField(default=1)
    category = models.CharField("Vulnerability", max_length=10, choices=Category.choices)
    assistance = models.CharField("Assistance", max_length=10, choices=Assistance.choices)
    quantity = models.CharField(max_length=60, blank=True, help_text="e.g. 50 kg maize, USD 40 fees")
    partner = models.CharField("Programme / partner", max_length=120, blank=True, help_text="e.g. Government grain distribution, WFP")
    assessed_on = models.DateField(default=timezone.localdate)
    given_on = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ASSESSED, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-assessed_on", "ward"]

    def __str__(self):
        return f"{self.reference} {self.household_head}"

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("SWA", 5)
        if self.given_on and self.status == self.Status.ASSESSED:
            self.status = self.Status.GIVEN
        super().save(*args, **kwargs)


class DevelopmentLevy(SyncModel):
    """Development levy on communal-land households (Rural District Councils Act s. 96): a yearly amount per household,
    collected ward by ward through the village heads and the council's ward revenue collectors, and receipted by Treasury."""

    class Status(models.TextChoices):
        DUE = "DUE", "Not yet paid"
        PAID = "PAID", "Paid"
        EXEMPT = "EXEMPT", "Exempt"

    reference = models.CharField(max_length=30, unique=True, editable=False)
    year = models.PositiveSmallIntegerField(default=_this_year, db_index=True)
    ward = models.PositiveSmallIntegerField(db_index=True)
    village = models.CharField("Village", max_length=120)
    village_head = models.CharField("Village head / headman", max_length=120, blank=True)
    household_head = models.CharField(max_length=150)
    id_number = models.CharField("National ID", max_length=30, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    amount = models.DecimalField("Levy (USD)", max_digits=8, decimal_places=2, default=5)
    paid_on = models.DateField(null=True, blank=True)
    receipt_number = models.CharField("Receipt no.", max_length=40, blank=True)
    collector = models.CharField("Collected by", max_length=120, blank=True, help_text="Ward revenue collector or village head")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DUE, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-year", "ward", "village", "household_head"]

    def __str__(self):
        return f"{self.reference} {self.household_head}"

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.status == self.Status.PAID and not self.receipt_number:
            raise ValidationError({"receipt_number": "Enter the receipt number."})

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceCounter.next("DLV", 6)
        if self.paid_on and self.status == self.Status.DUE:
            self.status = self.Status.PAID
        super().save(*args, **kwargs)
