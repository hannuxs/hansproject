"""Halaman di subdomain toko (``<toko>.hansproject.app``): halaman depan toko & kasir.

Di subdomain HANYA ada login kasir. Pengelolaan toko ada di hansproject.app/akun/toko/.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from functools import wraps

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.core import ratelimit
from apps.core.middleware import allow_camera, allow_printer
from apps.core.privacy import ip_hash

from . import cashier_auth, escpos, pages, palette, services, stamps
from .forms import CashierLoginForm, ShiftCloseForm, ShiftOpenForm, VoidRequestForm, parse_counts
from .models import Approval, StampCard, StockCount, Store

log = logging.getLogger("hans.security")

MAX_BODY = 64 * 1024


def current_store(request) -> Store:
    name = getattr(request, "store_subdomain", None)
    if not name:
        raise Http404
    store = Store.objects.filter(subdomain=name).select_related("subscription").first()
    if store is None or store.state() == Store.STATE_DELETED:
        raise Http404
    return store


def cashier_required(func):
    @wraps(func)
    def wrapper(request, *args, **kwargs):
        store = current_store(request)
        cashier = cashier_auth.get_cashier(request, store)
        if cashier is None:
            if request.headers.get("Accept", "").startswith("application/json"):
                response = JsonResponse({"ok": False, "error": "Sesi berakhir. Silakan masuk lagi.", "login": True}, status=401)
            else:
                response = redirect("kasir:masuk")
        elif not store.can_sell:
            response = _locked(request, store)
        else:
            request.store, request.cashier = store, cashier
            response = func(request, *args, **kwargs)
        return cashier_auth.finish_response(request, response)

    return wrapper


def _locked(request, store: Store):
    if request.headers.get("Accept", "").startswith("application/json"):
        return JsonResponse({"ok": False, "error": "Aplikasi kasir toko ini sedang terkunci."}, status=403)
    return render(request, "kasir/terkunci.html", {"store": store}, status=403)


# ---------------------------------------------------------------------------
# Halaman depan toko (Halaman toko buatan pemilik, atau "segera hadir")
# ---------------------------------------------------------------------------
@require_safe
def toko_home(request):
    """Halaman toko yang sudah diterbitkan pemilik; bila belum, halaman "segera hadir"."""
    store = current_store(request)
    page = pages.page_or_none(store)
    if page and page.is_published and page.live and store.can_sell:
        response = render(request, "halaman/page.html", {"view": pages.build_view(store, page.live), "store": store})
        response.store_indexable = True  # boleh muncul di Google (lihat StoreHostMiddleware)
    else:
        response = render(request, "kasir/toko_home.html", {"store": store, "available": store.can_sell})
    response["Cache-Control"] = "no-cache"
    return response


@require_safe
def robots_txt(request):
    store = Store.objects.filter(subdomain=getattr(request, "store_subdomain", None) or "").first()
    page = pages.page_or_none(store) if store else None
    if page and page.is_published and store.can_sell:
        body = "User-agent: *\nAllow: /$\nDisallow: /\n"
    else:
        body = "User-agent: *\nDisallow: /\n"
    return HttpResponse(body, content_type="text/plain; charset=utf-8")


@require_safe
def tema_css(request, version: str, color: str):
    """Palet warna halaman toko dari satu warna (lihat palette.py). Isinya hanya bergantung pada alamatnya."""
    if int(version) != palette.VERSION or not palette.normalize(color):
        raise Http404
    response = HttpResponse(palette.css(color), content_type="text/css; charset=utf-8")
    response["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


# ---------------------------------------------------------------------------
# Masuk / keluar kasir
# ---------------------------------------------------------------------------
@require_http_methods(["GET", "HEAD", "POST"])
def masuk(request):
    store = current_store(request)
    if cashier_auth.get_cashier(request, store):
        return redirect("kasir:pos")
    if not store.can_sell:
        return _locked(request, store)
    form = CashierLoginForm(request.POST or None)
    error = ""
    if request.method == "POST":
        if not ratelimit.allow(f"kasir-masuk:{store.pk}:{ip_hash(request)}", limit=20, window=600):
            error = "Terlalu banyak percobaan masuk. Tunggu beberapa menit, lalu coba lagi."
        elif form.is_valid():
            result = cashier_auth.authenticate(store, form.cleaned_data["username"], form.cleaned_data["pin"])
            if result.cashier:
                response = redirect("kasir:pos")
                cashier_auth.login(request, response, result.cashier)
                log.info("Kasir #%s masuk di toko #%s.", result.cashier.pk, store.pk)
                return response
            error = result.error
            log.warning("Login kasir gagal di toko #%s. ip=%s", store.pk, ip_hash(request))
        else:
            error = "Isi nama pengguna dan PIN 6 angka."
    return render(
        request, "kasir/masuk.html", {"store": store, "form": form, "error": error}, status=400 if error else 200
    )


@require_POST
def keluar(request):
    store = current_store(request)
    cashier_auth.get_cashier(request, store)
    response = redirect("kasir:masuk")
    cashier_auth.logout(request, response)
    return response


# ---------------------------------------------------------------------------
# Layar kasir
# ---------------------------------------------------------------------------
def _stock_flag(p) -> dict:
    """Kasir TIDAK menerima angka stok (hitung stok buta): hanya tanda "habis" / "sedikit"."""
    if not p.track_stock:
        return {}
    if p.stock <= 0:
        return {"x": 1}
    return {"l": 1} if p.stock <= p.stock_min else {}


def _daily_task(store: Store):
    """Hitung stok harian yang bisa dikerjakan kasir hari ini (None bila mati / sudah dikerjakan)."""
    if not (store.cashier_count and store.daily_count_size):
        return None
    plan = services.daily_plan(store, create=False)
    if plan is not None:
        return None if plan.counts.exists() else plan
    return True if services.countable_products(store).filter(track_stock=True).exists() else None


@require_safe
@cashier_required
def pos(request):
    store = request.store
    shift = services.open_shift_of(request.cashier)
    if store.require_shift and shift is None:
        return redirect("kasir:shift")
    products = [
        {"id": p.pk, "n": p.name, "p": p.price, "c": p.category_id or 0, "k": p.code, **_stock_flag(p)}
        for p in store.products.filter(is_active=True).only(
            "pk", "name", "price", "category_id", "code", "track_stock", "stock", "stock_min")
    ]
    used = {p["c"] for p in products}
    categories = [{"id": c.pk, "n": c.name} for c in store.categories.all() if c.pk in used]
    return allow_printer(allow_camera(render(
        request,
        "kasir/pos.html",
        {
            "store": store,
            "cashier": request.cashier,
            "pos_data": {"products": products, "categories": categories, "pay_url": reverse("kasir:bayar"),
                         "stamp": _stamp_data(store), "disc_limit": store.review_discount_pct,
                         "disc_reasons": services.DISCOUNT_REASONS,
                         "printer_url": reverse("kasir:printer")},
            "stamp_active": bool(stamps.active_program(store)),
            "in_grace": store.state() == Store.STATE_GRACE,
            "shift": shift,
            "count_task": _daily_task(store),
        },
    )))


def _stamp_data(store: Store) -> dict | None:
    program = stamps.active_program(store)
    if program is None:
        return None
    return {"required": program.stamps_required, "reward": program.reward, "url": reverse("kasir:stempel-api")}


@require_POST
@cashier_required
def bayar(request):
    if len(request.body) > MAX_BODY:
        return JsonResponse({"ok": False, "error": "Data transaksi terlalu besar."}, status=413)
    if not ratelimit.allow(f"kasir-bayar:{request.cashier.pk}", limit=120, window=60):
        return JsonResponse({"ok": False, "error": "Terlalu cepat. Tunggu sebentar, lalu coba lagi."}, status=429)
    try:
        payload = json.loads(request.body or b"{}")
        result = services.checkout(request.cashier, payload)
    except (ValueError, services.CheckoutError) as exc:
        message = str(exc) if isinstance(exc, services.CheckoutError) else "Data transaksi tidak valid."
        return JsonResponse({"ok": False, "error": message}, status=400)
    sale = result.sale
    return JsonResponse(
        {
            "ok": True,
            "duplicate": result.duplicate,
            "sale": {
                "id": sale.pk,
                "number": sale.number,
                "total": sale.total,
                "paid": sale.paid,
                "change": sale.change,
                "method": sale.get_method_display(),
                "receipt_url": reverse("kasir:struk", args=[sale.pk]),
                "escpos_url": reverse("kasir:struk-escpos", args=[sale.pk]),
                "approval": sale.approvals.filter(kind=Approval.KIND_DISCOUNT).exists(),
            },
        },
        status=200 if result.duplicate else 201,
    )


@require_safe
@cashier_required
def riwayat(request):
    """Transaksi kasir ini hari ini & kemarin. Sengaja tanpa total uang: setoran shift dihitung buta."""
    today = timezone.localdate()
    start = today - timedelta(days=services.VOID_REQUEST_DAYS - 1)
    sales = list(services.sales_in_range(request.store, start, today).filter(cashier=request.cashier)[:200])
    asks = dict(Approval.objects.filter(sale__in=[s.pk for s in sales], kind=Approval.KIND_VOID)
                .values_list("sale_id", "status"))
    for sale in sales:
        sale.void_ask = asks.get(sale.pk, "")
    return render(
        request,
        "kasir/riwayat.html",
        {"store": request.store, "cashier": request.cashier, "sales": sales,
         "today_count": sum(1 for s in sales if timezone.localtime(s.created_at).date() == today and not s.is_void)},
    )


@require_http_methods(["GET", "HEAD", "POST"])
@cashier_required
def batal(request, pk: int):
    """Kasir mengajukan pembatalan. Transaksi tetap tercatat sampai pemilik menyetujui (antrian tidak menunggu)."""
    sale = get_object_or_404(request.store.sales.prefetch_related("items"), pk=pk, cashier=request.cashier)
    ask = sale.approvals.filter(kind=Approval.KIND_VOID).first()
    form = VoidRequestForm(request.POST or None)
    error = ""
    if request.method == "POST" and ask is None and form.is_valid():
        try:
            services.request_void(sale, request.cashier, form.cleaned_data["reason"])
        except services.ApprovalError as exc:
            error = str(exc)
        else:
            log.info("Toko #%s: kasir #%s mengajukan batal struk %s.", request.store.pk, request.cashier.pk, sale.number)
            return redirect("kasir:batal", pk=sale.pk)
    return render(
        request,
        "kasir/batal.html",
        {"store": request.store, "cashier": request.cashier, "sale": sale, "ask": ask, "form": form, "error": error},
        status=400 if (error or form.errors) else 200,
    )


# ---------------------------------------------------------------------------
# Shift: modal awal + setoran yang dihitung buta
# ---------------------------------------------------------------------------
@require_http_methods(["GET", "HEAD", "POST"])
@cashier_required
def shift(request):
    cashier = request.cashier
    current = services.open_shift_of(cashier)
    aksi = request.POST.get("aksi", "")
    open_form = ShiftOpenForm(request.POST if aksi == "buka" else None)
    close_form = ShiftCloseForm(request.POST if aksi == "tutup" else None)
    error, closed = "", None
    if request.method == "POST":
        if aksi == "buka" and current is None and open_form.is_valid():
            try:
                services.open_shift(cashier, open_form.cleaned_data["opening_cash"])
            except services.ShiftError as exc:
                error = str(exc)
            else:
                log.info("Toko #%s: kasir #%s buka shift.", request.store.pk, cashier.pk)
                return redirect("kasir:pos")
        elif aksi == "tutup" and current is not None and close_form.is_valid():
            try:
                closed = services.close_shift(current, close_form.cleaned_data["counted_cash"],
                                              close_form.cleaned_data["note"])
            except services.ShiftError as exc:
                error = str(exc)
            else:
                log.info("Toko #%s: kasir #%s tutup shift #%s.", request.store.pk, cashier.pk, closed.pk)
                return redirect(f"{reverse('kasir:shift')}?selesai={closed.pk}")
        elif not (open_form.errors or close_form.errors):
            error = "Halaman sudah berubah. Muat ulang lalu coba lagi."
    done = None
    if request.GET.get("selesai", "").isdigit() and current is None:
        done = cashier.shifts.filter(pk=int(request.GET["selesai"]), closed_at__isnull=False).first()
    return render(
        request,
        "kasir/shift.html",
        {
            "store": request.store, "cashier": cashier, "current": current, "done": done,
            # Hanya jumlah transaksi: kasir tidak melihat total uang (hitung buta).
            "current_count": current.sales.filter(status="selesai").count() if current else 0,
            "open_form": open_form, "close_form": close_form, "error": error,
        },
        status=400 if (error or open_form.errors or close_form.errors) else 200,
    )


# ---------------------------------------------------------------------------
# Hitung stok harian oleh kasir (buta: tanpa angka sistem & tanpa hasil)
# ---------------------------------------------------------------------------
@require_http_methods(["GET", "HEAD", "POST"])
@cashier_required
def hitung(request):
    store = request.store
    ctx = {"store": store, "cashier": request.cashier}
    if not (store.cashier_count and store.daily_count_size):
        ctx["off"] = True
        return render(request, "kasir/hitung.html", ctx)
    if request.GET.get("selesai"):
        ctx["thanks"] = True
        return render(request, "kasir/hitung.html", ctx)
    plan = services.daily_plan(store)
    if plan is None:
        ctx["off"] = True
        return render(request, "kasir/hitung.html", ctx)
    done = plan.counts.first()
    if done:
        ctx["done"] = done
        return render(request, "kasir/hitung.html", ctx)
    by_id = {p.pk: p for p in services.countable_products(store).filter(pk__in=plan.ids).select_related("category")}
    products = [by_id[pk] for pk in plan.ids if pk in by_id]
    errors = {}
    if request.method == "POST":
        counts, errors = parse_counts(request.POST, products)
        if not errors and counts:
            services.record_count(store, counts, source=StockCount.SOURCE_DAILY, by=request.cashier.username, plan=plan)
            log.info("Toko #%s: hitung stok harian oleh kasir #%s.", store.pk, request.cashier.pk)
            return redirect(f"{reverse('kasir:hitung')}?selesai=1")
        if not errors:
            ctx["problem"] = "Isi minimal satu jumlah barang."
    ctx["rows"] = [{"p": p, "value": request.POST.get(f"n{p.pk}", "")[:9], "error": errors.get(p.pk, "")} for p in products]
    ctx["has_errors"] = bool(errors)
    return allow_camera(render(request, "kasir/hitung.html", ctx,
                               status=400 if (errors or ctx.get("problem")) else 200))


@require_safe
@cashier_required
def struk(request, pk: int):
    # Kasir hanya bisa membuka struk dari tokonya sendiri.
    sale = get_object_or_404(request.store.sales.prefetch_related("items"), pk=pk)
    return allow_printer(render(request, "kasir/struk.html", {
        "store": request.store, "sale": sale, "back_url": reverse("kasir:pos"),
        "escpos_url": reverse("kasir:struk-escpos", args=[sale.pk]), "printer_url": reverse("kasir:printer"),
    }))


# ---------------------------------------------------------------------------
# Printer: cetak langsung (ESC/POS) lewat Bluetooth, BLE, USB, atau RawBT
# ---------------------------------------------------------------------------
def _escpos_response(data: bytes) -> HttpResponse:
    response = HttpResponse(data, content_type="application/octet-stream")
    response["Content-Disposition"] = 'attachment; filename="struk.bin"'
    response["Cache-Control"] = "no-store"
    return response


@require_safe
@cashier_required
def struk_escpos(request, pk: int):
    """Struk dalam perintah printer thermal; dikirim browser langsung ke printer (tanpa dialog cetak)."""
    sale = get_object_or_404(request.store.sales.prefetch_related("items"), pk=pk)
    cols = escpos.parse_columns(request.GET.get("kolom"), request.store)
    return _escpos_response(escpos.sale_receipt(request.store, sale, cols))


@require_safe
@cashier_required
def printer(request):
    """Hubungkan printer (sekali per perangkat). Pengaturannya disimpan di perangkat itu, bukan di server."""
    if request.GET.get("tes") == "1":
        method = escpos.ascii_text(request.GET.get("cara", ""))[:24]
        return _escpos_response(escpos.printer_test_receipt(request.store, method))
    return allow_printer(render(request, "kasir/printer.html", {
        "store": request.store,
        "cashier": request.cashier,
        "default_cols": escpos.default_columns(request.store),
        "rulers": escpos.RULERS,
        "now": timezone.now(),
    }))


# ---------------------------------------------------------------------------
# Kartu stempel
# ---------------------------------------------------------------------------
STAMP_COOKIE = "hp_stempel"
STAMP_COOKIE_AGE = 365 * 24 * 3600


@require_POST
@cashier_required
def stempel_api(request):
    """Dari dialog "Transaksi berhasil": beri 1 stempel untuk struk itu, cek kartu, atau tukar hadiah (JSON)."""
    if not ratelimit.allow(f"kasir-stempel:{request.cashier.pk}", limit=60, window=60):
        return JsonResponse({"ok": False, "error": "Terlalu cepat. Tunggu sebentar."}, status=429)
    try:
        payload = json.loads(request.body[:4096] or b"{}")
        phone = stamps.clean_phone(str(payload.get("phone", "")))
        action = payload.get("action", "tambah")
        program = stamps.active_program(request.store)
        if program is None:
            raise stamps.StampError("Kartu stempel belum diaktifkan pemilik toko.")
        by = request.cashier.username
        if action == "tambah":
            sale_id = payload.get("sale")
            sale = request.store.sales.filter(pk=int(sale_id)).first() if str(sale_id or "").isdigit() else None
            card = stamps.add(request.store, phone, amount=1, sale=sale, by=by)
            message = "Stempel ditambahkan."
        elif action == "tukar":
            card, reward = stamps.redeem(request.store, phone, by=by)
            message = f"Hadiah ditukar: {reward}."
        else:
            card = stamps.find(request.store, phone)
            if card is None:
                return JsonResponse({"ok": True, "card": None, "message": "Nomor ini belum punya stempel."})
            message = ""
    except (ValueError, stamps.StampError) as exc:
        message = str(exc) if isinstance(exc, stamps.StampError) else "Data tidak valid."
        return JsonResponse({"ok": False, "error": message}, status=400)
    return JsonResponse({"ok": True, "message": message, "card": stamps.status(card, program).as_dict()})


@require_http_methods(["GET", "HEAD", "POST"])
@cashier_required
def stempel(request):
    """Menu Stempel di layar kasir: cek kartu pelanggan, beri stempel, tukar hadiah (tanpa perlu JavaScript)."""
    store = request.store
    program = stamps.active_program(store)
    ctx = {"store": store, "cashier": request.cashier, "program": program,
           "max_per_action_range": range(1, stamps.MAX_PER_ACTION + 1)}
    if request.method == "POST" and program:
        raw = request.POST.get("hp", "")
        ctx["hp"] = raw[:20]
        try:
            phone = stamps.clean_phone(raw)
            action = request.POST.get("aksi", "cek")
            by = request.cashier.username
            if action == "tambah":
                amount = int(request.POST.get("jumlah") or 1)
                card = stamps.add(store, phone, amount=amount, by=by)
                ctx["message"] = f"{amount} stempel ditambahkan."
            elif action == "tukar":
                card, reward = stamps.redeem(store, phone, by=by)
                ctx["message"] = f"Hadiah ditukar: {reward}. Berikan hadiahnya ke pelanggan."
            else:
                card = stamps.find(store, phone)
            ctx["card"] = card
            ctx["card_status"] = stamps.status(card, program) if card else None
            ctx["phone_ok"] = True
        except (ValueError, stamps.StampError) as exc:
            ctx["error"] = str(exc) if isinstance(exc, stamps.StampError) else "Jumlah stempel tidak valid."
    return render(request, "kasir/stempel.html", ctx, status=400 if ctx.get("error") else 200)


@require_http_methods(["GET", "HEAD", "POST"])
def stempel_publik(request):
    """Halaman pelanggan dari QR toko: isi nomor HP -> lihat stempel. Nomor diingat di cookie bertanda tangan."""
    store = current_store(request)
    program = stamps.active_program(store) if store.can_sell else None
    ctx = {"store": store, "program": program}
    if request.method == "POST":
        if request.POST.get("aksi") == "ganti":
            response = redirect("kasir:stempel-publik")
            response.delete_cookie(STAMP_COOKIE)
            return _no_store(response)
        limited = not ratelimit.allow(f"stempel-cek:{store.pk}:{ip_hash(request)}", limit=20, window=600)
        if limited:
            ctx["error"] = "Terlalu banyak percobaan. Tunggu beberapa menit, lalu coba lagi."
        elif program:
            try:
                phone = stamps.clean_phone(request.POST.get("hp", ""))
            except stamps.StampError as exc:
                ctx["error"] = str(exc)
                ctx["hp"] = request.POST.get("hp", "")[:20]
            else:
                response = redirect("kasir:stempel-publik")
                response.set_signed_cookie(STAMP_COOKIE, phone, salt="stempel", max_age=STAMP_COOKIE_AGE, httponly=True,
                                           samesite="Lax", secure=request.is_secure())
                return _no_store(response)
        if ctx.get("error"):
            return _no_store(render(request, "kasir/stempel_publik.html", ctx, status=429 if limited else 400))
    phone = request.get_signed_cookie(STAMP_COOKIE, default="", salt="stempel", max_age=STAMP_COOKIE_AGE)
    if program and phone:
        card = stamps.find(store, phone)
        ctx["phone_masked"] = StampCard(phone=phone).phone_masked
        ctx["card_status"] = stamps.status(card, program) if card else None
        ctx["remembered"] = True
    return _no_store(render(request, "kasir/stempel_publik.html", ctx))


def _no_store(response):
    response["Cache-Control"] = "private, no-store"
    return response
