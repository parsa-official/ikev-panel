from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("users/new/", views.user_create, name="user_create"),
    path("users/<int:pk>/", views.user_detail, name="user_detail"),
    path("users/<int:pk>/delete/", views.user_delete, name="user_delete"),
    path("users/<int:pk>/extend/", views.user_extend, name="user_extend"),
    path("users/<int:pk>/files/<str:filename>", views.cert_download, name="cert_download"),
    path("client/<str:filename>", views.client_download, name="client_download"),
    path("users/import/<int:pk>/", views.unmanaged_import, name="unmanaged_import"),
    path("live/", views.live_page, name="live"),
    path("live/disconnect/", views.live_disconnect, name="live_disconnect"),
    path("psk/", views.psk_page, name="psk"),
    path("psk/regenerate/", views.psk_regenerate, name="psk_regenerate"),
    path("login/", auth_views.LoginView.as_view(template_name="vpn/login.html", redirect_authenticated_user=True), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
]
