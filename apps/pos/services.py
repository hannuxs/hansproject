"""Logika aplikasi kasir: aktivasi pesanan, transaksi, laporan, pembersihan data.

View hanya memanggil fungsi di sini, supaya aturan bisnis ada di satu tempat
dan mudah diuji.
"""
from __future__ import annotations

import logging
import re
import secrets
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import BigIntegerField, Count, Exists, F, Max, OuterRef, Q, Sum
from django.db.models.functions import Cast
from django.utils import timezone

from .models import (
    DELETE_AFTER_DAYS,
    MAX_PRICE,
    MAX_QTY,
    Approval,
    Cashier,
    CashierSession,
    CountPlan,
    Product,
    Sale,
    SaleItem,
    Shift,
    StockCount,
    StockMove,
    Store,
    Subscription,
    add_months,
)

log = logging.getLogger("hans")

MAX_ITEMS_PER_SALE = 200
MAX_PRODUCTS_PER_STORE = 5000
MAX_CATEGORIES_PER_STORE = 100
MAX_COUNT_ITEMS = 200  # barang per sekali hitung stok
START_COUNT_NOTE = "Mulai hitung stok"
CLIENT_KEY_RE = re.compile(r"^[A-Za-z0-9-]{8,40}$")
# Alasan diskon di atas batas (dipilih kasir dengan satu ketukan; "Lainnya" boleh ditulis sendiri).
DISCOUNT_REASONS = [
    "Pelanggan tetap",
    "Barang cacat / hampir kedaluwarsa",
    "Promo toko",
    "Beli banyak (grosir)",
    "Disuruh pemilik",
]
NO_REASON = "(alasan tidak diisi)"


# ---------------------------------------------------------------------------
# Alamat toko
# ---------------------------------------------------------------------------
def subdomain_taken(name: str, *, exclude_store=None, exclude_order=None, exclude_faskes=None) -> bool:
    """Nama sudah dipakai toko lain, puskesmas (apps.faskes), atau sedang dipesan di pesanan yang belum selesai."""
    from apps.faskes.services import faskes_subdomain_taken
    from apps.members.models import Order

    if faskes_subdomain_taken(name, exclude=exclude_faskes):
        return True
    stores = Store.objects.filter(subdomain=name)
    if exclude_store is not None:
        stores = stores.exclude(pk=exclude_store.pk)
    orders = Order.objects.filter(subdomain=name, status__in=Order.OPEN_STATUSES)
    if exclude_order is not None:
        orders = orders.exclude(pk=exclude_order.pk)
    if exclude_store is not None:
        orders = orders.exclude(store=exclude_store)
    return stores.exists() or orders.exists()


# ---------------------------------------------------------------------------
# Aktivasi pesanan (dipanggil saat admin mengubah status pesanan menjadi Aktif)
# ---------------------------------------------------------------------------
class ActivationError(Exception):
    pass


def activation_problem(order, *, approve_subdomain: bool = False) -> str:
    """Pesan kesalahan bila pesanan kasir belum bisa diaktifkan; kosong bila bisa."""
    if order.member_id is None:
        return "Akun pemesan sudah dihapus, jadi pesanan ini tidak bisa diaktifkan."
    if order.is_addon:
        if order.store is None or order.store.state() == Store.STATE_DELETED:
            return "Toko untuk tambahan ini sudah tidak ada."
        return ""
    if order.is_renewal:
        store = order.store
        if store is None or store.state() == Store.STATE_DELETED:
            return "Data toko untuk perpanjangan ini sudah dihapus. Minta pelanggan membuat pesanan baru."
        if approve_subdomain and order.subdomain and subdomain_taken(order.subdomain, exclude_store=store, exclude_order=order):
            return f"Alamat {order.subdomain} sudah dipakai toko lain. Jangan centang 'setujui ganti alamat'."
        return ""
    if not order.subdomain:
        return "Pesanan ini belum punya alamat toko."
    if Store.objects.filter(subdomain=order.subdomain).exists():
        return f"Alamat {order.subdomain} sudah dipakai toko lain. Hubungi pelanggan untuk memilih alamat lain."
    from apps.faskes.services import faskes_subdomain_taken

    if faskes_subdomain_taken(order.subdomain):
        return f"Alamat {order.subdomain} sudah dipakai puskesmas. Hubungi pelanggan untuk memilih alamat lain."
    return ""


def _package_stores(package, fallback: int) -> int:
    return package.outlet_count if package is not None and package.outlet_count else fallback


