"""Kartu stempel toko: pengaturan pemilik, stempel dari kasir, halaman pelanggan (QR), batal transaksi."""
from __future__ import annotations

import json

from django.test import Client
from django.urls import reverse

from apps.pos import services, stamps
from apps.pos.models import Product, StampCard, StampEvent, StampProgram

from .helpers import SeededTestCase
from .test_members import login_member, make_member
from .test_pos import kasir_login, make_cashier, make_store, pay, store_client

HP = "0812-3456-7890"
HP62 = "6281234567890"


def api(client, **payload):
    return client.post("/kasir/stempel/api/", json.dumps(payload), content_type="application/json",
                       HTTP_ACCEPT="application/json")


class StampBase(SeededTestCase):
    def setUp(self):
        super().setUp()
        self.member = make_member()
        self.store = make_store(self.member)
        self.cashier = make_cashier(self.store)
        self.kopi = Product.objects.create(store=self.store, name="Kopi", price=5000)
        self.program = StampProgram.objects.create(store=self.store, is_active=True, stamps_required=3,
                                                   reward="Gratis 1 Kopi", max_per_day=3)
        self.kasir = store_client()
        kasir_login(self.kasir)

    def sale(self):
        r = pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=5000)
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()["sale"]


class StampServiceTests(StampBase):
    def test_add_redeem_and_limits(self):
        card = stamps.add(self.store, HP62, amount=2)
        self.assertEqual((card.stamps, card.total_stamps), (2, 2))
        with self.assertRaisesMessage(stamps.StampError, "batas 3 per hari"):
            stamps.add(self.store, HP62, amount=2)
        with self.assertRaises(stamps.StampError):
            stamps.redeem(self.store, HP62)  # baru 2 dari 3
        stamps.add(self.store, HP62)
        card, reward = stamps.redeem(self.store, HP62)
        self.assertEqual((card.stamps, card.rewards_redeemed, reward), (0, 1, "Gratis 1 Kopi"))
        self.assertEqual(list(card.events.values_list("kind", "amount")),
                         [("tukar", -3), ("tambah", 1), ("tambah", 2)])
        with self.assertRaises(stamps.StampError):
            stamps.add(self.store, HP62, amount=stamps.MAX_PER_ACTION + 1)

    def test_inactive_program_blocks(self):
        StampProgram.objects.filter(pk=self.program.pk).update(is_active=False)
        self.store.refresh_from_db()
        with self.assertRaises(stamps.StampError):
            stamps.add(self.store, HP62)

    def test_status_and_masking(self):
        card = stamps.add(self.store, HP62, amount=3)
        cs = stamps.status(card, self.program)
        self.assertTrue(cs.full)
        self.assertEqual(cs.slots, [True, True, True])
        self.assertEqual(card.phone_masked, "0812-••••-7890")
        self.assertEqual(card.phone_display, "0812-3456-7890")


