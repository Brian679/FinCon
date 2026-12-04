from django.apps import AppConfig


class DepartmentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "departments"
    verbose_name = "Departmental registers"

    def ready(self):
        from core import audit

        from . import models as m

        audit.register(m.LeaveRequest, m.StandApplication, m.Project, m.AuditFinding, m.Asset, m.AssetMaintenance, m.Incident,
                       m.CommunityActivity, m.BuildingPlan, m.Risk, m.CouncilMeeting, m.Resolution, m.ICTTicket, m.Policy, m.Road, m.PublicLight,
                       m.WorkOrder, m.RecordFile, m.LandParcel, m.Engagement, m.PublicNotice, m.AuditEngagement)
        from django.db.models.signals import post_save, pre_save

        from . import services

        def _remember_status(sender, instance, **kwargs):
            if instance.pk:
                instance._was_status = sender.objects.filter(pk=instance.pk).values_list("status", flat=True).first()

        pre_save.connect(_remember_status, sender=m.AvailableStand, dispatch_uid="available-stand-was")
        post_save.connect(services._stands_came_out, sender=m.AvailableStand, dispatch_uid="available-stand-announce")
        audit.register(m.StandMeeting)
