"""Kontrol kasir (riset anti-curang, tahap 3): akun per karyawan, persetujuan SESUDAH kejadian
(antrian tidak menunggu pemilik), shift dengan setoran hitung buta, hitung stok oleh kasir."""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from apps.pos import review as reviews
from apps.pos import services
from apps.pos.models import Approval, CountPlan, Product, Sale, Shift, StockCount, StockMove, Store

from .test_members import make_member
from .test_pos import kasir_login, make_cashier, make_store, pay, store_client
from .test_pos_stok import OwnerCase


class KasirCase(OwnerCase):
    def setUp(self):
        super().setUp()
        self.cashier = make_cashier(self.store)
        self.kasir = store_client()
        kasir_login(self.kasir)
        self.kopi = self.product("Kopi", 10000, track_stock=True, stock=20)


class DiscountApprovalTests(KasirCase):
    def test_big_discount_saved_immediately_and_waits_for_owner(self):
        # 30% >= batas 20%: tetap tersimpan langsung (201), kasir memilih alasan.
        r = pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=7000, discount_type="persen", discount_value=30,
                discount_reason="Pelanggan tetap")
        self.assertEqual(r.status_code, 201)
        self.assertTrue(r.json()["sale"]["approval"])
        sale = Sale.objects.get()
        self.assertEqual((sale.status, sale.total), (Sale.STATUS_DONE, 7000))
        a = Approval.objects.get()
        self.assertEqual((a.kind, a.status, a.reason, a.amount, a.requested_by),
                         (Approval.KIND_DISCOUNT, Approval.PENDING, "Pelanggan tetap", 3000, "kasir1"))
        # Diskon kecil: tanpa persetujuan. Tanpa alasan (aplikasi lama): tetap tersimpan, ditandai.
        pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=10000, discount_type="rp", discount_value=1000)
        self.assertEqual(Approval.objects.count(), 1)
        r = pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=10000, discount_type="rp", discount_value=5000)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Approval.objects.latest("pk").reason, services.NO_REASON)

        # Pemilik melihat & memutuskan belakangan.
        self.assertContains(self.client.get(self.url("ringkasan")), "Persetujuan dari kasir")
        self.assertTrue(any(lbl == "Persetujuan" for _, lbl, _, _ in services.overview([self.store]).alerts))
        page = self.client.get(self.url("persetujuan"))
        self.assertContains(page, "Pelanggan tetap")
        self.assertContains(page, "2 menunggu")
        r = self.client.post(self.url("persetujuan"), {"aksi": "tolak", "id": a.pk, "note": "jangan diulang"})
        self.assertRedirects(r, self.url("persetujuan") + "?ok=tolak")
        a.refresh_from_db()
        self.assertEqual((a.status, a.note, a.decided_by), (Approval.REJECTED, "jangan diulang", "pemilik"))
        self.assertEqual(Sale.objects.get(pk=sale.pk).status, Sale.STATUS_DONE)  # transaksi tidak berubah
        self.client.post(self.url("persetujuan"), {"aksi": "setuju-semua"})
        self.assertFalse(Approval.objects.filter(status=Approval.PENDING).exists())
        self.assertFalse(any(lbl == "Persetujuan" for _, lbl, _, _ in services.overview([self.store]).alerts))

    def test_foreign_approval_and_bad_action(self):
        other = make_store(make_member(sub="s2", email="b@gmail.com"), "tokolain")
        p = Product.objects.create(store=other, name="X", price=10000)
        sale = services.checkout(make_cashier(other, "kasir9"), {
            "key": "lain-0001", "items": [{"id": p.pk, "qty": 1}], "method": "qris",
            "discount_type": "persen", "discount_value": 50}).sale
        a = sale.approvals.get()
        self.assertEqual(self.client.post(self.url("persetujuan"), {"aksi": "setuju", "id": a.pk}).status_code, 404)
        pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=5000, discount_type="persen", discount_value=50)
        mine = Approval.objects.get(store=self.store)
        self.assertEqual(self.client.post(self.url("persetujuan"), {"aksi": "hapus", "id": mine.pk}).status_code, 400)
        # Dari halaman transaksi: kembali ke transaksi.
        r = self.client.post(self.url("persetujuan"), {"aksi": "setuju", "id": mine.pk, "kembali": "transaksi"})
        self.assertRedirects(r, self.url("transaksi-detail", mine.sale_id) + "?ok=setuju")
        self.assertContains(self.client.get(self.url("transaksi-detail", mine.sale_id)), "Disetujui")

    def test_weekly_review_skips_approved_discounts(self):
        pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=5000, discount_type="persen", discount_value=50,
            discount_reason="Promo toko")
        week = reviews.week_start_of(timezone.localdate())
        alarm = {a.key: a for a in reviews.build_review(self.store, week).alarms}["diskon"]
        self.assertEqual((alarm.count, alarm.items[0]["flag"]), (1, "menunggu"))
        services.decide(Approval.objects.get(), True)
        alarm = {a.key: a for a in reviews.build_review(self.store, week).alarms}["diskon"]
        self.assertEqual(alarm.count, 0)


