"""Impor & ekspor daftar barang (CSV) untuk toko dengan banyak barang.

Kolom (baris pertama = judul, urutan bebas, huruf besar/kecil bebas):
  nama*, harga*, barcode (atau "kode"), kategori, stok, dijual
- Barang yang sudah ada dicocokkan dari barcode; bila barcode kosong, dari nama yang persis sama.
- Kolom "stok" diisi = stok barang itu dihitung dan disetel ke angka tersebut (tercatat di riwayat stok).
- Semua baris diperiksa dulu. Bila ada satu saja yang salah, TIDAK ada yang disimpan (pesan per baris ditampilkan).
File dari Excel (pemisah ; atau ,) maupun Google Sheets bisa langsung dipakai. Ekspor memakai kolom yang sama,
jadi file ekspor bisa diubah lalu diimpor kembali.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

from django.db import transaction

from . import barcodes, services
from .models import MAX_PRICE, Category, Product, Store

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
HEADERS = ["nama", "barcode", "harga", "kategori", "stok", "dijual"]
ALIASES = {"kode": "barcode", "kode barang": "barcode", "barcode / kode barang": "barcode", "harga jual": "harga",
           "harga jual (rp)": "harga", "nama barang": "nama", "stock": "stok", "aktif": "dijual"}
YES = {"", "ya", "y", "1", "true", "dijual", "aktif"}
NO = {"tidak", "t", "0", "false", "tidak dijual", "nonaktif"}


class ImportError_(Exception):
    pass


@dataclass
class Row:
    line: int
    name: str
    code: str
    price: int
    category: str | None
    stock: int | None
    active: bool


@dataclass
class Result:
    created: int = 0
    updated: int = 0
    errors: list[str] = field(default_factory=list)


def _text(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ImportError_("File tidak bisa dibaca. Simpan sebagai CSV (UTF-8).")


def _number(value: str) -> int | None:
    """'15.000' / 'Rp 15.000' / '15000,00' -> 15000. Kosong -> None."""
    text = (value or "").strip().lower().replace("rp", "").replace(" ", "")
    if not text:
        return None
    if "," in text:
        head, _, tail = text.partition(",")
        if tail.strip("0"):
            raise ValueError
        text = head
    text = text.replace(".", "")
    if text.startswith("-") and text[1:].isdigit():
        return int(text)
    if not text.isdigit():
        raise ValueError
    return int(text)


def parse(upload) -> tuple[list[Row], list[str]]:
    if upload.size > MAX_BYTES:
        raise ImportError_("Ukuran file maksimal 2 MB.")
    text = _text(upload.read())
    first = text.split("\n", 1)[0]
    delimiter = max([";", ",", "\t"], key=first.count)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration as exc:
        raise ImportError_("File kosong.") from exc
    names = [ALIASES.get(h.strip().lower(), h.strip().lower()) for h in header]
    if "nama" not in names or "harga" not in names:
        raise ImportError_("Baris pertama harus berisi judul kolom, minimal \"nama\" dan \"harga\". Unduh contoh file.")
    col = {name: names.index(name) for name in HEADERS if name in names}
    rows, errors, seen_codes = [], [], {}
    for number, values in enumerate(reader, start=2):
        if not any(v.strip() for v in values):
            continue
        if len(rows) >= MAX_ROWS:
            raise ImportError_(f"Maksimal {MAX_ROWS} barang per impor.")

        def get(key: str) -> str:
            i = col.get(key)
            return " ".join(values[i].split()) if i is not None and i < len(values) else ""

        raw_code = get("barcode")
        if raw_code.startswith('="') and raw_code.endswith('"'):  # format teks dari file ekspor kita
            raw_code = raw_code[2:-1]
        name, code = get("nama")[:80], barcodes.clean(raw_code)
        problems = []
        if re.fullmatch(r"\d+([.,]\d+)?[eE]\+?\d+", code):
            problems.append(f"barcode {code} rusak oleh Excel; format kolom barcode sebagai Teks lalu ketik ulang")
            code = ""
        if not name:
            problems.append("nama kosong")
        try:
            price = _number(get("harga"))
            if price is None or not 0 <= price <= MAX_PRICE:
                raise ValueError
        except ValueError:
            problems.append("harga harus angka (contoh 15000)")
            price = 0
        try:
            stock = _number(get("stok")) if "stok" in col else None
        except ValueError:
            problems.append("stok harus angka")
            stock = None
        active_text = get("dijual").lower()
        if active_text not in YES and active_text not in NO:
            problems.append("kolom dijual isi ya/tidak")
        if barcodes.is_gtin(code) and not barcodes.gtin_valid(code):
            problems.append(f"barcode {code} tidak sah (angka terakhir tidak cocok)")
        key = code.upper()
        if code and key in seen_codes:
            problems.append(f"barcode {code} sama dengan baris {seen_codes[key]}")
        if code:
            seen_codes[key] = number
        if problems:
            errors.append(f"Baris {number}: " + ", ".join(problems) + ".")
            continue
        category = get("kategori")[:40] if "kategori" in col else None
        rows.append(Row(number, name, code, price, category, stock, active_text not in NO))
    if not rows and not errors:
        raise ImportError_("Tidak ada barang di file ini.")
    return rows, errors


def apply(store: Store, rows: list[Row]) -> Result:
    result = Result()
    products = list(store.products.all())
    by_code = {p.code.upper(): p for p in products if p.code}
    by_name = {}
    for p in products:
        if not p.is_archived:
            by_name.setdefault(p.name.lower(), p)
    archived = [f"{r.code} ({by_code[r.code.upper()].name})" for r in rows
                if r.code and r.code.upper() in by_code and by_code[r.code.upper()].is_archived]
    if archived:
        raise ImportError_("Barcode berikut milik barang yang diarsipkan: " + ", ".join(archived[:10])
                           + ". Pulihkan barangnya dulu (Barang → Tampilkan: Diarsipkan), atau hapus barisnya dari file.")
    categories = {c.name.lower(): c for c in store.categories.all()}
    new_count = sum(1 for r in rows if not _match(r, by_code, by_name))
    if store.products.count() + new_count > services.MAX_PRODUCTS_PER_STORE:
        raise ImportError_(f"Jumlah barang akan melebihi batas {services.MAX_PRODUCTS_PER_STORE}.")
    with transaction.atomic():
        for row in rows:
            product = _match(row, by_code, by_name)
            category = None
            if row.category:
                category = categories.get(row.category.lower())
                if category is None:
                    category = Category.objects.create(store=store, name=row.category)
                    categories[row.category.lower()] = category
            if product is None:
                product = Product(store=store)
                result.created += 1
            else:
                result.updated += 1
            product.name, product.price, product.is_active = row.name, row.price, row.active
            if row.code:
                product.code = row.code
            if row.category is not None:
                product.category = category
            if row.stock is not None:
                product.track_stock = True
            product.save()
            if row.code:
                by_code[row.code.upper()] = product
            by_name.setdefault(row.name.lower(), product)
            if row.stock is not None:
                services.adjust_stock(product, set_to=row.stock, note="Impor CSV")
    return result


def _match(row: Row, by_code: dict, by_name: dict) -> Product | None:
    if row.code:
        return by_code.get(row.code.upper())
    return by_name.get(row.name.lower())


def _csv_safe(value) -> str:
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export(store: Store, out) -> None:
    out.write("﻿")  # supaya Excel membaca huruf dengan benar
    writer = csv.writer(out, delimiter=";")
    writer.writerow(HEADERS)
    for p in store.products.filter(archived_at__isnull=True).select_related("category").order_by("name"):
        writer.writerow([
            # Barcode angka ditulis ="..." supaya Excel tidak mengubahnya jadi 8,88601E+12 / membuang angka 0 di depan.
            _csv_safe(p.name), f'="{p.code}"' if p.code.isdigit() else _csv_safe(p.code), p.price, _csv_safe(p.category.name if p.category else ""),
            p.stock if p.track_stock else "", "ya" if p.is_active else "tidak",
        ])


SAMPLE = (
    "nama;barcode;harga;kategori;stok;dijual\n"
    "Indomie Goreng;089686010947;3500;Mi instan;40;ya\n"
    "Aqua 600ml;8886008101053;4000;Minuman;24;ya\n"
    "Gula Pasir 1kg;;18000;Sembako;10;ya\n"
)