@transaction.atomic
def activate_order(order, *, approve_subdomain: bool = False) -> Store:
    """Pesanan baru: buat langganan + toko pertama. Perpanjangan: tambah masa aktif SEMUA toko
    di langganan itu (boleh pindah paket & ganti alamat toko yang dipesan). Tambahan: kuota +N."""
    problem = activation_problem(order, approve_subdomain=approve_subdomain)
    if problem:
        raise ActivationError(problem)
    today = timezone.localdate()
    if order.is_addon:
        store = Store.objects.select_related("subscription").get(pk=order.store_id)
        sub = Subscription.objects.select_for_update().get(pk=store.subscription_id)
        sub.extra_stores += order.quantity
        sub.save(update_fields=["extra_stores", "updated_at"])
        order.activated_at = timezone.now()
        log.info("Pesanan %s: langganan #%s mendapat %s toko tambahan.", order.code, sub.pk, order.quantity)
        return store
    if order.is_renewal:
        store = Store.objects.select_for_update().get(pk=order.store_id)
        sub = Subscription.objects.select_for_update().get(pk=store.subscription_id)
        start = sub.active_until if sub.active_until >= today else today
        sub.active_until = add_months(start)
        if order.package_id:
            sub.package = order.package
            sub.package_name = order.package_name
            sub.base_stores = _package_stores(order.package, sub.base_stores)
        sub.save()
        if approve_subdomain and order.subdomain and order.subdomain != store.subdomain:
            log.info("Toko #%s ganti alamat %s -> %s.", store.pk, store.subdomain, order.subdomain)
            store.subdomain = order.subdomain
            store.save(update_fields=["subdomain", "updated_at"])
        enforce_store_limit(sub)
        # Pesanan aktif sebelumnya untuk langganan ini sudah tergantikan.
        type(order).objects.filter(store__subscription=sub, status=order.STATUS_ACTIVE).exclude(pk=order.pk).update(
            status=order.STATUS_DONE
        )
        store.subscription = sub
    else:
        member = order.member
        sub = Subscription.objects.create(
            owner=member,
            package=order.package,
            package_name=order.package_name,
            base_stores=_package_stores(order.package, 1),
            active_until=add_months(today),
        )
        store = Store.objects.create(
            subscription=sub,
            owner=member,
            subdomain=order.subdomain,
            name=(member.business_name or member.display_name)[:60],
        )
        order.store = store
    order.activated_at = timezone.now()
    log.info("Pesanan %s diaktifkan: toko #%s aktif sampai %s.", order.code, store.pk, store.subscription.active_until)
    return store


def outlet_addon():
    """Harga "Tambah toko" dari daftar Biaya Tambahan (panel)."""
    from apps.content.models import AddOn

    return AddOn.objects.filter(group=AddOn.GROUP_OUTLET, is_active=True).order_by("order", "pk").first()


@dataclass
class Quote:
    amount: int
    text: str
    package_price: int = 0
    extra_count: int = 0
    extra_price: int = 0


def renewal_quote(store: Store, package) -> Quote:
    """Biaya perpanjangan 1 bulan: harga paket + toko tambahan yang sudah dibeli di langganan ini."""
    from apps.core.formatting import rupiah

    addon = outlet_addon()
    extra = store.subscription.extra_stores
    extra_price = addon.price * extra if addon and extra else 0
    amount = package.price + extra_price
    if not extra_price:
        return Quote(amount, package.price_text, package.price)
    text = f"{rupiah(amount)}/bulan (Paket {package.name} {rupiah(package.price)} + {extra} toko tambahan {rupiah(extra_price)})"
    return Quote(amount, text, package.price, extra, extra_price)


def enforce_store_limit(sub: Subscription) -> list[Store]:
    """Bila kuota turun (mis. Tumbuh -> Tunas), toko terbaru di atas batas dinonaktifkan (data tetap ada)."""
    active = list(sub.stores.filter(is_active=True).order_by("created_at", "pk"))
    over = active[sub.store_limit :]
    if over:
        Store.objects.filter(pk__in=[s.pk for s in over]).update(is_active=False)
        CashierSession.objects.filter(cashier__store__in=over).delete()
    return over


class StoreError(Exception):
    pass


@transaction.atomic
def create_store(sub: Subscription, *, name: str, subdomain: str) -> Store:
    """Toko baru dari sisa kuota langganan: subdomain sendiri, data kosong."""
    sub = Subscription.objects.select_for_update().get(pk=sub.pk)
    if not sub.can_edit:
        raise StoreError("Langganan sedang terkunci. Perpanjang dulu untuk menambah toko.")
    if sub.stores_free <= 0:
        raise StoreError("Kuota toko di langganan ini sudah penuh.")
    if subdomain_taken(subdomain):
        raise StoreError("Alamat ini sudah dipakai. Coba nama lain.")
    store = Store.objects.create(subscription=sub, owner_id=sub.owner_id, subdomain=subdomain, name=name)
    log.info("Langganan #%s: toko baru #%s (%s).", sub.pk, store.pk, subdomain)
    return store


def set_store_active(store: Store, active: bool) -> None:
    """Aktifkan / nonaktifkan toko. Mengaktifkan perlu sisa kuota."""
    if store.is_active == active:
        return
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=store.subscription_id)
        if active and sub.stores_free <= 0:
            raise StoreError("Kuota toko penuh. Nonaktifkan toko lain, beli toko tambahan, atau naik paket.")
        store.is_active = active
        store.save(update_fields=["is_active", "updated_at"])
        if not active:
            CashierSession.objects.filter(cashier__store=store).delete()


# ---------------------------------------------------------------------------
# Transaksi kasir
# ---------------------------------------------------------------------------
class CheckoutError(Exception):
    pass


@dataclass
class CheckoutResult:
    sale: Sale
    duplicate: bool = False


