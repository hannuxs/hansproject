"""Hitung stok harian (daftar acak terkunci per hari) dan tinjauan mingguan pemilik (alarm + tanda sudah ditinjau)."""
from __future__ import annotations

from datetime import datetime, time, timedelta

from django.utils import timezone

from apps.pos import review as reviews
from apps.pos import services
from apps.pos.models import CountPlan, Sale, StampCard, StampEvent, StockCount, StockMove, Store, WeeklyReview

from .test_members import make_member
from .test_pos_stok import OwnerCase


def at(day, hour=10):
    return timezone.make_aware(datetime.combine(day, time(hour)), timezone.get_current_timezone())


class DailyCountTests(OwnerCase):
    def setUp(self):
        super().setUp()
        for i in range(15):
            self.product(f"Barang {i:02d}", 1000 + i * 100, track_stock=True, stock=5)

    def test_plan_is_fixed_for_the_day(self):
        r = self.client.get(self.url("barang-hitung") + "?harian=1")
        self.assertEqual(r.status_code, 200)
        plan = CountPlan.objects.get()
        self.assertEqual(len(plan.ids), 10)
        self.assertEqual(sorted(row["p"].pk for row in r.context["products"]), sorted(plan.ids))
        self.assertContains(r, "Hitung stok hari ini")
        # Dibuka lagi: daftar sama, tidak diacak ulang.
        r = self.client.get(self.url("barang-hitung") + "?harian=1")
        self.assertEqual(CountPlan.objects.count(), 1)
        self.assertEqual(sorted(row["p"].pk for row in r.context["products"]), sorted(plan.ids))

    def test_count_then_done(self):
        self.assertContains(self.client.get(self.url("ringkasan")), "Mulai")
        self.client.get(self.url("barang-hitung") + "?harian=1")
        plan = CountPlan.objects.get()
        url = self.url("barang-hitung") + "?harian=1"
        r = self.client.post(url, {f"n{pk}": "5" for pk in plan.ids})
        sc = StockCount.objects.get()
        self.assertRedirects(r, self.url("barang-hitung-hasil", sc.pk))
        self.assertEqual((sc.source, sc.plan, sc.items, sc.mismatched), (StockCount.SOURCE_DAILY, plan, 10, 0))
        # Sudah dikerjakan: membuka lagi langsung ke hasilnya, tidak bisa mengulang hari ini.
        self.assertRedirects(self.client.get(url), self.url("barang-hitung-hasil", sc.pk))
        self.assertEqual(self.client.post(url, {f"n{plan.ids[0]}": "1"}).status_code, 302)
        self.assertEqual(StockCount.objects.count(), 1)
        r = self.client.get(self.url("ringkasan"))
        self.assertContains(r, "Sudah dikerjakan")
        self.assertContains(self.client.get(self.url("barang-hitung")), "sudah dikerjakan")

    def test_disabled_or_nothing_tracked(self):
        Store.objects.filter(pk=self.store.pk).update(daily_count_size=0)
        r = self.client.get(self.url("barang-hitung") + "?harian=1")
        self.assertRedirects(r, self.url("barang-hitung") + "?kosong=1", fetch_redirect_response=False)
        self.assertNotContains(self.client.get(self.url("ringkasan")), "Hitung stok hari ini")
        self.assertFalse(CountPlan.objects.exists())


