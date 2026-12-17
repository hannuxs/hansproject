"""Mode maintenance (diatur dari panel: Pengaturan Umum -> Mode maintenance).

Saat aktif, pengunjung mendapat halaman "sedang perbaikan" (HTTP 503 + Retry-After, tidak diindeks, tidak di-cache).
Tetap jalan:
- panel pengelola (supaya maintenance bisa dimatikan lagi) dan /sehat/ (pemantau server);
- admin yang sudah masuk panel (sesi lengkap + 2FA) tetap melihat website seperti biasa, dengan pita peringatan;
- subdomain toko (kasir, halaman toko, kartu stempel) bila cakupannya "Website utama saja".
Permintaan JSON (mis. tombol Bayar di kasir) dijawab JSON supaya pesannya tampil di aplikasi.
"""
from __future__ import annotations

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone

from apps.content import services as content_services

RETRY_DEFAULT = 1800  # detik (30 menit) bila perkiraan selesai tidak diisi / sudah lewat
RETRY_MAX = 24 * 3600


class MaintenanceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.panel_prefix = f"/{settings.ADMIN_URL_PATH}/"

    def __call__(self, request):
        site = content_services.get_snapshot().settings
        if not site.maintenance_active or self._exempt(request, site):
            return self.get_response(request)
        from apps.panel.mixins import session_is_valid

        if session_is_valid(request):
            request.maintenance_preview = True
            return self.get_response(request)
        return maintenance_response(request, site)

    def _exempt(self, request, site) -> bool:
        if getattr(request, "store_subdomain", None) or getattr(request, "faskes_subdomain", None):
            # Subdomain toko dan puskesmas: tetap jalan bila cakupannya "Website utama saja".
            return site.maintenance_scope != site.SCOPE_ALL
        path = request.path_info
        return path.startswith(self.panel_prefix) or path in ("/sehat/", "/robots.txt")


def _retry_after(until) -> int:
    if until:
        seconds = int((until - timezone.now()).total_seconds())
        if seconds > 60:
            return min(seconds, RETRY_MAX)
    return RETRY_DEFAULT


def maintenance_response(request, site):
    wants_json = "application/json" in request.headers.get("Accept", "") or request.content_type == "application/json"
    if wants_json:
        text = site.maintenance_message or site.maintenance_title
        response = JsonResponse({"ok": False, "maintenance": True, "error": f"{site.maintenance_title}. {text}"[:400]},
                                status=503)
    else:
        until = site.maintenance_until if site.maintenance_until and site.maintenance_until > timezone.now() else None
        response = render(request, "errors/maintenance.html", {"site": site, "until": until}, status=503)
    response["Retry-After"] = str(_retry_after(site.maintenance_until))
    response["Cache-Control"] = "no-store, max-age=0"
    response["X-Robots-Tag"] = "noindex"
    return response
