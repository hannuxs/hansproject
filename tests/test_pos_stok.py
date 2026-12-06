"""Kontrol stok (riset anti-curang): arsip barang, alasan stok keluar, hitung stok buta & acak, rekap pemilik."""
from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.pos import services
from apps.pos.forms import ProductForm
from apps.pos.models import Product, StockCount, StockMove

from .helpers import SeededTestCase
from .test_members import login_member, make_member
from .test_pos import kasir_login, make_cashier, make_store, pay, store_client

EAN = "8992761111113"


class OwnerCase(SeededTestCase):
    def setUp(self):
        super().setUp()
        self.member = make_member()
        self.store = make_store(self.member)
        login_member(self.client, self.member)
        self.url = lambda name, *args: reverse(f"toko:{name}", args=["warungbudi", *args])

    def product(self, name="Mie", price=3500, **kw):
        return Product.objects.create(store=self.store, name=name, price=price, **kw)


class ArchiveTests(OwnerCase):
    def test_product_with_history_is_archived_not_deleted(self):
        p = self.product(code=EAN, track_stock=True)
        services.adjust_stock(p, delta=5, note="Stok awal")
        r = self.client.post(self.url("barang-hapus", p.pk))
        self.assertRedirects(r, self.url("barang-ubah", p.pk) + "?ok=barang-arsip")
        p.refresh_from_db()
        self.assertTrue(p.is_archived)
        self.assertFalse(p.is_active)
        self.assertEqual(p.stock_moves.count(), 1)  # riwayat tetap utuh
        # Tidak tampil di daftar biasa, tampil di "Diarsipkan"; barcode tetap terpakai.
        self.assertNotContains(self.client.get(self.url("barang")), "Mie")
        self.assertContains(self.client.get(self.url("barang") + "?stok=arsip"), "Mie")
        form = ProductForm({"name": "Lain", "price": "1", "code": EAN}, store=self.store)
        self.assertIn("diarsipkan", str(form.errors["code"]))
        # Halaman barang: tombol pulihkan, tanpa pilihan "dijual".
        r = self.client.get(self.url("barang-ubah", p.pk))
        self.assertContains(r, "Pulihkan")
        self.assertNotIn("is_active", r.context["form"].fields)
        self.client.post(self.url("barang-pulihkan", p.pk))
        p.refresh_from_db()
        self.assertFalse(p.is_archived)
        self.assertTrue(p.is_active)

    def test_sold_product_is_archived(self):
        p = self.product()
        make_cashier(self.store)
        kasir = store_client()
        kasir_login(kasir)
        self.assertEqual(pay(kasir, [{"id": p.pk, "qty": 1}], paid=5000).status_code, 201)
        self.client.post(self.url("barang-hapus", p.pk))
        self.assertTrue(Product.objects.get(pk=p.pk).is_archived)
        self.assertNotIn(p.pk, [x["id"] for x in kasir.get("/kasir/").context["pos_data"]["products"]])

    def test_product_without_history_is_deleted(self):
        p = self.product()
        self.assertRedirects(self.client.post(self.url("barang-hapus", p.pk)), self.url("barang") + "?ok=barang-hapus")
        self.assertFalse(Product.objects.filter(pk=p.pk).exists())

    def test_import_and_export_skip_archived(self):
        p = self.product(name="Aqua", code="8886008101053", track_stock=True)
        services.adjust_stock(p, delta=1)
        services.remove_product(p)
        export = self.client.get(self.url("barang-ekspor")).content.decode("utf-8-sig")
        self.assertNotIn("Aqua", export)
        csv = "nama;barcode;harga\nAqua Baru;8886008101053;4000\n"
        r = self.client.post(self.url("barang-impor"), {"file": SimpleUploadedFile("b.csv", csv.encode())})
        self.assertContains(r, "diarsipkan", status_code=400)
        self.assertEqual(Product.objects.get(pk=p.pk).name, "Aqua")


