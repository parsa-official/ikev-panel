from django.contrib.auth import views as auth_views
from django.urls import path

from . import views, views_public

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("status/", views.status_partial, name="status"),
    path("users/", views.users_page, name="users"),
    path("users/list/", views.users_list_partial, name="users_list"),
    path("users/new/", views.user_create, name="user_create"),
    path("users/next-name/", views.next_username, name="next_username"),
    path("users/bulk/", views.bulk_create, name="bulk_create"),
    path("users/bulk/<str:batch>/", views.bulk_result, name="bulk_result"),
    path("users/bulk/<str:batch>/users.csv", views.bulk_csv, name="bulk_csv"),
    path("users/bulk/<str:batch>/android-files.zip", views.bulk_zip, name="bulk_zip"),
    path("users/bulk/<str:batch>/print/", views.bulk_print, name="bulk_print"),
    path("users/import/<int:pk>/", views.unmanaged_import, name="unmanaged_import"),
    path("users/<int:pk>/", views.user_detail, name="user_detail"),
    path("users/<int:pk>/delivery/", views.user_delivery, name="user_delivery"),
    path("users/<int:pk>/delete/", views.user_delete, name="user_delete"),
    path("users/<int:pk>/quick/<str:action>/", views.user_quick, name="user_quick"),
    path("users/<int:pk>/new-link/", views.user_token_regenerate, name="user_token_regenerate"),
    path("users/<int:pk>/files/<str:filename>", views.cert_download, name="cert_download"),
    path("users/<int:pk>/profile/<str:filename>", views.user_profile, name="user_profile"),
    path("client/<str:filename>", views.client_download, name="client_download"),
    path("live/", views.live_page, name="live"),
    path("live/disconnect/", views.live_disconnect, name="live_disconnect"),
    path("psk/", views.psk_page, name="psk"),
    path("psk/regenerate/", views.psk_regenerate, name="psk_regenerate"),
    path("settings/", views.settings_page, name="settings"),
    path("language/", views.set_language, name="set_language"),
    path("manifest.webmanifest", views_public.manifest, name="manifest"),
    path("sw.js", views_public.service_worker, name="sw"),
    path("login/", views.LockoutLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
]
