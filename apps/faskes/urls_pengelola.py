"""URL pengelola puskesmas: hansproject.app/akun/faskes/..."""
from django.urls import path

from . import views_pengelola as views

app_name = "faskes"

urlpatterns = [
    path("", views.daftar, name="daftar"),
    path("<slug:sub>/", views.ringkasan, name="ringkasan"),
    path("<slug:sub>/nakes/<int:pk>/", views.nakes_ubah, name="nakes"),
]
