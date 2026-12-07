"""Development / single-host URLs: client site at /, staff site at /staff/.

In production the two sites run on separate hosts (see CLIENT_HOSTS and
STAFF_HOSTS) using crdc.urls_public and crdc.urls_staff.
"""
from django.contrib import admin
from django.urls import include, path

from core import views as core_views

urlpatterns = [
    path("", core_views.landing, name="landing"),
    path("sw.js", core_views.service_worker, name="sw"),
    path("system-admin/", admin.site.urls),
    path("staff/", include("accounts.urls")),
    path("", include("core.urls")),
    path("files/<str:token>/", __import__("api.views", fromlist=["attachment_public"]).attachment_public, name="attachment_public"),
    path("letters/<str:token>/", __import__("finance.views", fromlist=["letter_public"]).letter_public, name="letter_public"),
    path("licence/<str:token>/", __import__("finance.views", fromlist=["licence_public"]).licence_public, name="licence_public"),
    path("permit/<str:token>/", __import__("social.views", fromlist=["permit_public"]).permit_public, name="permit_public"),
    path("verify/", __import__("core.verify", fromlist=["verify"]).verify, name="verify"),
    path("verify/permit/", __import__("core.verify", fromlist=["x"]).permit_verify, name="permit_verify"),
    path("verify/licence/", __import__("core.verify", fromlist=["x"]).licence_verify, name="licence_verify"),
    path("stand-letter/<str:token>/", __import__("departments.views", fromlist=["x"]).stand_letter_public, name="stand_letter_public"),
    path("verify/letter/", __import__("core.verify", fromlist=["x"]).letter_verify, name="letter_verify"),
    path("verify/receipt/", __import__("core.verify", fromlist=["x"]).receipt_verify, name="receipt_verify"),
    path("staff/finance/", include("finance.urls")),
    path("staff/", include("workflow.urls")),
    path("staff/", include("payroll.urls")),
    path("staff/", include("departments.urls")),
    path("staff/gis/", include("gis.urls")),
    path("staff/social/", include("social.urls")),
    path("staff/", include("departments.registers")),
    path("portal/", include("portal.urls")),
    path("api/v1/", include("api.urls")),
]

handler403 = "core.views.permission_denied"
