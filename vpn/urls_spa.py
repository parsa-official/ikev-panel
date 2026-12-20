from django.urls import path, re_path

from . import views_spa

urlpatterns = [
    path("sw.js", views_spa.service_worker, name="spa_sw"),
    re_path(r"^(?P<name>workbox-[A-Za-z0-9_-]+\.js)$", views_spa.workbox_file, name="spa_workbox"),
    path("manifest.webmanifest", views_spa.manifest, name="spa_manifest"),
    # the app's own routes only; anything else is a real 404
    re_path(r"^(?P<path>(?:login|users(?:/[^/]+)*|bulk(?:/[^/]+)*|live|psk|settings)?/?)$", views_spa.shell, name="spa"),
]