def _int(value, name: str, *, low: int = 0, high: int = MAX_PRICE) -> int:
    if isinstance(value, bool):
        raise CheckoutError(f"Isian {name} tidak valid.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise CheckoutError(f"Isian {name} tidak valid.") from None
    if not low <= number <= high:
        raise CheckoutError(f"Isian {name} di luar batas.")
    return number


def checkout(cashier: Cashier, payload: dict) -> CheckoutResult:
    """Simpan satu transaksi. Harga & total SELALU dihitung ulang dari database."""
    if not isinstance(payload, dict):
        raise CheckoutError("Data transaksi tidak valid.")
    store = cashier.store
    key = str(payload.get("key") or "")
    if not CLIENT_KEY_RE.fullmatch(key):
        raise CheckoutError("Kode transaksi tidak valid. Muat ulang halaman kasir.")
    existing = Sale.objects.filter(store=store, client_key=key).first()
    if existing:
        return CheckoutResult(existing, duplicate=True)

    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise CheckoutError("Keranjang masih kosong.")
    if len(raw_items) > MAX_ITEMS_PER_SALE:
        raise CheckoutError("Terlalu banyak jenis barang dalam satu transaksi.")
    quantities: dict[int, int] = defaultdict(int)
    for row in raw_items:
        if not isinstance(row, dict):
            raise CheckoutError("Data barang tidak valid.")
        quantities[_int(row.get("id"), "barang", low=1, high=2**62)] += _int(row.get("qty"), "jumlah", low=1, high=MAX_QTY)
    if any(qty > MAX_QTY for qty in quantities.values()):
        raise CheckoutError(f"Jumlah satu barang maksimal {MAX_QTY}.")

    products = {p.pk: p for p in Product.objects.filter(store=store, pk__in=quantities.keys(), is_active=True)}
    if len(products) != len(quantities):
        raise CheckoutError("Ada barang yang sudah tidak dijual atau harganya berubah. Muat ulang daftar barang.")

    lines = [(products[pk], qty, products[pk].price * qty) for pk, qty in quantities.items()]
    subtotal = sum(line_total for _, _, line_total in lines)
    if subtotal > MAX_PRICE:
        raise CheckoutError("Total transaksi terlalu besar.")

    discount_type = str(payload.get("discount_type") or "")
    discount_value = 0
    discount = 0
    if discount_type == Sale.DISCOUNT_AMOUNT:
        discount_value = _int(payload.get("discount_value"), "diskon")
        if discount_value > subtotal:
            raise CheckoutError("Diskon lebih besar dari total belanja.")
        discount = discount_value
    elif discount_type == Sale.DISCOUNT_PERCENT:
        discount_value = _int(payload.get("discount_value"), "diskon", high=100)
        discount = subtotal * discount_value // 100
    elif discount_type:
        raise CheckoutError("Jenis diskon tidak dikenal.")
    if discount == 0:
        discount_type, discount_value = "", 0
    total = subtotal - discount
    needs_approval = discount_needs_approval(store, subtotal, discount)
    discount_reason = _clean_text(payload.get("discount_reason"), 120) or NO_REASON

    method = str(payload.get("method") or "")
    if method not in Sale.METHOD_KEYS:
        raise CheckoutError("Pilih cara bayar.")
    if method == Sale.METHOD_CASH:
        paid = _int(payload.get("paid"), "uang diterima")
        if paid < total:
            raise CheckoutError("Uang yang diterima kurang dari total belanja.")
    else:
        paid = total

    try:
        with transaction.atomic():
            seq = Store.objects.select_for_update().values_list("sale_seq", flat=True).get(pk=store.pk) + 1
            Store.objects.filter(pk=store.pk).update(sale_seq=seq)
            sale = Sale.objects.create(
                store=store,
                cashier=cashier,
                cashier_name=cashier.username,
                shift=_shift_for_sale(cashier),
                number=f"{seq:05d}",
                client_key=key,
                subtotal=subtotal,
                discount_type=discount_type,
                discount_value=discount_value,
                discount=discount,
                total=total,
                paid=paid,
                change=paid - total,
                method=method,
            )
            SaleItem.objects.bulk_create(
                [
                    SaleItem(sale=sale, product=product, name=product.name, price=product.price, qty=qty, line_total=line_total)
                    for product, qty, line_total in lines
                ]
            )
            _move_stock([(product, -qty) for product, qty, _ in lines if product.track_stock], StockMove.KIND_SALE,
                        sale=sale, by=cashier.username)
            if needs_approval:
                # Tidak menunggu pemilik: transaksi sudah sah, pemilik memutuskan belakangan.
                Approval.objects.create(store=store, sale=sale, kind=Approval.KIND_DISCOUNT, reason=discount_reason,
                                        amount=discount, cashier=cashier, requested_by=cashier.username)
    except IntegrityError:
        # Tombol Bayar terkirim dua kali bersamaan: pakai transaksi yang sudah tersimpan.
        existing = Sale.objects.filter(store=store, client_key=key).first()
        if existing is None:
            raise
        return CheckoutResult(existing, duplicate=True)
    return CheckoutResult(sale)


def _clean_text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def discount_needs_approval(store: Store, subtotal: int, discount: int) -> bool:
    """Diskon >= batas toko (persen dari subtotal) perlu persetujuan pemilik, SESUDAH transaksi."""
    return discount > 0 and discount * 100 >= subtotal * store.review_discount_pct


def _shift_for_sale(cashier: Cashier) -> Shift | None:
    """Shift kasir yang sedang buka. Bila toko mewajibkan shift tetapi belum dibuka (mis. ditutup pemilik
    di tengah hari), shift dibuka otomatis supaya pembayaran TIDAK pernah tertahan."""
    shift = open_shift_of(cashier)
    if shift is None and cashier.store.require_shift:
        shift = Shift.objects.create(store=cashier.store, cashier=cashier, cashier_name=cashier.username,
                                     opened_by=Shift.BY_SYSTEM, note="Dibuka otomatis saat transaksi (modal tidak diisi)")
    return shift


def _move_stock(changes: list[tuple[Product, int]], kind: str, *, sale: Sale | None = None, by: str = "",
                note: str = "") -> None:
    """Ubah stok beberapa barang (atomik, F() supaya aman saat dua kasir menjual bersamaan) + catat riwayatnya."""
    for product, delta in sorted(changes, key=lambda c: c[0].pk):  # urutan tetap: hindari deadlock
        if not delta:
            continue
        Product.objects.filter(pk=product.pk).update(stock=F("stock") + delta)
        after = Product.objects.filter(pk=product.pk).values_list("stock", flat=True).first()
        StockMove.objects.create(product=product, kind=kind, delta=delta, stock_after=after or 0, sale=sale,
                                 unit_price=product.price, by=by[:40], note=note[:120])


def adjust_stock(product: Product, *, delta: int = 0, set_to: int | None = None, kind: str = StockMove.KIND_IN,
                 note: str = "", by: str = "pemilik") -> Product:
    """Stok masuk (+), keluar dengan alasan (-), atau koreksi ke angka tertentu."""
    with transaction.atomic():
        current = Product.objects.select_for_update().values_list("stock", flat=True).get(pk=product.pk)
        if set_to is not None:
            delta = set_to - current
            kind = StockMove.KIND_ADJUST
        if delta:
            _move_stock([(product, delta)], kind, by=by, note=note)
    product.refresh_from_db(fields=["stock"])
    return product


# ---------------------------------------------------------------------------
# Arsip barang: catatan tidak pernah dihapus
# ---------------------------------------------------------------------------
def product_has_history(product: Product) -> bool:
    return product.stock_moves.exists() or SaleItem.objects.filter(product=product).exists()


def remove_product(product: Product) -> str:
    """Hapus barang. Barang yang sudah pernah terjual / punya riwayat stok diarsipkan, bukan dihapus,
    supaya jejaknya tidak hilang. Hasil: "arsip" atau "hapus"."""
    if product_has_history(product):
        product.archived_at = timezone.now()
        product.is_active = False
        product.save(update_fields=["archived_at", "is_active", "updated_at"])
        return "arsip"
    product.delete()
    return "hapus"


def restore_product(product: Product) -> None:
    product.archived_at = None
    product.is_active = True
    product.save(update_fields=["archived_at", "is_active", "updated_at"])


# ---------------------------------------------------------------------------
# Hitung stok buta (penghitung tidak melihat angka sistem) + pilihan acak
# ---------------------------------------------------------------------------
def countable_products(store: Store):
    return store.products.filter(is_active=True, archived_at__isnull=True)


def pick_for_count(store: Store, n: int, now: datetime | None = None) -> list[int]:
    """Pilih ``n`` barang (yang dihitung stoknya) secara acak untuk dihitung hari ini.

    Acak berbobot (Efraimidis-Spirakis): barang mahal dan yang lama/belum pernah dihitung lebih
    sering terpilih, tetapi setiap barang tetap mungkin muncul, jadi tidak bisa ditebak & disiapkan.
    """
    now = now or timezone.now()
    rows = (
        countable_products(store).filter(track_stock=True)
        .annotate(last=Max("stock_moves__created_at", filter=Q(stock_moves__kind=StockMove.KIND_COUNT)))
        .values_list("pk", "price", "last")
    )
    rng = secrets.SystemRandom()
    keyed = []
    for pk, price, last in rows:
        weight = (price + 1000) ** 0.5
        if last is None:
            weight *= 3
        else:
            days = (now - last).total_seconds() / 86400
            weight *= 0.1 if days < 3 else 1 + min(days, 30) / 10
        keyed.append((rng.random() ** (1 / weight), pk))
    keyed.sort(reverse=True)
    return [pk for _, pk in keyed[:n]]


def daily_plan(store: Store, today: date | None = None, *, create: bool = True) -> CountPlan | None:
    """Daftar hitung stok hari ini. Dibuat (diacak) sekali saat pertama dibuka, lalu tetap seharian."""
    if not store.daily_count_size:
        return None
    today = today or timezone.localdate()
    plan = CountPlan.objects.filter(store=store, day=today).first()
    if plan or not create:
        return plan
    ids = pick_for_count(store, store.daily_count_size)
    if not ids:
        return None
    try:
        with transaction.atomic():
            return CountPlan.objects.create(store=store, day=today, product_ids=",".join(map(str, ids)))
    except IntegrityError:  # dibuka bersamaan di dua perangkat
        return CountPlan.objects.get(store=store, day=today)


def record_count(store: Store, counts: dict[int, int], *, source: str = StockCount.SOURCE_PICK,
                 by: str = "pemilik", plan: CountPlan | None = None) -> StockCount:
    """Simpan hasil hitung fisik. Stok disetel ke hasil hitung; selisihnya tercatat (jumlah & nilai).

    Barang yang belum "hitung stok" mulai dihitung dari angka ini (tidak dianggap selisih).
    Angka sistem dibaca saat disimpan, jadi penjualan selama menghitung bisa ikut menjadi selisih:
    hitung saat toko sepi.
    """
    with transaction.atomic():
        products = list(
            countable_products(store).select_for_update().filter(pk__in=list(counts)[:MAX_COUNT_ITEMS]).order_by("pk")
        )
        sc = StockCount.objects.create(store=store, source=source, by=by[:40], plan=plan)
        for p in products:
            counted = counts[p.pk]
            started = not p.track_stock
            before = p.stock if p.track_stock else 0
            delta = counted - p.stock
            p.stock, p.track_stock = counted, True
            p.save(update_fields=["stock", "track_stock", "updated_at"])
            StockMove.objects.create(product=p, kind=StockMove.KIND_COUNT, delta=delta, stock_after=counted,
                                     unit_price=p.price, count=sc, by=by[:40],
                                     note=START_COUNT_NOTE if started else "")
            sc.items += 1
            diff = 0 if started else counted - before
            if diff:
                sc.mismatched += 1
            if diff < 0:
                sc.short_qty += -diff
                sc.short_value += -diff * p.price
            elif diff > 0:
                sc.over_qty += diff
                sc.over_value += diff * p.price
        sc.save()
    return sc


@dataclass
class StockReport:
    rows: list = field(default_factory=list)  # [{"kind", "label", "gain", "qty", "value"}] barang keluar bukan dijual
    counts: int = 0
    short_qty: int = 0
    short_value: int = 0
    over_qty: int = 0
    over_value: int = 0



def stock_moves_in_range(store: Store, start: date, end: date):
    lo, hi = _bounds(start, end)
    return StockMove.objects.filter(product__store=store, created_at__gte=lo, created_at__lt=hi)


def build_stock_report(store: Store, start: date, end: date) -> StockReport:
    """Rekap barang keluar selain penjualan (per alasan) + hasil hitung stok, untuk tinjauan pemilik."""
    report = StockReport()
    labels = dict(StockMove.KINDS)
    moves = stock_moves_in_range(store, start, end)
    sums = (
        moves.filter(kind__in=[*StockMove.OUT_KINDS, StockMove.KIND_ADJUST])
        .values("kind").annotate(qty=Sum("delta"), value=Sum(F("delta") * Cast("unit_price", BigIntegerField())))
    )
    order = {k: i for i, k in enumerate([*StockMove.OUT_KINDS, StockMove.KIND_ADJUST])}
    for row in sorted(sums, key=lambda r: order[r["kind"]]):
        if row["qty"]:
            # Jumlah keluar positif; "gain" = justru bertambah (mis. koreksi ke atas).
            report.rows.append({"kind": row["kind"], "label": labels[row["kind"]], "gain": row["qty"] > 0,
                                "qty": abs(row["qty"]), "value": abs(row["value"] or 0)})
    lo, hi = _bounds(start, end)
    counts = StockCount.objects.filter(store=store, created_at__gte=lo, created_at__lt=hi)
    totals = counts.aggregate(n=Count("id"), sq=Sum("short_qty"), sv=Sum("short_value"),
                              oq=Sum("over_qty"), ov=Sum("over_value"))
    report.counts = totals["n"] or 0
    report.short_qty, report.short_value = totals["sq"] or 0, totals["sv"] or 0
    report.over_qty, report.over_value = totals["oq"] or 0, totals["ov"] or 0
    return report


def void_sale(sale: Sale, reason: str, by: str = "pemilik") -> None:
    reason = " ".join((reason or "").split())[:200]
    if len(reason) < 3:
        raise CheckoutError("Tulis alasan pembatalan.")
    if sale.is_void:
        return
    sale.status = Sale.STATUS_VOID
    sale.void_reason = reason
    sale.voided_at = timezone.now()
    with transaction.atomic():
        sale.save(update_fields=["status", "void_reason", "voided_at"])
        # Stok barang dari transaksi ini dikembalikan (hanya yang memang dikurangi saat terjual).
        sold = sale.stock_moves.filter(kind=StockMove.KIND_SALE).select_related("product")
        _move_stock([(m.product, -m.delta) for m in sold], StockMove.KIND_VOID, sale=sale, by=by,
                    note=f"Transaksi {sale.number} dibatalkan")
        # Permintaan batal dari kasir (bila ada) ikut selesai.
        sale.approvals.filter(kind=Approval.KIND_VOID, status=Approval.PENDING).update(
            status=Approval.APPROVED, decided_at=sale.voided_at, decided_by=by[:40])
    from . import stamps

    stamps.revoke_for_sale(sale)  # stempel dari transaksi yang dibatalkan ikut ditarik


# ---------------------------------------------------------------------------
# Persetujuan pemilik (sesudah kejadian; antrian tidak pernah menunggu)
# ---------------------------------------------------------------------------
class ApprovalError(Exception):
    pass


VOID_REQUEST_DAYS = 2  # kasir bisa mengajukan batal untuk transaksi hari ini & kemarin


def request_void(sale: Sale, cashier: Cashier, reason: str) -> Approval:
    """Kasir mengajukan pembatalan. Transaksi TETAP tercatat sampai pemilik menyetujui."""
    reason = _clean_text(reason, 200)
    if len(reason) < 3:
        raise ApprovalError("Tulis alasan pembatalan (minimal 3 huruf).")
    if sale.is_void:
        raise ApprovalError("Transaksi ini sudah dibatalkan.")
    if sale.cashier_id != cashier.pk:
        raise ApprovalError("Hanya kasir yang membuat transaksi ini yang bisa mengajukan pembatalan.")
    if timezone.localtime(sale.created_at).date() < timezone.localdate() - timedelta(days=VOID_REQUEST_DAYS - 1):
        raise ApprovalError("Transaksi ini sudah lewat. Minta pemilik toko membatalkannya.")
    try:
        with transaction.atomic():
            return Approval.objects.create(store=sale.store, sale=sale, kind=Approval.KIND_VOID, reason=reason,
                                           amount=sale.total, cashier=cashier, requested_by=cashier.username)
    except IntegrityError:
        raise ApprovalError("Pembatalan transaksi ini sudah pernah diajukan.") from None


def decide(approval: Approval, approve: bool, note: str = "", by: str = "pemilik") -> Approval:
    """Pemilik menyetujui / menolak. Setuju batal = transaksi dibatalkan (stok & stempel kembali)."""
    if not approval.is_pending:
        return approval
    note = _clean_text(note, 200)
    if approval.kind == Approval.KIND_VOID and approve:
        void_sale(approval.sale, f"Diajukan kasir {approval.requested_by}: {approval.reason}", by=by)
        approval.refresh_from_db()
        if note:
            Approval.objects.filter(pk=approval.pk).update(note=note)
            approval.note = note
        return approval
    approval.status = Approval.APPROVED if approve else Approval.REJECTED
    approval.decided_at = timezone.now()
    approval.decided_by = by[:40]
    approval.note = note
    approval.save(update_fields=["status", "decided_at", "decided_by", "note"])
    return approval


def pending_approvals(store: Store):
    return store.approvals.filter(status=Approval.PENDING)


# ---------------------------------------------------------------------------
# Shift kasir + setoran hitung buta
# ---------------------------------------------------------------------------
class ShiftError(Exception):
    pass


def open_shift_of(cashier: Cashier) -> Shift | None:
    return Shift.objects.filter(cashier=cashier, closed_at__isnull=True).order_by("-opened_at").first()


def open_shift(cashier: Cashier, opening_cash: int) -> Shift:
    with transaction.atomic():
        Cashier.objects.select_for_update().filter(pk=cashier.pk).first()  # cegah dua shift dibuka bersamaan
        if open_shift_of(cashier):
            raise ShiftError("Shift Anda masih buka. Tutup dulu sebelum membuka shift baru.")
        return Shift.objects.create(store=cashier.store, cashier=cashier, cashier_name=cashier.username,
                                    opening_cash=opening_cash)


def shift_totals(shift: Shift) -> dict:
    """Angka sistem untuk satu shift (hanya untuk pemilik)."""
    done = shift.sales.filter(status=Sale.STATUS_DONE)
    agg = done.aggregate(n=Count("id"), cash=Sum("total", filter=Q(method=Sale.METHOD_CASH)),
                         other=Sum("total", filter=~Q(method=Sale.METHOD_CASH)))
    cash = agg["cash"] or 0
    return {"count": agg["n"] or 0, "cash": cash, "noncash": agg["other"] or 0, "expected": shift.opening_cash + cash}


def close_shift(shift: Shift, counted_cash: int | None, note: str = "", by: str = Shift.BY_CASHIER) -> Shift:
    """Tutup shift. ``counted_cash`` = uang laci yang dihitung kasir TANPA melihat angka sistem
    (None bila ditutup pemilik tanpa hitungan). Selisih hanya ditampilkan ke pemilik."""
    with transaction.atomic():
        shift = Shift.objects.select_for_update().get(pk=shift.pk)
        if not shift.is_open:
            raise ShiftError("Shift ini sudah ditutup.")
        t = shift_totals(shift)
        shift.closed_at = timezone.now()
        shift.closed_by = by
        shift.sales_count, shift.cash_total, shift.noncash_total = t["count"], t["cash"], t["noncash"]
        shift.expected_cash = t["expected"]
        shift.counted_cash = counted_cash
        shift.difference = None if counted_cash is None else counted_cash - t["expected"]
        shift.note = _clean_text(note, 200) or shift.note
        shift.save()
    return shift


def check_shift(shift: Shift, note: str) -> Shift:
    shift.checked_at = timezone.now()
    shift.owner_note = _clean_text(note, 200)
    shift.save(update_fields=["checked_at", "owner_note"])
    return shift


# ---------------------------------------------------------------------------
# Laporan
# ---------------------------------------------------------------------------
PERIODS = [
    ("hari-ini", "Hari ini"),
    ("kemarin", "Kemarin"),
    ("7-hari", "7 hari terakhir"),
    ("bulan-ini", "Bulan ini"),
    ("bulan-lalu", "Bulan lalu"),
]
MAX_RANGE_DAYS = 366


def period_range(key: str, today: date | None = None) -> tuple[date, date]:
    today = today or timezone.localdate()
    if key == "kemarin":
        day = today - timedelta(days=1)
        return day, day
    if key == "7-hari":
        return today - timedelta(days=6), today
    if key == "bulan-ini":
        return today.replace(day=1), today
    if key == "bulan-lalu":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    return today, today


def parse_range(params, today: date | None = None) -> tuple[str, date, date]:
    """Ambil periode dari ?periode=... atau ?dari=YYYY-MM-DD&sampai=YYYY-MM-DD."""
    today = today or timezone.localdate()
    try:
        start = date.fromisoformat(params.get("dari", ""))
        end = date.fromisoformat(params.get("sampai", ""))
    except ValueError:
        key = params.get("periode", "hari-ini")
        key = key if key in dict(PERIODS) else "hari-ini"
        return (key, *period_range(key, today))
    if end < start:
        start, end = end, start
    end = min(end, today)
    start = max(start, end - timedelta(days=MAX_RANGE_DAYS - 1))
    return "pilih", start, end


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    tz = timezone.get_current_timezone()
    return (
        timezone.make_aware(datetime.combine(start, time.min), tz),
        timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), tz),
    )


