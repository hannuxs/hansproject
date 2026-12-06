"""Tinjauan mingguan pemilik toko: sedikit alarm, tetapi pasti dijawab (riset anti-curang, prinsip 9).

Satu minggu = Senin-Minggu. Setiap alarm menunjuk ke data yang perlu dicek, bukan menuduh orang:
selisih bisa salah proses, bisa juga sengaja. Pemilik menandai minggu itu "sudah ditinjau" + catatan.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from apps.core.formatting import rupiah, rupiah_signed as _signed

from .models import Approval, Sale, Shift, StampEvent, StockCount, StockMove, Store, WeeklyReview
from .services import START_COUNT_NOTE, _bounds, countable_products

REPEAT_WEEKS = 8  # "selisih berulang": kurang saat dihitung >= 2 kali dalam 8 minggu terakhir
MAX_ITEMS = 30


def week_start_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def last_week_start(today: date | None = None) -> date:
    return week_start_of(today or timezone.localdate()) - timedelta(days=7)


def parse_week(value: str, today: date | None = None) -> date:
    """?minggu=2026-11-30 -> Senin minggu itu. Kosong/salah/masa depan -> minggu lalu."""
    today = today or timezone.localdate()
    try:
        day = date.fromisoformat((value or "")[:10])
    except ValueError:
        return last_week_start(today)
    start = week_start_of(day)
    return min(start, week_start_of(today))


@dataclass
class Alarm:
    key: str
    title: str
    why: str
    count: int = 0
    summary: str = ""
    items: list = field(default_factory=list)  # [{"text", "sub", "href", "flag"}]
    more: int = 0

    @property
    def ok(self) -> bool:
        return self.count == 0


@dataclass
class Review:
    store: Store
    start: date
    end: date
    running: bool  # minggu ini masih berjalan
    sales_count: int = 0
    revenue: int = 0
    alarms: list = field(default_factory=list)
    done: WeeklyReview | None = None

    @property
    def findings(self) -> int:
        return sum(1 for a in self.alarms if not a.ok)


def _local(dt) -> str:
    return date_format(timezone.localtime(dt), "D j/n H:i")


def _toko(name: str, store: Store, *args) -> str:
    return reverse(f"toko:{name}", args=[store.subdomain, *args])


def _cap(alarm: Alarm, items: list) -> None:
    alarm.items = items[:MAX_ITEMS]
    alarm.more = max(0, len(items) - MAX_ITEMS)


def build_review(store: Store, week_start: date, today: date | None = None) -> Review:
    today = today or timezone.localdate()
    end = week_start + timedelta(days=6)
    review = Review(store=store, start=week_start, end=end, running=end >= today,
                    done=store.weekly_reviews.filter(week_start=week_start).first())
    lo, hi = _bounds(week_start, end)
    sales = Sale.objects.filter(store=store, created_at__gte=lo, created_at__lt=hi)
    done_sales = sales.filter(status=Sale.STATUS_DONE)
    totals = done_sales.aggregate(n=Count("id"), t=Sum("total"), d=Sum("discount"))
    review.sales_count, review.revenue = totals["n"] or 0, totals["t"] or 0

    # 1. Transaksi dibatalkan.
    voids = list(Sale.objects.filter(store=store, status=Sale.STATUS_VOID, voided_at__gte=lo, voided_at__lt=hi)
                 .order_by("voided_at"))
    alarm = Alarm("batal", "Transaksi dibatalkan",
                  "Pembatalan setelah uang diterima adalah cara paling umum menghilangkan penjualan.")
    alarm.count = len(voids)
    alarm.summary = f"{len(voids)} transaksi, {rupiah(sum(s.total for s in voids))}" if voids else ""
    _cap(alarm, [{"text": f"Struk {s.number} · {rupiah(s.total)}",
                  "sub": f"dibuat {_local(s.created_at)} · dibatalkan {_local(s.voided_at)} · alasan: {s.void_reason}",
                  "href": _toko("transaksi-detail", store, s.pk)} for s in voids])
    review.alarms.append(alarm)

    # 2. Diskon besar yang belum disetujui (menunggu / ditolak / transaksi lama tanpa persetujuan).
    pct = store.review_discount_pct
    status = dict(Approval.objects.filter(sale__in=done_sales, kind=Approval.KIND_DISCOUNT)
                  .values_list("sale_id", "status"))
    labels = dict(Approval.STATUSES)
    big = [s for s in done_sales.filter(discount__gt=0).order_by("created_at")
           if s.discount * 100 >= s.subtotal * pct and status.get(s.pk) != Approval.APPROVED]
    alarm = Alarm("diskon", f"Diskon {pct}% atau lebih yang belum Anda setujui",
                  "Diskon besar tetap langsung tersimpan supaya antrian tidak menunggu; yang belum disetujui "
                  "atau ditolak perlu ditanyakan ke kasirnya.")
    alarm.count = len(big)
    discounted = done_sales.filter(discount__gt=0).count()
    alarm.summary = (f"Semua diskon minggu ini: {discounted} transaksi, {rupiah(totals['d'] or 0)}"
                     if discounted else "")
    _cap(alarm, [{"text": f"Struk {s.number} · diskon {rupiah(s.discount)} dari {rupiah(s.subtotal)}",
                  "sub": f"{_local(s.created_at)} · {s.discount_label} · kasir {s.cashier_name}",
                  "flag": labels.get(status.get(s.pk), "").lower(),
                  "href": _toko("transaksi-detail", store, s.pk)} for s in big])
    review.alarms.append(alarm)

    # 2b. Permintaan batal dari kasir yang ditolak / belum diputus.
    asks = list(Approval.objects.filter(store=store, kind=Approval.KIND_VOID, created_at__gte=lo, created_at__lt=hi)
                .exclude(status=Approval.APPROVED).select_related("sale").order_by("created_at"))
    alarm = Alarm("minta-batal", "Permintaan batal ditolak atau belum diputus",
                  "Kasir yang sering minta batal setelah pembeli pergi perlu ditanya; uangnya ke mana?")
    alarm.count = len(asks)
    _cap(alarm, [{"text": f"Struk {a.sale.number} · {rupiah(a.amount)}",
                  "sub": f"{_local(a.created_at)} · kasir {a.requested_by or '-'} · alasan: {a.reason}",
                  "flag": a.get_status_display().lower(),
                  "href": _toko("transaksi-detail", store, a.sale_id)} for a in asks])
    review.alarms.append(alarm)

    moves = StockMove.objects.filter(product__store=store, created_at__gte=lo, created_at__lt=hi).select_related("product")

    # 3. Barang keluar selain penjualan + koreksi.
    outs = list(moves.filter(kind__in=[*StockMove.OUT_KINDS, StockMove.KIND_ADJUST]).order_by("created_at"))
    alarm = Alarm("keluar", "Barang keluar selain penjualan & koreksi stok",
                  "Rusak, hilang, ambil pribadi, dan koreksi adalah tempat selisih biasa \"disembunyikan\".")
    alarm.count = len(outs)
    if outs:
        by_kind = Counter()
        for m in outs:
            by_kind[m.get_kind_display()] += -m.delta
        lost = sum(-m.value for m in outs if m.delta < 0)
        alarm.summary = ", ".join(f"{k} {v}" for k, v in by_kind.items()) + f" · nilai keluar {rupiah(lost)}"
    _cap(alarm, [{"text": f"{m.product.name}: {m.get_kind_display()} {m.delta:+d}",
                  "sub": f"{_local(m.created_at)} · {m.by or '-'}" + (f" · {m.note}" if m.note else ""),
                  "href": _toko("barang-ubah", store, m.product_id)} for m in outs])
    review.alarms.append(alarm)

    # 4. Selisih hitung stok (+ barang yang berulang kali kurang).
    diffs = [m for m in moves.filter(kind=StockMove.KIND_COUNT).exclude(delta=0).exclude(note=START_COUNT_NOTE)
             .order_by("delta", "created_at")]
    repeat_lo, _ = _bounds(week_start - timedelta(weeks=REPEAT_WEEKS - 1), end)
    repeat = {
        row["product"] for row in StockMove.objects.filter(
            product__store=store, kind=StockMove.KIND_COUNT, delta__lt=0, created_at__gte=repeat_lo, created_at__lt=hi,
        ).exclude(note=START_COUNT_NOTE).values("product").annotate(n=Count("id")).filter(n__gte=2)
    }
    alarm = Alarm("selisih", "Selisih saat hitung stok",
                  "Barang yang berkali-kali kurang saat dihitung patut dicek siapa yang memegangnya.")
    alarm.count = len(diffs)
    counts = StockCount.objects.filter(store=store, created_at__gte=lo, created_at__lt=hi).aggregate(
        n=Count("id"), sv=Sum("short_value"))
    if counts["n"]:
        alarm.summary = f"{counts['n']} kali hitung stok · kurang senilai {rupiah(counts['sv'] or 0)}"
    _cap(alarm, [{"text": f"{m.product.name}: tercatat {m.stock_before}, dihitung {m.stock_after} ({m.delta:+d})",
                  "sub": f"{_local(m.created_at)} · nilai {rupiah(abs(m.value))}",
                  "flag": "kurang berulang" if m.product_id in repeat else "",
                  "href": _toko("barang-hitung-hasil", store, m.count_id) if m.count_id else ""} for m in diffs])
    review.alarms.append(alarm)

    # 5. Stok minus (keadaan sekarang).
    minus = list(countable_products(store).filter(track_stock=True, stock__lt=0).order_by("stock")[:200])
    alarm = Alarm("minus", "Stok minus sekarang",
                  "Terjual lebih banyak dari catatan: stok masuk yang tidak dicatat, atau salah pilih barang di kasir.")
    alarm.count = len(minus)
    _cap(alarm, [{"text": f"{p.name}: stok {p.stock}", "sub": "",
                  "href": _toko("barang-hitung", store) + f"?id={p.pk}"} for p in minus])
    review.alarms.append(alarm)

    # 6. Stempel tanpa struk.
    stamps = list(StampEvent.objects.filter(card__store=store, kind=StampEvent.KIND_ADD, sale__isnull=True,
                                            created_at__gte=lo, created_at__lt=hi).select_related("card")
                  .order_by("created_at"))
    alarm = Alarm("stempel", "Stempel diberikan tanpa struk",
                  "Stempel tanpa transaksi bisa diberikan ke nomor sendiri atau teman.")
    alarm.count = len(stamps)
    if stamps:
        per_card = Counter(e.card.phone_masked for e in stamps)
        top, n = per_card.most_common(1)[0]
        alarm.summary = f"{sum(e.amount for e in stamps)} stempel ke {len(per_card)} nomor; terbanyak {top} ({n} kali)"
    _cap(alarm, [{"text": f"{e.card.phone_masked}: +{e.amount} stempel", "sub": f"{_local(e.created_at)} · {e.by or '-'}",
                  "href": _toko("stempel-kartu", store, e.card_id)} for e in stamps])
    review.alarms.append(alarm)

    # 7. Selisih kas saat tutup shift + shift yang tidak ditutup kasir.
    shifts = list(Shift.objects.filter(store=store, opened_at__gte=lo, opened_at__lt=hi).order_by("opened_at"))
    flagged = []
    for sh in shifts:
        if sh.off_limit(store.shift_tolerance):
            flagged.append((sh, f"selisih {_signed(sh.difference)}", "selisih"))
        elif sh.overdue:
            flagged.append((sh, "lebih dari 24 jam belum ditutup", "belum ditutup"))
        elif not sh.is_open and sh.counted_cash is None:
            flagged.append((sh, f"ditutup {sh.closed_by} tanpa hitungan uang", "tanpa hitungan"))
    if shifts or store.require_shift:
        alarm = Alarm("shift", f"Selisih kas lebih dari {rupiah(store.shift_tolerance)} & shift bermasalah",
                      "Uang laci dihitung kasir tanpa melihat angka sistem. Selisih berulang pada orang yang sama "
                      "patut diselidiki.")
        alarm.count = len(flagged)
        closed = [sh for sh in shifts if sh.difference is not None]
        if closed:
            alarm.summary = f"{len(closed)} shift dihitung · total selisih {_signed(sum(sh.difference for sh in closed))}"
        _cap(alarm, [{"text": f"{sh.cashier_name} · {_local(sh.opened_at)}", "sub": text, "flag": flag,
                      "href": _toko("shift-detail", store, sh.pk)} for sh, text, flag in flagged])
        review.alarms.append(alarm)

    # 8. Hitung harian terlewat.
    if store.daily_count_size and countable_products(store).filter(track_stock=True).exists():
        first = max(week_start, timezone.localtime(store.created_at).date())
        last = min(end, today - timedelta(days=1))  # hari ini masih bisa dikerjakan
        counted = {
            timezone.localtime(c).date()
            for c in StockCount.objects.filter(store=store, source=StockCount.SOURCE_DAILY,
                                               created_at__gte=lo, created_at__lt=hi).values_list("created_at", flat=True)
        }
        missed = [first + timedelta(days=i) for i in range((last - first).days + 1)
                  if first + timedelta(days=i) not in counted]
        alarm = Alarm("harian", "Hitung stok harian terlewat",
                      "Hitung acak setiap hari lebih ampuh daripada opname besar: tidak ada yang bisa bersiap.")
        alarm.count = len(missed)
        parts = [f"Dikerjakan {len(counted)} hari"] if counted else []
        if missed:
            parts.append("terlewat: " + ", ".join(date_format(d, "D j/n") for d in missed))
        alarm.summary = " · ".join(parts)
        review.alarms.append(alarm)
    return review


def mark_reviewed(review: Review, note: str, by: str = "pemilik") -> WeeklyReview:
    try:
        with transaction.atomic():
            return WeeklyReview.objects.create(store=review.store, week_start=review.start, findings=review.findings,
                                               note=" ".join((note or "").split())[:300], by=by[:40])
    except IntegrityError:
        return WeeklyReview.objects.get(store=review.store, week_start=review.start)


def review_needed(store: Store, today: date | None = None) -> bool:
    """Minggu lalu belum ditinjau (dan toko sudah ada sebelum minggu itu berakhir). Ringan: dipakai di Dashboard."""
    start = last_week_start(today)
    if timezone.localtime(store.created_at).date() > start + timedelta(days=6):
        return False
    if store.weekly_reviews.filter(week_start=start).exists():
        return False
    lo, hi = _bounds(start, start + timedelta(days=6))
    return store.sales.filter(created_at__gte=lo, created_at__lt=hi).exists()
