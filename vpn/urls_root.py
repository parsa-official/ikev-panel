"""Short public paths at the root of the site (never under PANEL_ADMIN_PREFIX): files and pages that belong to no
account and hold no secret."""
from django.urls import path, re_path

from . import views_guide

urlpatterns = [
    path("ca", views_guide.public_ca, {"name": "ca"}, name="public_ca"),
    path("ca.mobileconfig", views_guide.public_ca, {"name": "ca.mobileconfig"}, name="public_ca_mobileconfig"),
    path("ca.cer", views_guide.public_ca, {"name": "ca.cer"}, name="public_ca_cer"),
    path("g", views_guide.guide_page, name="guide"),
    re_path(r"^g/img/(?P<name>[0-9a-f]{24}\.jpg)$", views_guide.guide_image, name="guide_image"),
]
