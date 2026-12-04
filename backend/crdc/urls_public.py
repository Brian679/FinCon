"""Public client website (residents, ratepayers, shop owners). No staff pages."""
from django.urls import include, path

from core import views as core_views

urlpatterns = [
    path("", core_views.landing, name="landing"),
    path("sw.js", core_views.service_worker, name="sw"),
    path("", include("accounts.urls_public")),
    path("", include("core.urls_public")),
    path("portal/", include("portal.urls")),
    path("api/v1/", include("api.urls")),
    path("verify/permit/", __import__("social.views", fromlist=["permit_verify"]).permit_verify, name="permit_verify"),
    path("verify/licence/", __import__("finance.views", fromlist=["licence_verify"]).licence_verify, name="licence_verify"),
    path("verify/letter/", __import__("finance.views", fromlist=["letter_verify"]).letter_verify, name="letter_verify"),
]

handler403 = "core.views.permission_denied"
