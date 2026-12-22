from django.conf import settings
from django.urls import include, path

# Customer links (/s/<token>/) and the public files and guide (/ca, /g) always live at the root. The admin area can be moved under a secret base path
# with PANEL_ADMIN_PREFIX (e.g. "manage-x7k2"); everything in the panel builds its links with reverse()/{% url %}.
#   <prefix>/api/     JSON API of the admin app
#   <prefix>/legacy/  the previous Django-template admin pages (kept until the new app is confirmed complete)
#   <prefix>/...      the admin app (Vue): one HTML shell for every route
prefix = settings.PANEL_ADMIN_PREFIX + "/" if settings.PANEL_ADMIN_PREFIX else ""

urlpatterns = [
    path("s/", include("vpn.urls_public")),
    path("", include("vpn.urls_root")),  # /ca, /ca.mobileconfig, /ca.cer, /g: no token, no secret
    path(prefix + "api/", include("vpn.api.urls")),
    path(prefix + "legacy/", include("vpn.urls")),
    path(prefix, include("vpn.urls_spa")),
]
