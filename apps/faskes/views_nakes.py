"""Halaman nakes di subdomain puskesmas (``<puskesmas>.hansproject.app``).

Tahap 2 baru berisi login, ganti password, dan beranda. Pengisian data pasien dibuat di tahap berikutnya.
Log hanya memuat nomor akun dan nomor puskesmas, tidak pernah nama, nama pengguna, atau password.
"""
from __future__ import annotations

import logging
from functools import wraps

from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.core import ratelimit
from apps.core.privacy import ip_hash

from . import nakes_auth
from .forms import GantiPasswordForm, NakesLoginForm
from .models import Faskes

log = logging.getLogger("hans.security")


def current_faskes(request) -> Faskes:
    name = getattr(request, "faskes_subdomain", None)
    faskes = Faskes.objects.filter(subdomain=name).first() if name else None
    if faskes is None:
        raise Http404
    return faskes


def _nonaktif(request, faskes: Faskes):
    return render(request, "faskes/nakes/nonaktif.html", {"faskes": faskes}, status=403)


def nakes_required(func=None, *, allow_password_change: bool = False):
    """Wajib masuk. Nakes yang masih memakai password dari pengelola diarahkan ke ganti password."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            faskes = current_faskes(request)
            nakes = nakes_auth.get_nakes(request, faskes)
            if nakes is None:
                response = _nonaktif(request, faskes) if not faskes.aktif else redirect("nakes:masuk")
            elif nakes.wajib_ganti_password and not allow_password_change:
                response = redirect("nakes:password")
            else:
                request.faskes, request.nakes = faskes, nakes
                response = view(request, *args, **kwargs)
            return nakes_auth.finish_response(request, response)

        return wrapper

    return decorator(func) if func else decorator


@require_safe
def robots_txt(request):
    return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain; charset=utf-8")


@require_http_methods(["GET", "HEAD", "POST"])
def masuk(request):
    faskes = current_faskes(request)
    if not faskes.aktif:
        return _nonaktif(request, faskes)
    if nakes_auth.get_nakes(request, faskes):
        return redirect("nakes:beranda")
    form = NakesLoginForm(request.POST or None)
    error = ""
    if request.method == "POST":
        if not ratelimit.allow(f"nakes-masuk:{faskes.pk}:{ip_hash(request)}", limit=20, window=600):
            error = "Terlalu banyak percobaan masuk. Tunggu beberapa menit, lalu coba lagi."
        elif form.is_valid():
            result = nakes_auth.authenticate(faskes, form.cleaned_data["username"], form.cleaned_data["password"])
            if result.nakes:
                target = "nakes:password" if result.nakes.wajib_ganti_password else "nakes:beranda"
                response = redirect(target)
                nakes_auth.login(request, response, result.nakes)
                log.info("Nakes #%s masuk di puskesmas #%s.", result.nakes.pk, faskes.pk)
                return response
            error = result.error
            log.warning("Login nakes gagal di puskesmas #%s. ip=%s", faskes.pk, ip_hash(request))
        else:
            error = "Isi nama pengguna dan password."
    response = render(
        request, "faskes/nakes/masuk.html", {"faskes": faskes, "form": form, "error": error}, status=400 if error else 200
    )
    return nakes_auth.finish_response(request, response)


@require_POST
def keluar(request):
    faskes = current_faskes(request)
    nakes_auth.get_nakes(request, faskes)
    response = redirect("nakes:masuk")
    nakes_auth.logout(request, response)
    return response


@require_safe
@nakes_required
def beranda(request):
    return render(request, "faskes/nakes/beranda.html", {"faskes": request.faskes, "nakes": request.nakes})


@require_http_methods(["GET", "HEAD", "POST"])
@nakes_required(allow_password_change=True)
def ganti_password(request):
    nakes, faskes = request.nakes, request.faskes
    form = GantiPasswordForm(request.POST or None, nakes=nakes)
    error = ""
    if request.method == "POST":
        if not ratelimit.allow(f"nakes-password:{nakes.pk}", limit=10, window=600):
            error = "Terlalu banyak percobaan. Tunggu beberapa menit, lalu coba lagi."
        elif form.is_valid():
            nakes_auth.set_password(nakes, form.cleaned_data["password_baru"], must_change=False)
            nakes.save()
            response = redirect("nakes:beranda")
            nakes_auth.login(request, response, nakes)  # semua sesi lama sudah dihapus; perangkat ini tetap masuk
            log.info("Nakes #%s mengganti password di puskesmas #%s.", nakes.pk, faskes.pk)
            return response
    return render(
        request,
        "faskes/nakes/password.html",
        {"faskes": faskes, "nakes": nakes, "form": form, "error": error, "wajib": nakes.wajib_ganti_password},
        status=400 if (error or form.errors) else 200,
    )