def sales_in_range(store: Store, start: date, end: date):
    lo, hi = _bounds(start, end)
    return Sale.objects.filter(store=store, created_at__gte=lo, created_at__lt=hi)


@dataclass
class Report:
    start: date
    end: date
    count: int = 0
    revenue: int = 0
    discount: int = 0
    void_count: int = 0
    average: int = 0
    by_method: list = field(default_factory=list)
    by_day: list = field(default_factory=list)
    top_products: list = field(default_factory=list)


def build_report(store: Store, start: date, end: date) -> Report:
    base = sales_in_range(store, start, end)
    done = base.filter(status=Sale.STATUS_DONE)
    totals = done.aggregate(count=Count("id"), revenue=Sum("total"), discount=Sum("discount"))
    report = Report(
        start=start,
        end=end,
        count=totals["count"] or 0,
        revenue=totals["revenue"] or 0,
        discount=totals["discount"] or 0,
        void_count=base.filter(status=Sale.STATUS_VOID).count(),
    )
    report.average = report.revenue // report.count if report.count else 0
    labels = dict(Sale.METHODS)
    report.by_method = [
        {"label": labels.get(row["method"], row["method"]), "count": row["count"], "total": row["total"] or 0}
        for row in done.values("method").annotate(count=Count("id"), total=Sum("total")).order_by("-total")
    ]
    # Per hari dihitung di Python: tidak bergantung pada tabel zona waktu MariaDB.
    days: dict[date, list[int]] = {}
    for created_at, total in done.values_list("created_at", "total"):
        day = timezone.localtime(created_at).date()
        bucket = days.setdefault(day, [0, 0])
        bucket[0] += 1
        bucket[1] += total
    if (end - start).days <= 62:
        report.by_day = [
            {"day": start + timedelta(days=i), "count": days.get(start + timedelta(days=i), [0, 0])[0],
             "total": days.get(start + timedelta(days=i), [0, 0])[1]}
            for i in range((end - start).days + 1)
        ]
    else:
        report.by_day = [{"day": d, "count": v[0], "total": v[1]} for d, v in sorted(days.items())]
    report.top_products = list(
        SaleItem.objects.filter(sale__in=done)
        .values("name")
        .annotate(qty=Sum("qty"), total=Sum("line_total"))
        .order_by("-qty", "name")[:10]
    )
    return report


