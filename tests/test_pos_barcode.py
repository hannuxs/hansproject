"""Kasir untuk toko barang: barcode, scan, stok, label, impor/ekspor CSV."""
from __future__ import annotations


from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.pos import barcodes, importer, services
from apps.pos.forms import ProductForm
from apps.pos.models import Category, Product, StockMove

from .helpers import SeededTestCase
from .test_members import login_member, make_member
from .test_pos import kasir_login, make_cashier, make_store, pay, store_client

EAN = "8992761111113"
UPC = "036000291452"


class BarcodeModuleTests(SeededTestCase):
    def test_check_digits_and_internal(self):
        self.assertTrue(barcodes.gtin_valid("4006381333931"))
        self.assertFalse(barcodes.gtin_valid("4006381333932"))
        self.assertTrue(barcodes.gtin_valid(UPC))
        self.assertTrue(barcodes.gtin_valid("96385074"))
        code = barcodes.internal_code(42)
        self.assertEqual(code, "2000000000428")
        self.assertTrue(barcodes.is_internal(code))
        self.assertEqual(barcodes.clean(" 8992 7611-11113 "), EAN)
        self.assertEqual(barcodes.clean("KS 01"), "KS 01")

    def test_svg(self):
        self.assertEqual(len(barcodes.ean_modules("4006381333931")), 95)
        self.assertEqual(len(barcodes.ean_modules("96385074")), 67)
        self.assertEqual(barcodes.ean_modules(UPC), barcodes.ean_modules("0" + UPC))
        self.assertIn("<svg", barcodes.svg(EAN))
        self.assertEqual(barcodes.svg("KS01"), "")
        self.assertEqual(barcodes.svg("4006381333932"), "")


class ProductFormTests(SeededTestCase):
    def setUp(self):
        super().setUp()
        self.store = make_store(make_member())

    def form(self, **data):
        base = {"name": "Kopi", "price": "5.000", "code": "", "is_active": "on", "stock_min": "3"}
        base.update(data)
        return ProductForm(base, store=self.store)

    def test_rejects_bad_check_digit_and_duplicates(self):
        self.assertIn("code", self.form(code="8992761111112").errors)
        Product.objects.create(store=self.store, name="A", price=1, code="KS01")
        self.assertIn("code", self.form(code="ks01").errors)
        self.assertTrue(self.form(code="8992 7611 11113").is_valid())

    def test_auto_barcode_and_initial_stock(self):
        form = self.form(auto_barcode="on", track_stock="on", initial_stock="12")
        self.assertTrue(form.is_valid(), form.errors)
        p = form.save()
        self.assertEqual(p.code, barcodes.internal_code(p.pk))
        self.assertEqual(p.stock, 12)
        self.assertEqual(p.stock_moves.get().note, "Stok awal")
        self.assertIn("auto_barcode", self.form(code=EAN, auto_barcode="on").errors)


