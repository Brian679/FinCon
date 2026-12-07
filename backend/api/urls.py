from django.urls import path
from .auth import CouncilRefreshView

from . import views as v

app_name = "api"
urlpatterns = [
    path("health/", v.health, name="health"),
    path("auth/login/", v.LoginView.as_view(), name="login"),
    path("auth/refresh/", CouncilRefreshView.as_view(), name="refresh"),
    path("auth/register/", v.register_client, name="register"),
    path("me/", v.MeView.as_view(), name="me"),
    path("plans/<uuid:pk>/drawing/", v.PlanDrawingView.as_view(), name="plan_drawing"),
    path("certificates/<uuid:pk>/print-link/", v.LetterLinkView.as_view(), name="letter_link"),
    path("permits/<uuid:pk>/print-link/", v.PermitLinkView.as_view(), name="permit_link"),
    path("licences/<uuid:pk>/print-link/", v.LicenceLinkView.as_view(), name="licence_link"),
    path("stands/<uuid:pk>/letter-link/", v.StandLetterLinkView.as_view(), name="stand_letter_link"),
    path("attachments/", v.AttachmentUploadView.as_view(), name="attachment_upload"),
    path("attachments/<uuid:pk>/link/", v.AttachmentLinkView.as_view(), name="attachment_link"),
    path("auth/password/", v.PasswordView.as_view(), name="password"),
    path("reports/finance/", v.FinanceReportView.as_view(), name="report_finance"),
    path("reports/data/", v.DataReportView.as_view(), name="report_data"),
    path("fines/claim/", v.FineClaimView.as_view(), name="fine_claim"),
    path("stands/link-code/", v.LinkCodeView.as_view(), name="link_code"),
    path("reports/executive/", v.ExecutiveView.as_view(), name="report_executive"),
    path("audit/", v.AuditTrailView.as_view(), name="audit"),
    path("contracts/", v.ContractsView.as_view(), name="contracts"),
    path("ceo/awaiting/", v.CeoAwaitingView.as_view(), name="ceo_awaiting"),
    path("map/", v.MapView.as_view(), name="map"),
    path("gis/", v.GisView.as_view(), name="gis"),
    path("contracts/<int:pk>/", v.ContractView.as_view(), name="contract"),
    path("my-contract/", v.MyContractView.as_view(), name="my_contract"),
    path("sync/pull/", v.PullView.as_view(), name="pull"),
    path("sync/push/", v.PushView.as_view(), name="push"),
    path("client/link-account/", v.LinkAccountView.as_view(), name="link_account"),
    path("payments/", v.PaymentView.as_view(), name="payments"),
    path("payments/<str:ref>/", v.PaymentStatusView.as_view(), name="payment"),
    path("payments/paynow/result/", v.paynow_result, name="paynow_result"),
]