class BlindCountTests(OwnerCase):
    def setUp(self):
        super().setUp()
        self.a = self.product("Kopi", 5000, code=EAN, track_stock=True, stock=10)
        self.b = self.product("Gula", 2000, track_stock=True, stock=3)
        self.c = self.product("Teh", 1000)  # belum dihitung stoknya
        self.d = self.product("Susu", 7000, track_stock=True, stock=4)
        self.sheet = self.url("barang-hitung") + f"?id={self.a.pk}&id={self.b.pk}&id={self.c.pk}&id={self.d.pk}"

    def test_sheet_hides_system_numbers(self):
        r = self.client.get(self.sheet)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context["products"]), 4)
        html = r.content.decode()
        for name in ("Kopi", "Gula", "Teh", "Susu"):
            self.assertIn(name, html)
        self.assertNotIn('value="10"', html)
        self.assertNotIn("Tercatat", html)
        self.assertIn("camera=(self)", r["Permissions-Policy"])

    def test_record_count(self):
        r = self.client.post(self.sheet, {f"n{self.a.pk}": "8", f"n{self.b.pk}": "3", f"n{self.c.pk}": "5", f"n{self.d.pk}": ""})
        sc = StockCount.objects.get()
        self.assertRedirects(r, self.url("barang-hitung-hasil", sc.pk))
        self.assertEqual((sc.items, sc.mismatched, sc.short_qty, sc.short_value, sc.over_qty), (3, 1, 2, 10000, 0))
        self.assertEqual(sc.source, StockCount.SOURCE_PICK)
        for p, stock in ((self.a, 8), (self.b, 3), (self.c, 5), (self.d, 4)):
            p.refresh_from_db()
            self.assertEqual(p.stock, stock)
        self.assertTrue(self.c.track_stock)
        self.assertEqual(self.b.stock_moves.get().delta, 0)  # cocok pun tercatat: bukti pernah dihitung
        self.assertFalse(self.d.stock_moves.exists())
        r = self.client.get(self.url("barang-hitung-hasil", sc.pk))
        self.assertContains(r, "mulai dihitung")
        self.assertContains(r, "−Rp10.000")
        self.assertContains(r, "belum tentu dicuri")
        # Riwayat stok barang menautkan hasil hitung.
        self.assertContains(self.client.get(self.url("barang-ubah", self.a.pk)), "tercatat 10, dihitung 8")

    def test_invalid_or_empty_saves_nothing(self):
        self.assertEqual(self.client.post(self.sheet, {f"n{self.a.pk}": "abc"}).status_code, 400)
        self.assertEqual(self.client.post(self.sheet, {}).status_code, 400)
        self.assertFalse(StockCount.objects.exists())
        self.a.refresh_from_db()
        self.assertEqual(self.a.stock, 10)

    def test_foreign_archived_inactive_ignored(self):
        other = make_store(make_member(sub="s2", email="b@gmail.com"), "tokolain")
        foreign = Product.objects.create(store=other, name="Rahasia", price=1, track_stock=True, stock=9)
        off = self.product("Mati", 1, is_active=False, track_stock=True, stock=1)
        url = self.url("barang-hitung") + f"?id={foreign.pk}&id={off.pk}&id={self.a.pk}"
        r = self.client.get(url)
        self.assertEqual([row["p"].pk for row in r.context["products"]], [self.a.pk])
        self.client.post(url, {f"n{foreign.pk}": "0", f"n{self.a.pk}": "10"})
        foreign.refresh_from_db()
        self.assertEqual(foreign.stock, 9)

    def test_random_pick(self):
        for i in range(30):
            self.product(f"Barang {i:02d}", 1000 + i * 500, track_stock=True)
        self.product("Tanpa stok", 1000)
        ids = services.pick_for_count(self.store, 10)
        self.assertEqual(len(set(ids)), 10)
        allowed = set(self.store.products.filter(track_stock=True, is_active=True).values_list("pk", flat=True))
        self.assertTrue(set(ids) <= allowed)
        r = self.client.get(self.url("barang-hitung") + "?acak=10")
        self.assertEqual(r.status_code, 302)
        self.assertIn("sumber=acak", r["Location"])
        self.assertEqual(r["Location"].count("id="), 10)
        picked = [int(v) for k, v in parse_qsl(urlsplit(r["Location"]).query) if k == "id"]
        self.client.post(r["Location"], {f"n{picked[0]}": "0"})
        self.assertEqual(StockCount.objects.get().source, StockCount.SOURCE_RANDOM)

    def test_random_pick_without_tracked_products(self):
        Product.objects.filter(store=self.store).update(track_stock=False)
        r = self.client.get(self.url("barang-hitung") + "?acak=5")
        self.assertRedirects(r, self.url("barang-hitung") + "?kosong=1", fetch_redirect_response=False)
        self.assertContains(self.client.get(r["Location"]), "Belum ada barang yang dihitung stoknya")


class StockReportTests(OwnerCase):
    def test_report_and_download(self):
        p = self.product("Roti", 10000, track_stock=True, stock=20)
        q = self.product("Susu", 7000, track_stock=True, stock=5)
        services.adjust_stock(p, delta=-2, kind=StockMove.KIND_DAMAGED)
        services.adjust_stock(p, delta=-1, kind=StockMove.KIND_PERSONAL, note="sarapan")
        services.adjust_stock(q, set_to=7, note="kiriman lupa dicatat")
        services.record_count(self.store, {p.pk: 15})
        report = services.build_stock_report(self.store, *services.parse_range({})[1:])
        rows = {r["kind"]: (r["qty"], r["value"], r["gain"]) for r in report.rows}
        self.assertEqual(rows, {"rusak": (2, 20000, False), "pribadi": (1, 10000, False), "koreksi": (2, 14000, True)})
        self.assertEqual((report.counts, report.short_qty, report.short_value), (1, 2, 20000))
        r = self.client.get(self.url("laporan"))
        self.assertContains(r, "Barang keluar selain penjualan")
        self.assertContains(r, "Ambil pribadi")
        self.assertContains(r, "bertambah 2")
        text = self.client.get(self.url("laporan-unduh") + "?jenis=stok").content.decode("utf-8-sig")
        self.assertIn("Stok sebelum", text.splitlines()[0])
        self.assertIn("Ambil pribadi;-1;18;17;10000;-10000;;sarapan;pemilik", text)

    def test_barang_page_nudges_counting(self):
        self.product("Roti", 10000, track_stock=True, stock=20)
        r = self.client.get(self.url("barang"))
        self.assertContains(r, "Hitung 10 barang acak")