def build_cashier_report(store: Store, start: date, end: date) -> list[dict]:
    """Per kasir (berdasarkan nama pengguna saat transaksi): penjualan, diskon, pembatalan, shift."""
    lo, hi = _bounds(start, end)
    rows: dict[str, dict] = {}

    def row(name: str) -> dict:
        return rows.setdefault(name or "-", {
            "name": name or "-", "count": 0, "revenue": 0, "discount_count": 0, "discount": 0,
            "approval_pending": 0, "approval_rejected": 0, "void_count": 0, "void_total": 0, "void_requests": 0,
            "shifts": 0, "shift_diff": 0, "shift_off": 0,
        })

    base = sales_in_range(store, start, end)
    for r in base.filter(status=Sale.STATUS_DONE).values("cashier_name").annotate(
            n=Count("id"), t=Sum("total"), dn=Count("id", filter=Q(discount__gt=0)), d=Sum("discount")):
        x = row(r["cashier_name"])
        x["count"], x["revenue"], x["discount_count"], x["discount"] = r["n"], r["t"] or 0, r["dn"], r["d"] or 0
    for r in base.filter(status=Sale.STATUS_VOID).values("cashier_name").annotate(n=Count("id"), t=Sum("total")):
        x = row(r["cashier_name"])
        x["void_count"], x["void_total"] = r["n"], r["t"] or 0
    approvals = store.approvals.filter(created_at__gte=lo, created_at__lt=hi)
    for r in approvals.values("requested_by").annotate(
            p=Count("id", filter=Q(status=Approval.PENDING)), rj=Count("id", filter=Q(status=Approval.REJECTED)),
            v=Count("id", filter=Q(kind=Approval.KIND_VOID))):
        x = row(r["requested_by"])
        x["approval_pending"], x["approval_rejected"], x["void_requests"] = r["p"], r["rj"], r["v"]
    for sh in store.shifts.filter(closed_at__gte=lo, closed_at__lt=hi):
        x = row(sh.cashier_name)
        x["shifts"] += 1
        if sh.difference is not None:
            x["shift_diff"] += sh.difference
            x["shift_off"] += int(sh.off_limit(store.shift_tolerance))
    return sorted(rows.values(), key=lambda x: (-x["revenue"], x["name"]))