class VoidRequestTests(KasirCase):
    def setUp(self):
        super().setUp()
        self.sale_id = pay(self.kasir, [{"id": self.kopi.pk, "qty": 2}], paid=20000).json()["sale"]["id"]

    def test_request_then_owner_approves(self):
        history = self.kasir.get("/kasir/riwayat/")
        self.assertContains(history, "Ajukan batal")
        self.assertNotContains(history, "Rp20.000</b>")  # tanpa total penjualan (setoran dihitung buta)
        url = f"/kasir/batal/{self.sale_id}/"
        self.assertEqual(self.kasir.post(url, {"reason": "x"}).status_code, 400)
        r = self.kasir.post(url, {"reason": "pelanggan batal beli"})
        self.assertRedirects(r, url, fetch_redirect_response=False)
        sale = Sale.objects.get(pk=self.sale_id)
        self.assertEqual(sale.status, Sale.STATUS_DONE)  # tetap tercatat sampai pemilik setuju
        self.assertContains(self.kasir.get(url), "Menunggu")
        self.assertContains(self.kasir.get("/kasir/riwayat/"), "menunggu")
        self.assertEqual(Approval.objects.count(), 1)
        self.kasir.post(url, {"reason": "lagi"})
        self.assertEqual(Approval.objects.count(), 1)

        a = Approval.objects.get()
        self.client.post(self.url("persetujuan"), {"aksi": "setuju", "id": a.pk})
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.STATUS_VOID)
        self.assertIn("pelanggan batal beli", sale.void_reason)
        self.kopi.refresh_from_db()
        self.assertEqual(self.kopi.stock, 20)  # stok kembali
        self.assertEqual(Approval.objects.get().status, Approval.APPROVED)

    def test_reject_keeps_sale_and_shows_in_review(self):
        services.request_void(Sale.objects.get(pk=self.sale_id), self.cashier, "salah input")
        services.decide(Approval.objects.get(), False, "uang tidak dikembalikan")
        self.assertEqual(Sale.objects.get(pk=self.sale_id).status, Sale.STATUS_DONE)
        week = reviews.week_start_of(timezone.localdate())
        alarm = {a.key: a for a in reviews.build_review(self.store, week).alarms}["minta-batal"]
        self.assertEqual((alarm.count, alarm.items[0]["flag"]), (1, "ditolak"))

    def test_owner_void_resolves_request(self):
        sale = Sale.objects.get(pk=self.sale_id)
        services.request_void(sale, self.cashier, "salah input")
        self.client.post(self.url("transaksi-detail", sale.pk), {"reason": "dicek pemilik"})
        self.assertEqual(Approval.objects.get().status, Approval.APPROVED)

    def test_only_own_recent_sales(self):
        other = make_cashier(self.store, "kasir2")
        kasir2 = store_client()
        kasir_login(kasir2, "kasir2")
        self.assertEqual(kasir2.get(f"/kasir/batal/{self.sale_id}/").status_code, 404)
        self.assertNotContains(kasir2.get("/kasir/riwayat/"), f"/kasir/batal/{self.sale_id}/")
        sale = Sale.objects.get(pk=self.sale_id)
        Sale.objects.filter(pk=sale.pk).update(created_at=timezone.now() - timedelta(days=3))
        sale.refresh_from_db()
        with self.assertRaisesMessage(services.ApprovalError, "sudah lewat"):
            services.request_void(sale, self.cashier, "terlambat")
        with self.assertRaisesMessage(services.ApprovalError, "Hanya kasir"):
            services.request_void(sale, other, "bukan punya saya")


