from django.conf import settings
from django.urls import include, path

# Customer links (/s/<token>/) always live at the root. The admin area can be moved under a secret base path
# with PANEL_ADMIN_PREFIX (e.g. "manage-x7k2"); everything in the panel builds its links with {% url %}.
prefix = settings.PANEL_ADMIN_PREFIX

urlpatterns = [
    path("s/", include("vpn.urls_public")),
    path(prefix + "/" if prefix else "", include("vpn.urls")),
]