# ---------------------------------------------------------------------------
# Pembersihan data toko yang tidak diperpanjang
# ---------------------------------------------------------------------------
def subscriptions_due_for_deletion(today: date | None = None):
    """Masa aktif habis lebih dari 30 hari, kecuali sedang ada perpanjangan yang buktinya dicek admin."""
    from apps.members.models import Order

    today = today or timezone.localdate()
    pending = Order.objects.filter(
        store__subscription=OuterRef("pk"), status__in=(Order.STATUS_CHECKING, Order.STATUS_PROCESS)
    )
    return (
        Subscription.objects.filter(active_until__lt=today - timedelta(days=DELETE_AFTER_DAYS))
        .annotate(has_pending=Exists(pending))
        .filter(has_pending=False)
        .prefetch_related("stores")
    )


def delete_expired_stores(today: date | None = None) -> list[str]:
    """Hapus permanen langganan yang tidak diperpanjang, beserta SEMUA tokonya."""
    deleted = []
    for sub in subscriptions_due_for_deletion(today):
        hosts = [store.subdomain for store in sub.stores.all()]
        with transaction.atomic():
            sub.delete()
        log.info("Langganan #%s (%s) dihapus permanen (masa aktif habis lebih dari %s hari).",
                 sub.pk, ", ".join(hosts) or "-", DELETE_AFTER_DAYS)
        deleted.extend(hosts)
    CashierSession.objects.filter(expires_at__lt=timezone.now()).delete()
    return deleted


