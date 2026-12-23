from django.urls import path

from .. import views as legacy_views
from . import guide, views

urlpatterns = [
    path("session/", views.SessionView.as_view(), name="api_session"),
    path("login/", views.LoginView.as_view(), name="api_login"),
    path("logout/", views.LogoutView.as_view(), name="api_logout"),
    path("language/", views.LanguageView.as_view(), name="api_language"),
    path("meta/", views.meta, name="api_meta"),
    path("stats/", views.stats, name="api_stats"),
    path("dashboard/", views.dashboard, name="api_dashboard"),
    path("unmanaged/<int:pk>/import/", views.unmanaged_import, name="api_unmanaged_import"),
    path("users/", views.UsersView.as_view(), name="api_users"),
    path("users/next-name/", views.next_username, name="api_next_username"),
    path("users/bulk-action/", views.users_bulk_action, name="api_users_bulk_action"),
    path("users/bulk/", views.BulkCreateView.as_view(), name="api_bulk_create"),
    path("users/<int:pk>/", views.UserView.as_view(), name="api_user"),
    path("users/<int:pk>/action/", views.user_action, name="api_user_action"),
    path("users/<int:pk>/delivery/", views.user_delivery, name="api_user_delivery"),
    path("users/<int:pk>/message/", views.user_message, name="api_user_message"),
    path("users/<int:pk>/qr/", views.qr, name="api_user_qr"),
    path("batches/<str:batch>/", views.batch, name="api_batch"),
    path("live/", views.live, name="api_live"),
    path("live/disconnect/", views.live_disconnect, name="api_live_disconnect"),
    path("psk/", views.PSKView.as_view(), name="api_psk"),
    path("guide/", guide.GuideImagesView.as_view(), name="api_guide"),
    path("guide/reorder/", guide.GuideReorderView.as_view(), name="api_guide_reorder"),
    path("guide/reset/", guide.GuideResetView.as_view(), name="api_guide_reset"),
    path("guide/<int:pk>/", guide.GuideImageView.as_view(), name="api_guide_image"),
    path("apk/", guide.ApkListView.as_view(), name="api_apks"),
    path("apk/<str:app>/", guide.ApkView.as_view(), name="api_apk"),
    path("settings/", views.SettingsView.as_view(), name="api_settings"),
    path("settings/<str:section>/", views.SettingsView.as_view(), name="api_settings_section"),
    # files (plain Django views: session login, attachment responses)
    path("files/batches/<str:batch>/users.csv", legacy_views.bulk_csv, name="api_bulk_csv"),
    path("files/batches/<str:batch>/android-files.zip", legacy_views.bulk_zip, name="api_bulk_zip"),
    path("files/users/<int:pk>/<str:filename>", legacy_views.cert_download, name="api_cert_download"),
    path("files/profiles/<int:pk>/<str:filename>", legacy_views.user_profile, name="api_user_profile"),
    path("files/setup-qr/<int:pk>.png", legacy_views.setup_qr_png, name="api_setup_qr_png"),
    path("files/client/<str:filename>", legacy_views.client_download, name="api_client_download"),
]