class StockCheckoutTests(SeededTestCase):
    def setUp(self):
        super().setUp()
        self.store = make_store(make_member())
        self.cashier = make_cashier(self.store)
        self.mie = Product.objects.create(store=self.store, name="Mie", price=3500, code=EAN, track_stock=True, stock=5)
        self.kopi = Product.objects.create(store=self.store, name="Kopi", price=5000)
        self.kasir = store_client()
        kasir_login(self.kasir)

    def test_sale_decrements_and_void_restores(self):
        r = pay(self.kasir, [{"id": self.mie.pk, "qty": 3}, {"id": self.kopi.pk, "qty": 1}], paid=20000)
        self.assertEqual(r.status_code, 201, r.content)
        self.mie.refresh_from_db()
        self.assertEqual(self.mie.stock, 2)
        move = StockMove.objects.get()
        self.assertEqual((move.kind, move.delta, move.stock_after, move.by), ("jual", -3, 2, "kasir1"))
        # Kirim ulang (internet putus) tidak mengurangi stok dua kali.
        services.void_sale(self.store.sales.get(), "salah input")
        self.mie.refresh_from_db()
        self.assertEqual(self.mie.stock, 5)
        self.assertEqual(StockMove.objects.filter(kind="batal").get().delta, 3)
        services.void_sale(self.store.sales.get(), "salah input")  # sudah batal: tidak dikembalikan lagi
        self.mie.refresh_from_db()
        self.assertEqual(self.mie.stock, 5)

    def test_duplicate_key_does_not_double_count(self):
        pay(self.kasir, [{"id": self.mie.pk, "qty": 1}], key="kunci-sama-123", paid=5000)
        pay(self.kasir, [{"id": self.mie.pk, "qty": 1}], key="kunci-sama-123", paid=5000)
        self.mie.refresh_from_db()
        self.assertEqual(self.mie.stock, 4)

    def test_selling_beyond_stock_allowed(self):
        r = pay(self.kasir, [{"id": self.mie.pk, "qty": 7}], paid=30000)
        self.assertEqual(r.status_code, 201)
        self.mie.refresh_from_db()
        self.assertEqual(self.mie.stock, -2)
        self.assertTrue(self.mie.stock_low)

    def test_pos_page_data_and_camera_permission(self):
        r = self.kasir.get("/kasir/")
        self.assertIn("camera=(self)", r["Permissions-Policy"])
        data = r.context["pos_data"]
        mie = next(p for p in data["products"] if p["id"] == self.mie.pk)
        kopi = next(p for p in data["products"] if p["id"] == self.kopi.pk)
        # Kasir tidak menerima angka stok (hitung stok buta), hanya tanda habis/sedikit.
        self.assertEqual(mie["k"], EAN)
        self.assertFalse({"s", "x", "l"} & set(mie))
        self.assertNotIn("x", kopi)
        Product.objects.filter(pk=self.mie.pk).update(stock=0)
        data = self.kasir.get("/kasir/").context["pos_data"]
        self.assertEqual(next(p for p in data["products"] if p["id"] == self.mie.pk).get("x"), 1)
        self.assertContains(r, "data-scan")
        self.assertIn("camera=()", self.kasir.get("/kasir/riwayat/")["Permissions-Policy"])