# ---------------------------------------------------------------------------
# Dashboard pelanggan: ringkasan SEMUA toko milik satu pelanggan
# ---------------------------------------------------------------------------
@dataclass
class Overview:
    stores: list = field(default_factory=list)
    today: dict = field(default_factory=dict)
    yesterday: dict = field(default_factory=dict)
    week: dict = field(default_factory=dict)
    month: dict = field(default_factory=dict)
    trend: list = field(default_factory=list)
    trend_peak: int = 0
    rows: list = field(default_factory=list)
    top_products: list = field(default_factory=list)
    recent: list = field(default_factory=list)
    alerts: list = field(default_factory=list)


def _totals(qs) -> dict:
    agg = qs.aggregate(count=Count("id"), revenue=Sum("total"))
    count, revenue = agg["count"] or 0, agg["revenue"] or 0
    return {"count": count, "revenue": revenue, "average": revenue // count if count else 0}


def overview(stores, today: date | None = None, trend_days: int = 14) -> Overview:
    from .review import review_needed  # review.py memakai modul ini

    today = today or timezone.localdate()
    stores = [s for s in stores if s.state(today) != Store.STATE_DELETED]
    data = Overview(stores=stores)
    if not stores:
        return data
    done = Sale.objects.filter(store__in=stores, status=Sale.STATUS_DONE)

    def between(start: date, end: date):
        lo, hi = _bounds(start, end)
        return done.filter(created_at__gte=lo, created_at__lt=hi)

    month_start = today.replace(day=1)
    data.today = _totals(between(today, today))
    data.yesterday = _totals(between(today - timedelta(days=1), today - timedelta(days=1)))
    data.week = _totals(between(today - timedelta(days=6), today))
    data.month = _totals(between(month_start, today))

    # Tren harian (dihitung di Python, tanpa tabel zona waktu MariaDB).
    start = today - timedelta(days=trend_days - 1)
    days: dict[date, int] = {}
    for created_at, total in between(start, today).values_list("created_at", "total"):
        day = timezone.localtime(created_at).date()
        days[day] = days.get(day, 0) + total
    data.trend = [{"day": start + timedelta(days=i), "total": days.get(start + timedelta(days=i), 0)} for i in range(trend_days)]
    data.trend_peak = max((d["total"] for d in data.trend), default=0)

    # Per toko: hari ini & bulan ini.
    def per_store(qs) -> dict[int, tuple[int, int]]:
        return {r["store"]: (r["n"], r["t"] or 0) for r in qs.values("store").annotate(n=Count("id"), t=Sum("total"))}

    today_map = per_store(between(today, today))
    month_map = per_store(between(month_start, today))
    for store in stores:
        data.rows.append({
            "store": store,
            "today_count": today_map.get(store.pk, (0, 0))[0],
            "today_total": today_map.get(store.pk, (0, 0))[1],
            "month_count": month_map.get(store.pk, (0, 0))[0],
            "month_total": month_map.get(store.pk, (0, 0))[1],
        })

    data.top_products = list(
        SaleItem.objects.filter(sale__in=between(month_start, today))
        .values("name", "sale__store__name")
        .annotate(qty=Sum("qty"), total=Sum("line_total"))
        .order_by("-qty", "name")[:5]
    )
    data.recent = list(done.select_related("store").order_by("-created_at")[:6])

    # Masa aktif berlaku per langganan: cukup satu peringatan per langganan.
    seen: set[int] = set()
    with_cashier = set(Cashier.objects.filter(store__in=stores).values_list("store_id", flat=True))
    waiting = {r["store"]: r["n"] for r in Approval.objects.filter(store__in=stores, status=Approval.PENDING)
               .values("store").annotate(n=Count("id"))}
    for store in stores:
        sub = store.subscription
        if sub.pk not in seen:
            seen.add(sub.pk)
            state = sub.state(today)
            label = f"Paket {sub.package_name}"
            if state == Store.STATE_GRACE:
                data.alerts.append((store, label, "wait", f"Masa aktif habis. Kasir masih jalan sampai {sub.grace_until:%d/%m/%Y}."))
            elif state == Store.STATE_LOCKED:
                data.alerts.append((store, label, "off", f"Kasir terkunci. Data dihapus setelah {sub.delete_on:%d/%m/%Y} bila tidak diperpanjang."))
            elif state == Store.STATE_SUSPENDED:
                data.alerts.append((store, label, "off", "Langganan ditangguhkan admin. Lihat catatan di halaman toko."))
            elif sub.days_left <= 7:
                data.alerts.append((store, label, "wait", f"Masa aktif tinggal {sub.days_left} hari."))
        if store.is_active and store.pk not in with_cashier:
            data.alerts.append((store, store.name, "wait", "Belum ada akun kasir. Buat di menu Kasir."))
        if waiting.get(store.pk):
            data.alerts.append((store, "Persetujuan", "wait",
                                f"{waiting[store.pk]} diskon/pembatalan dari kasir menunggu keputusan Anda."))
        if store.is_active and review_needed(store, today):
            data.alerts.append((store, "Tinjauan", "wait", "Tinjauan mingguan belum dibuka. Luangkan 15 menit di Ringkasan toko."))
    return data
