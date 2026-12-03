"""Kartu stempel toko (program loyalitas).

- Pemilik toko mengatur jumlah stempel untuk 1 hadiah dan hadiahnya (StampProgram).
- Kasir memberi stempel dengan nomor HP pelanggan: setelah transaksi (1 stempel, tercatat ke struknya)
  atau dari menu Stempel. Satu transaksi hanya bisa diberi stempel sekali; ada batas stempel per nomor per hari.
- Pelanggan memindai QR toko -> <toko>.hansproject.app/stempel/ -> mengisi nomor HP -> melihat stempelnya.
- Stempel tidak hangus. Bila stempel >= jumlah yang dibutuhkan, hadiah bisa ditukar (stempel dikurangi sejumlah itu).
- Transaksi yang dibatalkan pemilik: stempel dari transaksi itu ikut ditarik.

Semua perubahan tercatat di StampEvent.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.safestring import mark_safe

from apps.members.forms import normalize_phone

from . import subdomains
from .models import Sale, StampCard, StampEvent, StampProgram, Store

log = logging.getLogger("hans")

MAX_PER_ACTION = 5


class StampError(Exception):
    pass


def clean_phone(raw: str) -> str:
    try:
        return normalize_phone(raw)
    except ValidationError as exc:
        raise StampError(exc.messages[0]) from exc


def program_of(store: Store) -> StampProgram | None:
    try:
        return store.stamp_program
    except StampProgram.DoesNotExist:
        return None


def active_program(store: Store) -> StampProgram | None:
    program = program_of(store)
    return program if program and program.is_active else None


@dataclass
class CardStatus:
    """Keadaan kartu untuk ditampilkan (halaman pelanggan, kasir, pemilik)."""

    phone_masked: str
    stamps: int
    required: int
    reward: str

    @property
    def rewards_ready(self) -> int:
        return self.stamps // self.required if self.required else 0

    @property
    def full(self) -> bool:
        return self.rewards_ready > 0

    @property
    def filled(self) -> int:
        """Lingkaran terisi di kartu (kartu penuh = semua terisi)."""
        return self.required if self.full else self.stamps

    @property
    def left(self) -> int:
        return 0 if self.full else self.required - self.stamps

    @property
    def slots(self) -> list[bool]:
        return [i < self.filled for i in range(self.required)]

    def as_dict(self) -> dict:
        return {"phone": self.phone_masked, "stamps": self.stamps, "required": self.required, "reward": self.reward,
                "full": self.full, "rewards_ready": self.rewards_ready, "left": self.left}


def public_url(store: Store) -> str:
    """Alamat yang dibuka QR: https://<toko>.hansproject.app/stempel/"""
    return subdomains.store_url(store.subdomain, "/stempel/")


def qr_svg(store: Store) -> str:
    import segno

    svg = segno.make(public_url(store), error="m").svg_inline(
        dark="#3B1A12", light="#ffffff", border=4, omitsize=True, svgclass="qr-svg",
    )
    return mark_safe(svg)  # nosec B308 B703 - SVG dibuat segno dari alamat toko sendiri


def status(card: StampCard, program: StampProgram) -> CardStatus:
    return CardStatus(card.phone_masked, card.stamps, program.stamps_required, program.reward)


def find(store: Store, phone: str) -> StampCard | None:
    return StampCard.objects.filter(store=store, phone=phone).first()


def _today_start() -> datetime:
    return timezone.make_aware(datetime.combine(timezone.localdate(), time.min))


@transaction.atomic
def add(store: Store, phone: str, *, amount: int = 1, sale: Sale | None = None, by: str = "") -> StampCard:
    """Beri stempel. ``sale``: transaksi yang menjadi dasar stempel (maksimal sekali per transaksi)."""
    program = active_program(store)
    if program is None:
        raise StampError("Kartu stempel belum diaktifkan pemilik toko.")
    if not 1 <= amount <= MAX_PER_ACTION:
        raise StampError(f"Jumlah stempel 1 sampai {MAX_PER_ACTION}.")
    if sale is not None:
        sale = Sale.objects.select_for_update().filter(pk=sale.pk, store=store).first()
        if sale is None or sale.is_void:
            raise StampError("Transaksi tidak ditemukan atau sudah dibatalkan.")
        if sale.stamp_events.filter(kind=StampEvent.KIND_ADD).exists():
            raise StampError("Transaksi ini sudah diberi stempel.")
    card, _ = StampCard.objects.select_for_update().get_or_create(store=store, phone=phone)
    today = card.events.filter(kind=StampEvent.KIND_ADD, created_at__gte=_today_start()).aggregate(n=Sum("amount"))["n"] or 0
    if today + amount > program.max_per_day:
        raise StampError(f"Nomor ini sudah mendapat {today} stempel hari ini (batas {program.max_per_day} per hari).")
    card.stamps += amount
    card.total_stamps += amount
    card.last_stamp_at = timezone.now()
    card.save(update_fields=["stamps", "total_stamps", "last_stamp_at"])
    StampEvent.objects.create(card=card, kind=StampEvent.KIND_ADD, amount=amount, sale=sale, by=by[:40])
    log.info("Toko #%s: +%s stempel untuk kartu #%s.", store.pk, amount, card.pk)
    return card


@transaction.atomic
def redeem(store: Store, phone: str, *, by: str = "") -> tuple[StampCard, str]:
    """Tukar 1 hadiah: stempel dikurangi sejumlah yang dibutuhkan."""
    program = active_program(store)
    if program is None:
        raise StampError("Kartu stempel belum diaktifkan pemilik toko.")
    card = StampCard.objects.select_for_update().filter(store=store, phone=phone).first()
    if card is None or card.stamps < program.stamps_required:
        raise StampError("Stempel belum cukup untuk ditukar.")
    card.stamps -= program.stamps_required
    card.rewards_redeemed += 1
    card.save(update_fields=["stamps", "rewards_redeemed"])
    StampEvent.objects.create(card=card, kind=StampEvent.KIND_REDEEM, amount=-program.stamps_required,
                              reward=program.reward[:120], by=by[:40])
    log.info("Toko #%s: hadiah ditukar, kartu #%s.", store.pk, card.pk)
    return card, program.reward


@transaction.atomic
def set_stamps(card: StampCard, value: int, *, note: str = "", by: str = "pemilik") -> StampCard:
    """Koreksi pemilik: jumlah stempel sekarang diubah menjadi ``value``."""
    card = StampCard.objects.select_for_update().get(pk=card.pk)
    value = max(0, min(999, int(value)))
    delta = value - card.stamps
    if delta:
        card.stamps = value
        card.save(update_fields=["stamps"])
        StampEvent.objects.create(card=card, kind=StampEvent.KIND_ADJUST, amount=delta, by=by[:40], note=note[:200])
    return card


@transaction.atomic
def revoke_for_sale(sale: Sale) -> int:
    """Transaksi dibatalkan: tarik stempel yang diberikan dari transaksi itu (tidak sampai minus)."""
    taken = 0
    for event in sale.stamp_events.filter(kind=StampEvent.KIND_ADD).select_related("card"):
        card = StampCard.objects.select_for_update().get(pk=event.card_id)
        amount = min(event.amount, card.stamps)
        if amount:
            card.stamps -= amount
            card.total_stamps = max(0, card.total_stamps - amount)
            card.save(update_fields=["stamps", "total_stamps"])
            StampEvent.objects.create(card=card, kind=StampEvent.KIND_ADJUST, amount=-amount, sale=sale,
                                      by="sistem", note=f"Transaksi {sale.number} dibatalkan")
            taken += amount
    return taken
