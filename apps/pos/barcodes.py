"""Barcode barang: rapikan kode hasil scan, cek angka kontrol EAN/UPC, buat barcode toko, gambar SVG untuk label.

- Barcode kemasan di Indonesia umumnya EAN-13 (awalan 899). UPC-A (12 angka, barang impor AS) dan EAN-8 juga umum.
- Barang tanpa barcode bisa diberi **barcode toko**: EAN-13 berawalan 200 (rentang GS1 "untuk pemakaian di dalam
  toko", tidak bentrok dengan barcode pabrik), lalu dicetak sebagai label.
- SVG dibuat sendiri (tanpa pustaka luar) dan hanya untuk EAN-13 / UPC-A / EAN-8.
"""
from __future__ import annotations

import re

from django.utils.html import escape
from django.utils.safestring import mark_safe

INTERNAL_PREFIX = "200"
_SPACES = re.compile(r"[\s\-]+")

# Pola modul EAN (1 = garis hitam). L = ganjil, G = genap (kiri), R = kanan.
_L = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"]
_R = ["".join("1" if b == "0" else "0" for b in code) for code in _L]
_G = [code[::-1] for code in _R]
# Angka pertama EAN-13 menentukan pola L/G untuk 6 angka di kiri.
_PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]


def clean(raw: str) -> str:
    """Kode dari scanner/ketikan: buang spasi & tanda minus di dalam angka, rapikan spasi lain."""
    value = " ".join((raw or "").split())
    if re.fullmatch(r"[0-9][0-9 \-]*[0-9]", value):
        value = _SPACES.sub("", value)
    return value[:40]


def check_digit(body: str) -> int:
    """Angka kontrol GS1 untuk deretan angka tanpa angka kontrol (berlaku untuk EAN-8, UPC-A, EAN-13)."""
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10


def is_gtin(code: str) -> bool:
    """Kode angka 8/12/13 digit = barcode kemasan (EAN-8, UPC-A, EAN-13)."""
    return code.isdigit() and len(code) in (8, 12, 13)


def gtin_valid(code: str) -> bool:
    return is_gtin(code) and check_digit(code[:-1]) == int(code[-1])


def internal_code(product_id: int) -> str:
    """Barcode toko untuk barang tanpa barcode: 200 + nomor barang 9 angka + angka kontrol (EAN-13)."""
    body = f"{INTERNAL_PREFIX}{product_id % 10**9:09d}"
    return body + str(check_digit(body))


def is_internal(code: str) -> bool:
    return gtin_valid(code) and len(code) == 13 and code.startswith(INTERNAL_PREFIX)


def ean_modules(code: str) -> str | None:
    """Deretan modul (0/1) untuk EAN-13, UPC-A (dicetak sebagai EAN-13 berawalan 0), atau EAN-8."""
    if not gtin_valid(code):
        return None
    if len(code) == 12:
        code = "0" + code
    if len(code) == 13:
        first, left, right = int(code[0]), code[1:7], code[7:]
        parity = _PARITY[first]
        bars = "101"
        bars += "".join((_L if parity[i] == "L" else _G)[int(d)] for i, d in enumerate(left))
        bars += "01010"
        bars += "".join(_R[int(d)] for d in right)
        return bars + "101"
    left, right = code[:4], code[4:]
    return "101" + "".join(_L[int(d)] for d in left) + "01010" + "".join(_R[int(d)] for d in right) + "101"


def svg(code: str, *, height: int = 50) -> str:
    """SVG barcode (garis + angka di bawah). Kosong bila kode bukan EAN/UPC yang sah."""
    modules = ean_modules(code)
    if modules is None:
        return ""
    quiet = 9
    width = len(modules) + quiet * 2
    rects = []
    x = 0
    while x < len(modules):
        if modules[x] == "1":
            start = x
            while x < len(modules) and modules[x] == "1":
                x += 1
            rects.append(f'<rect x="{start + quiet}" y="0" width="{x - start}" height="{height}"/>')
        else:
            x += 1
    text_y = height + 9
    out = (
        f'<svg class="barcode-svg" viewBox="0 0 {width} {text_y + 2}" role="img" aria-label="Barcode {escape(code)}"'
        f' xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges">'
        f'<rect width="{width}" height="{text_y + 2}" fill="#fff"/><g fill="#000">{"".join(rects)}</g>'
        f'<text x="{width / 2}" y="{text_y}" text-anchor="middle" font-family="monospace" font-size="9"'
        f' letter-spacing="1">{escape(code)}</text></svg>'
    )
    return mark_safe(out)  # nosec B308 B703 - hanya angka yang sudah divalidasi & di-escape