class KasirStampTests(StampBase):
    def test_stamp_after_sale_only_once(self):
        sale = self.sale()
        r = api(self.kasir, action="tambah", phone=HP, sale=sale["id"])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["card"]["stamps"], 1)
        self.assertNotIn("3456", r.json()["card"]["phone"])  # kasir hanya melihat nomor tersamar
        r = api(self.kasir, action="tambah", phone="081299998888", sale=sale["id"])
        self.assertEqual(r.status_code, 400)
        self.assertIn("sudah diberi stempel", r.json()["error"])
        self.assertEqual(StampEvent.objects.get(kind="tambah").sale_id, sale["id"])

    def test_pos_shows_stamp_form_only_when_active(self):
        r = self.kasir.get("/kasir/")
        self.assertContains(r, "data-stamp-form")
        self.assertContains(r, 'href="/kasir/stempel/"')
        StampProgram.objects.filter(pk=self.program.pk).update(is_active=False)
        r = self.kasir.get("/kasir/")
        self.assertNotContains(r, "data-stamp-form")

    def test_redeem_via_api(self):
        stamps.add(self.store, HP62, amount=3)
        r = api(self.kasir, action="cek", phone=HP)
        self.assertTrue(r.json()["card"]["full"])
        r = api(self.kasir, action="tukar", phone=HP)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["card"]["stamps"], 0)
        self.assertEqual(api(self.kasir, action="tukar", phone=HP).status_code, 400)
        self.assertEqual(api(self.kasir, action="cek", phone="123").status_code, 400)

    def test_requires_cashier_login(self):
        self.assertEqual(api(store_client(), action="cek", phone=HP).status_code, 401)
        self.assertEqual(store_client().get("/kasir/stempel/").status_code, 302)

    def test_kasir_page(self):
        self.assertContains(self.kasir.get("/kasir/stempel/"), "Nomor HP pelanggan")
        r = self.kasir.post("/kasir/stempel/", {"hp": HP, "aksi": "tambah", "jumlah": "3"})
        self.assertContains(r, "3 stempel ditambahkan")
        self.assertContains(r, "Tukar hadiah")
        r = self.kasir.post("/kasir/stempel/", {"hp": HP, "aksi": "tukar"})
        self.assertContains(r, "Hadiah ditukar: Gratis 1 Kopi")
        r = self.kasir.post("/kasir/stempel/", {"hp": HP, "aksi": "tambah", "jumlah": "1"})
        self.assertEqual(r.status_code, 400)  # batas 3 per hari
        r = self.kasir.post("/kasir/stempel/", {"hp": "abc", "aksi": "cek"})
        self.assertEqual(r.status_code, 400)

    def test_void_revokes_stamp(self):
        sale = self.sale()
        api(self.kasir, action="tambah", phone=HP, sale=sale["id"])
        services.void_sale(self.store.sales.get(pk=sale["id"]), "salah input")
        card = StampCard.objects.get()
        self.assertEqual((card.stamps, card.total_stamps), (0, 0))
        r = api(self.kasir, action="tambah", phone=HP, sale=sale["id"])
        self.assertEqual(r.status_code, 400)  # transaksi batal tidak bisa diberi stempel

    def test_cannot_use_other_store_sale(self):
        other = make_store(make_member(sub="s2", email="b@gmail.com"), "tokolain")
        other_cashier = make_cashier(other, "kasir2")
        other_sale = services.checkout(other_cashier, {"key": "abcdefgh9", "method": "qris", "items": [
            {"id": Product.objects.create(store=other, name="Teh", price=3000).pk, "qty": 1}]}).sale
        r = api(self.kasir, action="tambah", phone=HP, sale=other_sale.pk)
        # sale milik toko lain diabaikan (tidak ditautkan), stempel tetap untuk toko ini saja
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(StampEvent.objects.get().sale_id)
        self.assertFalse(StampCard.objects.filter(store=other).exists())


class PublicStampTests(StampBase):
    def test_lookup_remembers_phone(self):
        stamps.add(self.store, HP62, amount=2)
        client = store_client()
        r = client.get("/stempel/")
        self.assertContains(r, "Nomor HP Anda")
        self.assertEqual(r["Cache-Control"], "private, no-store")
        r = client.post("/stempel/", {"hp": HP})
        self.assertEqual(r.status_code, 302)
        r = client.get("/stempel/")
        self.assertContains(r, "2 / 3 stempel")
        self.assertContains(r, "Gratis 1 Kopi")
        self.assertNotContains(r, "3456")  # nomor tersamar
        r = client.post("/stempel/", {"aksi": "ganti"})
        self.assertContains(client.get("/stempel/"), "Nomor HP Anda")

    def test_unknown_phone_and_invalid(self):
        client = store_client()
        client.post("/stempel/", {"hp": "081211112222"})
        self.assertContains(client.get("/stempel/"), "Belum ada stempel")
        self.assertEqual(store_client().post("/stempel/", {"hp": "12"}).status_code, 400)

    def test_inactive_and_rate_limit(self):
        StampProgram.objects.filter(pk=self.program.pk).update(is_active=False)
        self.assertContains(store_client().get("/stempel/"), "sedang tidak tersedia")
        StampProgram.objects.filter(pk=self.program.pk).update(is_active=True)
        client = store_client()
        for _ in range(20):
            client.post("/stempel/", {"hp": "12"})
        self.assertEqual(client.post("/stempel/", {"hp": HP}).status_code, 429)

    def test_forged_cookie_ignored(self):
        client = store_client()
        client.cookies["hp_stempel"] = HP62
        self.assertContains(client.get("/stempel/"), "Nomor HP Anda")


