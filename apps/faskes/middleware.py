"""Subdomain puskesmas: ``<puskesmas>.hansproject.app`` memakai URL nakes (``apps/faskes/urls_nakes.py``).

Dipasang SEBELUM ``StoreHostMiddleware``. Bila alamat yang dibuka milik puskesmas, middleware ini
menandai ``request.faskes_subdomain`` dan ``StoreHostMiddleware`` melewatinya. Alamat lain (toko,
domain utama) tidak berubah sama sekali.

Semua halaman puskesmas: ``no-store`` (tidak tersimpan di cache browser/proxy, penting di komputer
bersama) dan ``noindex`` (tidak masuk mesin pencari).
"""
from __future__ import annotations

from django.conf import settings

from apps.pos import subdomains

from .models import Faskes


class FaskesHostMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.faskes_subdomain = None
        if settings.FASKES_AKTIF:
            name = subdomains.subdomain_from_host(request.get_host())
            if name and Faskes.objects.filter(subdomain=name).exists():
                request.faskes_subdomain = name
                request.urlconf = "apps.faskes.urls_nakes"
                response = self.get_response(request)
                response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
                response["Cache-Control"] = "no-store, max-age=0"
                return response
        return self.get_response(request)
