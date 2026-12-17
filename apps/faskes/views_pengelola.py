"""Halaman pengelola puskesmas di hansproject.app/akun/faskes/<alamat>/...

Pengelola = pelanggan (login Google) yang ditunjuk pemilik HANS Project di panel. Setiap view
mengambil puskesmas lewat ``faskes_view`` (hanya milik pengelola yang login), lalu data nakes
diambil lewat relasi puskesmas itu, jadi pengelola tidak bisa membuka puskesmas lain dengan menebak alamat.
"""
from __future__ import annotations

import logging
from functools import wraps

from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_safe

from apps.content import services as content_services
from apps.members import auth
from apps.members.navigation import akun_tabs

from . import nakes_auth, services
from .forms import NakesForm
from .models import MAX_NAKES, Faskes

log = logging.getLogger("hans")

NOTICES = {
    "baru": "Akun nakes dibuat. Berikan nama pengguna dan password awalnya secara langsung; nakes wajib menggantinya saat pertama masuk.",
    "nakes": "Akun nakes tersimpan.",
    "password": "Password baru tersimpan. Nakes itu sudah dikeluarkan dari semua perangkat dan wajib mengganti password saat masuk.",  # nosec B105 - teks pemberitahuan
    "keluar": "Nakes itu sudah dikeluarkan dari semua perangkat.",
    "nonaktif": "Puskesmas ini sedang dinonaktifkan, jadi akun nakes belum bisa diubah.",
}


def module_enabled(func):
    @wraps(func)
    def wrapper(request, *args, **kwargs):
        if not settings.FASKES_AKTIF:
            raise Http404
        return func(request, *args, **kwargs)

    return wrapper


def faskes_view(func):
    """Wajib login dan pengelola puskesmas itu."""

    @module_enabled
    @auth.member_required
    @wraps(func)
    def wrapper(request, sub: str, *args, **kwargs):
        faskes = get_object_or_404(Faskes.objects.filter(pengelola=request.member), subdomain=sub)
        request.faskes = faskes
        return func(request, faskes, *args, **kwargs)

    return wrapper


def _render(request, template: str, context: dict | None = None, status: int = 200):
    snap = content_services.get_snapshot()
    ctx = {
        "snap": snap,
        "site": snap.settings,
        "member": getattr(request, "_member", None),
        "faskes": getattr(request, "faskes", None),
        "notice": NOTICES.get(request.GET.get("ok", "")),
        "akun_tabs": akun_tabs("faskes", request.member),
    }
    ctx.update(context or {})
    return render(request, template, ctx, status=status)


def _url(name: str, faskes: Faskes, *args, ok: str = "") -> str:
    url = reverse(name, args=[faskes.subdomain, *args])
    return f"{url}?ok={ok}" if ok else url


@require_safe
@module_enabled
@auth.member_required
def daftar(request):
    items = list(Faskes.objects.filter(pengelola=request.member))
    if len(items) == 1:
        return redirect("faskes:ringkasan", items[0].subdomain)
    return _render(request, "faskes/pengelola/daftar.html", {"items": items, "page_title": "Puskesmas"})


@require_http_methods(["GET", "HEAD", "POST"])
@faskes_view
def ringkasan(request, faskes: Faskes):
    form = NakesForm(request.POST or None, faskes=faskes)
    if request.method == "POST":
        if not faskes.aktif:
            return redirect(_url("faskes:ringkasan", faskes, ok="nonaktif"))
        if form.is_valid():
            nakes = form.save()
            log.info("Pengelola #%s membuat akun nakes #%s di puskesmas #%s.", request.member.pk, nakes.pk, faskes.pk)
            return redirect(_url("faskes:ringkasan", faskes, ok="baru"))
    rows = services.nakes_rows(faskes)
    return _render(
        request,
        "faskes/pengelola/ringkasan.html",
        {
            "form": form,
            "rows": rows,
            "max_nakes": MAX_NAKES,
            "page_title": faskes.nama,
        },
        status=400 if form.errors else 200,
    )


@require_http_methods(["GET", "HEAD", "POST"])
@faskes_view
def nakes_ubah(request, faskes: Faskes, pk: int):
    nakes = get_object_or_404(faskes.nakes_set, pk=pk)
    form = NakesForm(request.POST or None, instance=nakes, faskes=faskes)
    if request.method == "POST":
        if not faskes.aktif:
            return redirect(_url("faskes:nakes", faskes, pk, ok="nonaktif"))
        if request.POST.get("aksi") == "keluar-semua":
            nakes_auth.logout_everywhere(nakes)
            log.info("Pengelola #%s mengeluarkan nakes #%s dari semua perangkat.", request.member.pk, nakes.pk)
            return redirect(_url("faskes:nakes", faskes, pk, ok="keluar"))
        if form.is_valid():
            password_changed = bool(form.cleaned_data.get("password"))
            form.save()
            log.info("Pengelola #%s mengubah akun nakes #%s.", request.member.pk, nakes.pk)
            return redirect(_url("faskes:nakes", faskes, pk, ok="password" if password_changed else "nakes"))
    return _render(
        request,
        "faskes/pengelola/nakes.html",
        {"form": form, "nakes": nakes, "page_title": nakes.nama},
        status=400 if form.errors else 200,
    )