class OwnerBarcodeTests(SeededTestCase):
    def setUp(self):
        super().setUp()
        self.member = make_member()
        self.store = make_store(self.member)
        login_member(self.client, self.member)
        self.url = lambda name, *args: reverse(f"toko:{name}", args=["warungbudi", *args])

    def test_scan_lookup(self):
        p = Product.objects.create(store=self.store, name="Cola", price=8000, code="0" + UPC)
        self.assertRedirects(self.client.get(self.url("barang-cari") + f"?kode={UPC}"), self.url("barang-ubah", p.pk))
        r = self.client.get(self.url("barang-cari") + f"?kode={EAN}")
        self.assertRedirects(r, self.url("barang-baru") + f"?kode={EAN}")
        r = self.client.get(self.url("barang-baru") + f"?kode={EAN}")
        self.assertContains(r, f'value="{EAN}"')
        self.assertIn("camera=(self)", r["Permissions-Policy"])

    def test_pages_render_and_stock_form(self):
        p = Product.objects.create(store=self.store, name="Mie", price=3500, code=EAN, track_stock=True, stock=2)
        r = self.client.get(self.url("barang") + "?stok=menipis")
        self.assertContains(r, "Mie")
        self.assertContains(r, "stoknya menipis")
        self.assertContains(self.client.get(self.url("barang") + "?q=8992"), "Mie")
        r = self.client.get(self.url("barang-ubah", p.pk))
        self.assertContains(r, "barcode-svg")
        url = self.url("barang-ubah", p.pk)
        self.assertRedirects(self.client.post(url, {"aksi": "stok", "kind": "masuk", "qty": "10", "note": "kiriman agen"}),
                             url + "?ok=stok")
        self.client.post(url, {"aksi": "stok", "kind": "rusak", "qty": "1"})
        self.client.post(url, {"aksi": "stok", "kind": "pribadi", "qty": "2", "note": "dibawa pulang"})
        # Koreksi ke angka tertentu wajib beralasan.
        self.assertEqual(self.client.post(url, {"aksi": "stok", "kind": "koreksi", "qty": "20"}).status_code, 400)
        self.client.post(url, {"aksi": "stok", "kind": "koreksi", "qty": "20", "note": "salah input stok awal"})
        p.refresh_from_db()
        self.assertEqual(p.stock, 20)
        self.assertEqual(list(p.stock_moves.values_list("kind", "delta", "unit_price")),
                         [("koreksi", 11, 3500), ("pribadi", -2, 3500), ("rusak", -1, 3500), ("masuk", 10, 3500)])
        self.assertEqual(self.client.post(url, {"aksi": "stok", "kind": "masuk", "qty": ""}).status_code, 400)
        self.assertEqual(self.client.post(url, {"aksi": "stok", "kind": "hitung", "qty": "5"}).status_code, 400)

    def test_labels(self):
        a = Product.objects.create(store=self.store, name="Mie", price=3500, code=EAN)
        b = Product.objects.create(store=self.store, name="Gula", price=18000, code="")
        r = self.client.get(self.url("barang-label") + f"?id={a.pk}&id={b.pk}&n=3")
        self.assertEqual(r.content.decode().count('class="barcode-svg"'), 3)
        self.assertContains(r, "Tidak dicetak")
        other = make_store(make_member(sub="s2", email="b@gmail.com"), "tokolain")
        foreign = Product.objects.create(store=other, name="Rahasia", price=1, code=EAN)
        self.assertNotContains(self.client.get(self.url("barang-label") + f"?id={foreign.pk}"), "Rahasia")

    def upload(self, text, name="barang.csv"):
        return self.client.post(self.url("barang-impor"), {"file": SimpleUploadedFile(name, text.encode("utf-8"))})

    def test_import_and_export(self):
        Product.objects.create(store=self.store, name="Aqua 600ml", price=3000, code="8886008101053")
        r = self.upload(importer.SAMPLE)
        self.assertContains(r, "<b>2</b> barang baru")
        aqua = Product.objects.get(code="8886008101053")
        self.assertEqual((aqua.price, aqua.stock, aqua.track_stock, aqua.category.name), (4000, 24, True, "Minuman"))
        self.assertEqual(Category.objects.filter(store=self.store).count(), 3)
        gula = Product.objects.get(name="Gula Pasir 1kg")
        self.assertEqual(gula.stock_moves.get().note, "Impor CSV")
        # Ekspor -> impor ulang tanpa perubahan (format ="..." untuk barcode angka).
        export = self.client.get(self.url("barang-ekspor")).content.decode("utf-8-sig")
        self.assertIn('"=""089686010947"""', export)  # sel Excel: ="089686010947" (teks, angka 0 tetap)
        r = self.upload(export)
        self.assertContains(r, "<b>0</b> barang baru, <b>3</b> barang diperbarui")
        self.assertEqual(Product.objects.get(name="Indomie Goreng").code, "089686010947")

    def test_import_errors_save_nothing(self):
        bad = "nama,harga,barcode\nKopi,5000,\n,1000,\nTeh,abc,\nRoti,2000,8.99276E+12\nSusu,3000,8992761111112\n"
        r = self.upload(bad)
        self.assertEqual(r.status_code, 400)
        text = r.content.decode()
        for line in ("Baris 3", "Baris 4", "Baris 5", "Baris 6"):
            self.assertIn(line, text)
        self.assertIn("rusak oleh Excel", text)
        self.assertFalse(Product.objects.exists())
        self.assertContains(self.upload("judul,salah\n1,2\n"), "minimal", status_code=400)
        self.assertEqual(self.upload("nama;harga\nA;1\n", name="x.xlsx").status_code, 400)
