"""Struk dalam perintah ESC/POS, bahasa standar printer struk thermal (58/80 mm).

Dipakai untuk **cetak langsung** dari layar kasir (Bluetooth, BLE, USB, RawBT) tanpa dialog cetak browser,
karena dialog cetak Android hanya mengenal printer yang punya "layanan cetak" (kebanyakan printer thermal murah
tidak punya). Browser hanya meneruskan byte dari sini ke printer.

- Hanya huruf ASCII yang dikirim (huruf beraksen diubah ke huruf biasa, sisanya "?"), supaya tidak bergantung
  pada tabel huruf (code page) printer yang berbeda-beda.
- Lebar dalam jumlah huruf per baris (font A): 32 untuk kertas 58 mm, 42 atau 48 untuk kertas 80 mm.
- Perintah potong kertas diabaikan printer yang tidak punya pisau.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from django.utils import timezone

from apps.core.formatting import rupiah, thousands

COLUMNS = (32, 42, 48)
# Penggaris di struk tes: huruf, jumlah huruf per baris, ukuran kertas.
RULERS = [("A", 32, "58 mm"), ("B", 42, "80 mm"), ("C", 48, "80 mm")]

ESC, GS = b"\x1b", b"\x1d"
INIT = ESC + b"@"
LEFT, CENTER = ESC + b"a\x00", ESC + b"a\x01"
BOLD_ON, BOLD_OFF = ESC + b"E\x01", ESC + b"E\x00"
TALL, NORMAL = GS + b"!\x01", GS + b"!\x00"  # tinggi ganda (lebar tetap, jadi jumlah huruf per baris sama)
FEED_CUT = ESC + b"d\x04" + GS + b"V\x01"  # maju 4 baris, potong sebagian

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def default_columns(store) -> int:
    return 48 if store.receipt_width == 80 else 32


def parse_columns(value, store) -> int:
    try:
        cols = int(value)
    except (TypeError, ValueError):
        return default_columns(store)
    return cols if cols in COLUMNS else default_columns(store)


def ascii_text(value) -> str:
    """Teks aman untuk printer: tanpa karakter kontrol (tidak bisa menyisipkan perintah), hanya ASCII."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.replace("−", "-").replace("–", "-").replace("—", "-")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = _CONTROL.sub(" ", text)
    return text.encode("ascii", "replace").decode("ascii")


def wrap(text: str, width: int) -> list[str]:
    """Pecah teks per kata ke baris selebar ``width``; kata yang terlalu panjang dipotong paksa."""
    lines, line = [], ""
    for word in ascii_text(text).split():
        while len(word) > width:
            if line:
                lines.append(line)
                line = ""
            lines.append(word[:width])
            word = word[width:]
        if not line:
            line = word
        elif len(line) + 1 + len(word) <= width:
            line += " " + word
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


class Receipt:
    """Penyusun struk: setiap baris teks dijamin tidak lebih dari ``cols`` huruf."""

    def __init__(self, cols: int):
        self.cols = cols
        self.out = bytearray(INIT)

    def raw(self, data: bytes) -> Receipt:
        self.out += data
        return self

    def line(self, text: str = "") -> Receipt:
        self.out += ascii_text(text)[: self.cols].encode("ascii") + b"\n"
        return self

    def para(self, text: str, center: bool = False) -> Receipt:
        if center:
            self.raw(CENTER)
        for row in wrap(text, self.cols):
            self.line(row)
        if center:
            self.raw(LEFT)
        return self

    def rule(self, char: str = "-") -> Receipt:
        return self.line(char * self.cols)

    def pair(self, left: str, right: str) -> Receipt:
        """Kiri & kanan dalam satu baris; bila tidak muat, kanan pindah ke baris berikutnya rata kanan."""
        left, right = ascii_text(left), ascii_text(right)[: self.cols]
        if len(left) + 1 + len(right) <= self.cols:
            return self.line(left + " " * (self.cols - len(left) - len(right)) + right)
        for row in wrap(left, self.cols):
            self.line(row)
        return self.line(right.rjust(self.cols))

    def finish(self) -> bytes:
        self.raw(NORMAL + BOLD_OFF + LEFT + FEED_CUT)
        return bytes(self.out)


def _store_head(r: Receipt, store) -> None:
    r.raw(CENTER + BOLD_ON + TALL)
    for row in wrap(store.name, r.cols):
        r.line(row)
    r.raw(NORMAL + BOLD_OFF)
    if store.address:
        r.para(store.address)
    if store.phone:
        r.para(f"Telp. {store.phone}")
    r.raw(LEFT)


def sale_receipt(store, sale, cols: int) -> bytes:
    """Struk satu transaksi, isinya sama dengan struk HTML (templates/kasir/struk.html)."""
    r = Receipt(cols)
    if sale.is_void:
        r.raw(CENTER + BOLD_ON).line("*** DIBATALKAN ***").raw(BOLD_OFF + LEFT)
    _store_head(r, store)
    r.rule()
    r.pair("No.", sale.number)
    r.pair("Waktu", timezone.localtime(sale.created_at).strftime("%d/%m/%Y %H:%M"))
    r.pair("Kasir", sale.cashier_name)
    r.rule()
    for item in sale.items.all():
        r.para(item.name)
        r.pair(f"  {item.qty} x {thousands(item.price)}", thousands(item.line_total))
    r.rule()
    r.pair("Subtotal", thousands(sale.subtotal))
    if sale.discount:
        r.pair(sale.discount_label, f"-{thousands(sale.discount)}")
    r.raw(BOLD_ON + TALL).pair("TOTAL", rupiah(sale.total)).raw(NORMAL + BOLD_OFF)
    r.pair(sale.get_method_display(), thousands(sale.paid))
    if sale.method == sale.METHOD_CASH:
        r.pair("Kembalian", thousands(sale.change))
    if store.receipt_footer or sale.is_void:
        r.rule()
    if store.receipt_footer:
        r.para(store.receipt_footer, center=True)
    if sale.is_void:
        r.para(f"Dibatalkan: {sale.void_reason}")
    return r.finish()


def ruler(label: str, cols: int) -> str:
    """Baris tepat ``cols`` huruf yang diakhiri "|": bila tanda | turun ke baris baru, kertasnya lebih sempit."""
    head = f"{label} "
    return head + "-" * (cols - len(head) - 1) + "|"


def printer_test_receipt(store, method: str = "", now: datetime | None = None) -> bytes:
    """Struk tes: selebar 32 huruf (muat di semua printer) + tiga penggaris A/B/C untuk memilih ukuran kertas."""
    r = Receipt(32)
    r.raw(CENTER + BOLD_ON + TALL).line("TES PRINTER").raw(NORMAL + BOLD_OFF)
    r.para(store.name)
    r.raw(LEFT).rule()
    if method:
        r.pair("Cara", method[:24])
    r.pair("Waktu", timezone.localtime(now).strftime("%d/%m/%Y %H:%M"))
    r.line("Huruf: ABC abc 0123 Rp15.000")
    r.rule()
    r.para("Lihat baris A, B, C di bawah. Pilih baris terpanjang yang tanda | masih ada di baris yang sama.")
    r.line()
    for label, cols, paper in RULERS:
        r.raw(ruler(f"{label} {paper}", cols).encode("ascii") + b"\n")  # sengaja lebih dari 32 huruf
    r.line()
    r.para("Bila struk ini terbaca, printer siap dipakai.", center=True)
    return r.finish()
