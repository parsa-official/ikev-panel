from django.urls import path

from . import views_public

urlpatterns = [
    path("lang/", views_public.customer_language, name="customer_language"),
    path("<str:token>/", views_public.customer_page, name="customer"),
    path("<str:token>/file/<str:filename>", views_public.customer_file, name="customer_file"),
    path("<str:token>/<str:filename>", views_public.customer_download, name="customer_download"),
]
