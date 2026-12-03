"""Mode maintenance dari panel: pengunjung dapat 503, admin & panel tetap jalan, cakupan subdomain toko."""
from __future__ import annotations

import json
from datetime import timedelta

from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.content.models import SiteSettings
from apps.pos.models import Product

from .helpers import SeededTestCase, login_fully, make_admin
from .test_members import make_member
from .test_pos import kasir_login, make_cashier, make_store, pay, store_client


def set_maintenance(**fields):
    fields.setdefault("maintenance_active", True)
    SiteSettings.objects.filter(pk=1).update(**fields)
    cache.clear()


class MaintenanceTests(SeededTestCase):
    def test_off_by_default(self):
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_visitors_get_503_with_custom_text(self):
        until = timezone.now() + timedelta(hours=2)
        set_maintenance(maintenance_title="Lagi upgrade server", maintenance_message="Baris satu.\n\nBaris <b>dua</b>.",
                        maintenance_until=until)
        for url in ["/", "/aplikasi-kasir/", "/akun/", "/surat/lacak/"]:
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 503)
                self.assertContains(r, "Lagi upgrade server", status_code=503)
                self.assertEqual(r["Cache-Control"], "no-store, max-age=0")
                self.assertTrue(6000 <= int(r["Retry-After"]) <= 7200)
        r = self.client.get("/")
        self.assertContains(r, "<p>Baris satu.</p>", status_code=503)
        self.assertContains(r, "Baris &lt;b&gt;dua&lt;/b&gt;.", status_code=503)  # teks di-escape
        self.assertContains(r, "Perkiraan selesai", status_code=503)

    def test_panel_health_and_admin_still_work(self):
        set_maintenance()
        self.assertEqual(self.client.get(reverse("panel:login")).status_code, 200)
        self.assertEqual(self.client.get("/sehat/").status_code, 200)
        admin = Client(HTTP_HOST="testserver")
        login_fully(admin, make_admin(with_2fa=True))
        r = admin.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Mode maintenance AKTIF")
        self.assertContains(admin.get(reverse("panel:dashboard")), "Mode maintenance aktif")

    def test_store_subdomain_scope(self):
        store = make_store(make_member())
        make_cashier(store)
        kopi = Product.objects.create(store=store, name="Kopi", price=5000)
        kasir = store_client()
        kasir_login(kasir)
        set_maintenance(maintenance_scope=SiteSettings.SCOPE_SITE)
        self.assertEqual(pay(kasir, [{"id": kopi.pk, "qty": 1}], paid=5000).status_code, 201)
        set_maintenance(maintenance_scope=SiteSettings.SCOPE_ALL, maintenance_title="Perbaikan")
        r = pay(kasir, [{"id": kopi.pk, "qty": 1}], paid=5000)
        self.assertEqual(r.status_code, 503)
        self.assertTrue(json.loads(r.content)["maintenance"])
        self.assertEqual(store_client().get("/kasir/masuk/").status_code, 503)

    def test_panel_form(self):
        admin = Client(HTTP_HOST="testserver")
        login_fully(admin, make_admin(with_2fa=True))
        r = admin.get(reverse("panel:pengaturan"))
        self.assertContains(r, "Mode maintenance")
        self.assertContains(r, "Teks maintenance")
        site = SiteSettings.load()
        data = {f: getattr(site, f) for f in ["hero_title", "hero_subtitle", "seo_title", "seo_description", "instagram_username"]}
        data.update({"legal_version": "2026-11-19", "rekening-TOTAL_FORMS": "0", "rekening-INITIAL_FORMS": "0",
                     "maintenance_active": "on", "maintenance_title": "Sebentar ya",
                     "maintenance_message": "Kami sedang memindahkan server.", "maintenance_scope": "situs",
                     "maintenance_until": (timezone.localtime() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")})
        self.assertEqual(admin.post(reverse("panel:pengaturan"), data).status_code, 400)  # waktu sudah lewat
        data["maintenance_until"] = ""
        r = admin.post(reverse("panel:pengaturan"), data)
        self.assertEqual(r.status_code, 302, r.content.decode()[:1500])
        r = Client(HTTP_HOST="testserver").get("/")
        self.assertContains(r, "Kami sedang memindahkan server.", status_code=503)
        self.assertEqual(r["Retry-After"], "1800")
        data.pop("maintenance_active")
        admin.post(reverse("panel:pengaturan"), data)
        self.assertEqual(Client(HTTP_HOST="testserver").get("/").status_code, 200)