class OwnerStampTests(SeededTestCase):
    def setUp(self):
        super().setUp()
        self.member = make_member()
        self.store = make_store(self.member)
        login_member(self.client, self.member)
        self.url = lambda name, *args: reverse(f"toko:{name}", args=["warungbudi", *args])

    def test_settings_qr_poster(self):
        r = self.client.get(self.url("stempel"))
        self.assertContains(r, "Kartu stempel")
        self.assertNotContains(r, "qr-svg")
        self.assertRedirects(self.client.get(self.url("stempel-poster")), self.url("stempel"))
        r = self.client.post(self.url("stempel"), {"is_active": "on", "stamps_required": "8", "reward": "  Diskon   20% ",
                                                   "terms": "", "max_per_day": "2"})
        self.assertRedirects(r, self.url("stempel") + "?ok=stempel")
        program = StampProgram.objects.get(store=self.store)
        self.assertEqual((program.stamps_required, program.reward, program.max_per_day), (8, "Diskon 20%", 2))
        r = self.client.get(self.url("stempel"))
        self.assertContains(r, "qr-svg")
        self.assertContains(r, "warungbudi.hansproject.app/stempel/")
        r = self.client.get(self.url("stempel-poster"))
        self.assertContains(r, "Kumpulkan <b>8 stempel</b>")
        bad = self.client.post(self.url("stempel"), {"stamps_required": "1", "reward": "", "max_per_day": "2"})
        self.assertEqual(bad.status_code, 400)

    def test_card_list_adjust_delete(self):
        StampProgram.objects.create(store=self.store, is_active=True, stamps_required=5, reward="Kopi")
        card = stamps.add(self.store, HP62, amount=2)
        r = self.client.get(self.url("stempel") + "?q=0812")
        self.assertContains(r, "0812-3456-7890")
        self.assertContains(self.client.get(self.url("stempel") + "?q=0899"), "Tidak ada nomor yang cocok")
        r = self.client.get(self.url("stempel-kartu", card.pk))
        self.assertEqual(r.status_code, 200)
        r = self.client.post(self.url("stempel-kartu", card.pk), {"aksi": "koreksi", "stamps": "4", "note": "salah input"})
        self.assertRedirects(r, self.url("stempel-kartu", card.pk) + "?ok=stempel-koreksi")
        card.refresh_from_db()
        self.assertEqual(card.stamps, 4)
        self.assertEqual(card.events.first().note, "salah input")
        r = self.client.post(self.url("stempel-kartu", card.pk), {"aksi": "hapus"})
        self.assertRedirects(r, self.url("stempel") + "?ok=stempel-hapus")
        self.assertFalse(StampCard.objects.exists())

    def test_other_owner_cannot_see_cards(self):
        StampProgram.objects.create(store=self.store, is_active=True, stamps_required=5, reward="Kopi")
        card = stamps.add(self.store, HP62)
        other = Client(HTTP_HOST="testserver")
        login_member(other, make_member(sub="s2", email="b@gmail.com"))
        self.assertEqual(other.get(self.url("stempel")).status_code, 404)
        self.assertEqual(other.get(self.url("stempel-kartu", card.pk)).status_code, 404)