class ShiftTests(KasirCase):
    def test_required_shift_blind_close(self):
        Store.objects.filter(pk=self.store.pk).update(require_shift=True)
        self.assertRedirects(self.kasir.get("/kasir/"), "/kasir/shift/")
        r = self.kasir.get("/kasir/shift/")
        self.assertContains(r, "Buka shift")
        self.assertEqual(self.kasir.post("/kasir/shift/", {"aksi": "buka", "opening_cash": ""}).status_code, 400)
        r = self.kasir.post("/kasir/shift/", {"aksi": "buka", "opening_cash": "Rp100.000"})
        self.assertRedirects(r, "/kasir/", fetch_redirect_response=False)
        shift = Shift.objects.get()
        self.assertEqual((shift.opening_cash, shift.cashier, shift.is_open), (100000, self.cashier, True))
        self.assertContains(self.kasir.get("/kasir/"), "Tutup shift")

        pay(self.kasir, [{"id": self.kopi.pk, "qty": 2}], paid=50000)  # tunai 20.000
        pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], method="qris")  # nontunai 10.000
        self.assertEqual(Sale.objects.filter(shift=shift).count(), 2)

        page = self.kasir.get("/kasir/shift/").content.decode()
        self.assertNotIn("120.000", page)  # angka seharusnya tidak ditampilkan
        self.assertNotIn("20.000", page)
        r = self.kasir.post("/kasir/shift/", {"aksi": "tutup", "counted_cash": "115.000", "note": "beli es batu 5rb"})
        self.assertEqual(r.status_code, 302)
        done = self.kasir.get(r["Location"]).content.decode()
        self.assertIn("115.000", done)
        self.assertNotIn("120.000", done)
        self.assertNotIn("5.000", done.replace("115.000", ""))
        shift.refresh_from_db()
        self.assertEqual((shift.expected_cash, shift.counted_cash, shift.difference, shift.cash_total, shift.noncash_total,
                          shift.sales_count), (120000, 115000, -5000, 20000, 10000, 2))
        # Selisih 5.000 = batas wajar: tidak masuk alarm. Batas diturunkan: masuk.
        week = reviews.week_start_of(timezone.localdate())
        self.assertEqual({a.key: a for a in reviews.build_review(self.store, week).alarms}["shift"].count, 0)
        Store.objects.filter(pk=self.store.pk).update(shift_tolerance=1000)
        self.store.refresh_from_db()
        alarm = {a.key: a for a in reviews.build_review(self.store, week).alarms}["shift"]
        self.assertEqual((alarm.count, alarm.items[0]["flag"]), (1, "selisih"))

        # Pemilik melihat selisihnya, menandai sudah diperiksa.
        detail = self.client.get(self.url("shift-detail", shift.pk))
        self.assertContains(detail, "−Rp5.000")
        self.assertContains(detail, "beli es batu")
        self.assertContains(self.client.get(self.url("shift")), "kasir1")
        self.client.post(self.url("shift-detail", shift.pk), {"aksi": "periksa", "owner_note": "sudah ada nota"})
        shift.refresh_from_db()
        self.assertEqual(shift.owner_note, "sudah ada nota")
        self.assertIsNotNone(shift.checked_at)
        self.assertContains(self.client.get(self.url("laporan")), "Per kasir")

    def test_payment_never_blocked_by_missing_shift(self):
        Store.objects.filter(pk=self.store.pk).update(require_shift=True)
        self.cashier.store.refresh_from_db()
        r = pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=10000)
        self.assertEqual(r.status_code, 201)
        shift = Shift.objects.get()
        self.assertEqual((shift.opened_by, Sale.objects.get().shift), (Shift.BY_SYSTEM, shift))

    def test_optional_shift_and_owner_force_close(self):
        pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=10000)
        self.assertIsNone(Sale.objects.get().shift)  # shift tidak wajib: tanpa shift tetap jalan
        self.kasir.post("/kasir/shift/", {"aksi": "buka", "opening_cash": "0"})
        self.assertEqual(self.kasir.post("/kasir/shift/", {"aksi": "buka", "opening_cash": "0"}).status_code, 400)
        shift = Shift.objects.get()
        self.assertContains(self.client.get(self.url("ringkasan")), "masih buka")
        Shift.objects.filter(pk=shift.pk).update(opened_at=timezone.now() - timedelta(hours=30))
        week = reviews.week_start_of(timezone.localdate())
        if reviews.week_start_of((timezone.now() - timedelta(hours=30)).date()) == week:
            alarm = {a.key: a for a in reviews.build_review(self.store, week).alarms}["shift"]
            self.assertEqual(alarm.items[0]["flag"], "belum ditutup")
        r = self.client.post(self.url("shift-detail", shift.pk), {"aksi": "tutup"})
        self.assertRedirects(r, self.url("shift-detail", shift.pk) + "?ok=shift-tutup")
        shift.refresh_from_db()
        self.assertEqual((shift.closed_by, shift.counted_cash, shift.difference), (Shift.BY_OWNER, None, None))

    def test_foreign_shift_hidden(self):
        other = make_store(make_member(sub="s2", email="b@gmail.com"), "tokolain")
        sh = services.open_shift(make_cashier(other, "kasir9"), 0)
        self.assertEqual(self.client.get(self.url("shift-detail", sh.pk)).status_code, 404)


