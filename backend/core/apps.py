from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"
    verbose_name = "Core"

    def ready(self):
        from . import audit
        from .models import ServiceStandard

        audit.register(ServiceStandard)

        from django.db.models.signals import post_save

        from . import push
        from .models import Notification

        def _push(sender, instance, created, **kwargs):
            if created and not instance.is_read:
                push.schedule(instance)

        post_save.connect(_push, sender=Notification, dispatch_uid="crdc-push-notification", weak=False)
