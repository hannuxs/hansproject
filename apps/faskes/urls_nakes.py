"""URL untuk subdomain puskesmas (dipilih otomatis oleh FaskesHostMiddleware).

Hanya ada halaman nakes. Tanpa login, yang bisa dibuka hanya halaman masuk.
"""
from django.urls import include, path

from apps.web import views as web_views

from . import views_nakes as views

nakes_patterns = [
    path("", views.beranda, name="beranda"),
    path("robots.txt", views.robots_txt, name="robots"),
    path("favicon.ico", web_views.favicon, name="favicon"),
    path("masuk/", views.masuk, name="masuk"),
    path("keluar/", views.keluar, name="keluar"),
    path("password/", views.ganti_password, name="password"),
]

urlpatterns = [path("", include((nakes_patterns, "nakes")))]

handler400 = "apps.web.views.error_400"
handler403 = "apps.web.views.error_403"
handler404 = "apps.web.views.error_404"
handler500 = "apps.web.views.error_500"
