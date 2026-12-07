from django.urls import path

from . import views

app_name = "accounts"
urlpatterns = [
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("home/", views.home, name="home"),
    path("password/", views.password_change, name="password_change"),
    path("users/", views.UserListView.as_view(), name="users"),
    path("users/new/", views.user_form, name="user_new"),
    path("users/<int:pk>/", views.user_form, name="user_edit"),
    path("users/<int:pk>/unlock/", views.user_unlock, name="user_unlock"),
    path("roles/", views.role_list, name="roles"),
    path("roles/new/", views.role_form, name="role_new"),
    path("roles/<int:pk>/", views.role_form, name="role_edit"),
    path("contracts/", views.contracts, name="contracts"),
    path("contracts/new/", views.contract_new, name="contract_new"),
    path("contracts/<int:pk>/", views.contract_detail, name="contract"),
    path("contracts/<int:pk>/change/", views.contract_edit, name="contract_edit"),
    path("my-contract/", views.my_contract, name="my_contract"),
]