class CashierCountTests(KasirCase):
    def setUp(self):
        super().setUp()
        for i in range(12):
            self.product(f"Barang {i:02d}", 1000 + i * 100, track_stock=True, stock=5)

    def test_blind_daily_count_by_cashier(self):
        self.assertContains(self.kasir.get("/kasir/"), "Hitung stok")
        r = self.kasir.get("/kasir/hitung/")
        self.assertEqual(r.status_code, 200)
        plan = CountPlan.objects.get()
        html = r.content.decode()
        self.assertNotIn('value="5"', html)
        self.assertIn("camera=(self)", r["Permissions-Policy"])
        r = self.kasir.post("/kasir/hitung/", {f"n{pk}": "4" for pk in plan.ids})
        self.assertRedirects(r, "/kasir/hitung/?selesai=1", fetch_redirect_response=False)
        thanks = self.kasir.get(r["Location"]).content.decode()
        self.assertNotIn("selisih", thanks.lower())
        sc = StockCount.objects.get()
        self.assertEqual((sc.source, sc.by, sc.plan, sc.mismatched), (StockCount.SOURCE_DAILY, "kasir1", plan, 10))
        self.assertTrue(StockMove.objects.filter(count=sc, by="kasir1").exists())
        # Sudah dikerjakan: tidak bisa diulang, menu tidak tampil lagi.
        self.assertContains(self.kasir.get("/kasir/hitung/"), "sudah dikerjakan")
        self.assertNotContains(self.kasir.get("/kasir/"), "/kasir/hitung/")
        self.kasir.post("/kasir/hitung/", {f"n{plan.ids[0]}": "1"})
        self.assertEqual(StockCount.objects.count(), 1)
        # Pemilik melihat hasilnya.
        self.assertContains(self.client.get(self.url("barang-hitung-hasil", sc.pk)), "kasir1")

    def test_disabled(self):
        Store.objects.filter(pk=self.store.pk).update(cashier_count=False)
        self.assertNotContains(self.kasir.get("/kasir/"), "/kasir/hitung/")
        self.assertContains(self.kasir.get("/kasir/hitung/"), "Tidak ada hitung stok")
        self.assertFalse(CountPlan.objects.exists())


class CashierReportTests(KasirCase):
    def test_per_cashier_numbers(self):
        make_cashier(self.store, "kasir2")
        kasir2 = store_client()
        kasir_login(kasir2, "kasir2")
        pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=10000)
        pay(kasir2, [{"id": self.kopi.pk, "qty": 2}], paid=10000, discount_type="persen", discount_value=50)
        services.decide(Approval.objects.get(), False)
        today = timezone.localdate()
        rows = {r["name"]: r for r in services.build_cashier_report(self.store, today, today)}
        self.assertEqual((rows["kasir1"]["count"], rows["kasir1"]["revenue"]), (1, 10000))
        self.assertEqual((rows["kasir2"]["discount"], rows["kasir2"]["approval_rejected"]), (10000, 1))
        # Riwayat kasir hanya transaksi akunnya sendiri.
        self.assertEqual(len(kasir2.get("/kasir/riwayat/").context["sales"]), 1)