class WeeklyReviewTests(OwnerCase):
    def setUp(self):
        super().setUp()
        Store.objects.filter(pk=self.store.pk).update(created_at=timezone.now() - timedelta(days=40))
        self.store.refresh_from_db()
        self.week = reviews.last_week_start()
        wed = self.week + timedelta(days=2)
        n = iter(range(1, 100))

        def sale(subtotal, discount=0, **kw):
            i = next(n)
            return Sale.objects.create(
                store=self.store, cashier_name="kasir1", number=f"{i:05d}", client_key=f"kunci-{i:08d}",
                created_at=at(wed), subtotal=subtotal, discount=discount, total=subtotal - discount, paid=subtotal,
                discount_type="rp" if discount else "", discount_value=discount, **kw,
            )

        sale(10000)
        sale(20000, 5000)  # 25% -> diskon besar
        sale(20000, 2000)  # 10% -> tidak
        sale(15000, status=Sale.STATUS_VOID, void_reason="salah input", voided_at=at(wed, 11))
        self.roti = self.product("Roti", 10000, track_stock=True, stock=20)
        services.adjust_stock(self.roti, delta=-2, kind=StockMove.KIND_LOST, note="tidak ketemu")
        services.record_count(self.store, {self.roti.pk: 17})
        services.record_count(self.store, {self.roti.pk: 16})
        StockMove.objects.update(created_at=at(wed, 18))
        StockCount.objects.update(created_at=at(wed, 18))
        self.product("Susu", 7000, track_stock=True, stock=-3)
        card = StampCard.objects.create(store=self.store, phone="081234567890", stamps=3)
        StampEvent.objects.create(card=card, kind=StampEvent.KIND_ADD, amount=3, by="kasir1")
        StampEvent.objects.update(created_at=at(wed, 12))

    def test_alarms(self):
        review = reviews.build_review(self.store, self.week)
        alarms = {a.key: a for a in review.alarms}
        self.assertFalse(review.running)
        self.assertEqual(review.sales_count, 3)
        self.assertEqual(alarms["batal"].count, 1)
        self.assertIn("salah input", alarms["batal"].items[0]["sub"])
        self.assertEqual(alarms["diskon"].count, 1)
        self.assertIn("2 transaksi", alarms["diskon"].summary)
        self.assertEqual(alarms["keluar"].count, 1)
        self.assertEqual(alarms["selisih"].count, 2)
        self.assertEqual({it["flag"] for it in alarms["selisih"].items}, {"kurang berulang"})
        self.assertEqual(alarms["minus"].count, 1)
        self.assertEqual(alarms["stempel"].count, 1)
        self.assertIn("1 nomor", alarms["stempel"].summary)
        self.assertNotIn("081234567890", alarms["stempel"].summary + alarms["stempel"].items[0]["text"])  # tersamar
        self.assertEqual(alarms["harian"].count, 7)
        self.assertEqual(review.findings, 7)
        # Batas diskon dinaikkan -> diskon 25% tidak lagi masuk.
        Store.objects.filter(pk=self.store.pk).update(review_discount_pct=30)
        self.store.refresh_from_db()
        self.assertEqual({a.key: a for a in reviews.build_review(self.store, self.week).alarms}["diskon"].count, 0)

    def test_page_mark_reviewed_and_settings(self):
        url = self.url("tinjauan") + f"?minggu={self.week.isoformat()}"
        r = self.client.get(url)
        self.assertContains(r, "7 hal perlu dicek")
        self.assertContains(r, "Transaksi dibatalkan")
        self.assertContains(r, "kurang berulang")
        self.assertContains(self.client.get(self.url("ringkasan")), "Tinjauan minggu lalu")
        overview = services.overview([self.store])
        self.assertTrue(any(label == "Tinjauan" for _, label, _, _ in overview.alerts))

        r = self.client.post(url, {"aksi": "tinjau", "note": "diskon untuk pelanggan tetap"})
        self.assertRedirects(r, self.url("tinjauan") + f"?minggu={self.week.isoformat()}&ok=tinjauan")
        done = WeeklyReview.objects.get()
        self.assertEqual((done.findings, done.note), (7, "diskon untuk pelanggan tetap"))
        self.client.post(url, {"aksi": "tinjau", "note": "lagi"})
        self.assertEqual(WeeklyReview.objects.count(), 1)
        self.assertContains(self.client.get(url), "Sudah ditinjau")
        self.assertFalse(reviews.review_needed(self.store))
        self.assertFalse(any(label == "Tinjauan" for _, label, _, _ in services.overview([self.store]).alerts))

        # Minggu berjalan belum bisa ditandai.
        current = reviews.week_start_of(timezone.localdate())
        r = self.client.post(self.url("tinjauan") + f"?minggu={current.isoformat()}", {"aksi": "tinjau"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(WeeklyReview.objects.count(), 1)

        r = self.client.post(url, {"aksi": "batas", "daily_count_size": "5"})
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertEqual(self.store.daily_count_size, 5)
        self.assertEqual(self.client.post(url, {"aksi": "batas", "daily_count_size": "7"}).status_code, 400)

    def test_week_parsing(self):
        today = timezone.localdate()
        self.assertEqual(reviews.parse_week("", today), reviews.last_week_start(today))
        self.assertEqual(reviews.parse_week("bukan-tanggal", today), reviews.last_week_start(today))
        self.assertEqual(reviews.parse_week((today + timedelta(days=30)).isoformat(), today), reviews.week_start_of(today))
        self.assertEqual(reviews.parse_week((self.week + timedelta(days=3)).isoformat(), today), self.week)

    def test_quiet_or_new_store_not_nagged(self):
        Sale.objects.all().delete()
        self.assertFalse(reviews.review_needed(self.store))
        new = Store.objects.create(subscription=self.store.subscription, owner=self.member, subdomain="tokobaru", name="Baru")
        self.assertFalse(reviews.review_needed(new))
        self.assertEqual(self.client.get(reverse_toko("tinjauan", "tokobaru")).status_code, 200)

    def test_foreign_store(self):
        other = make_member(sub="s2", email="b@gmail.com")
        foreign = Store.objects.create(subscription=self.store.subscription, owner=other, subdomain="tokolain", name="X")
        self.assertEqual(self.client.get(reverse_toko("tinjauan", foreign.subdomain)).status_code, 404)


def reverse_toko(name, sub):
    from django.urls import reverse
    return reverse(f"toko:{name}", args=[sub])
