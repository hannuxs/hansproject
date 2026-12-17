"""Modul puskesmas, tahap 2: puskesmas, akun nakes, dan login nakes.

Semua nama di sini dikarang. Tidak ada data pasien, dan tes tidak pernah menghubungi kemkes.go.id.
"""
from __future__ import annotations

import io
from datetime import timedelta
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import ProtectedError
from django.test import Client, override_settings
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from apps.faskes import nakes_auth
from apps.faskes.forms import FaskesAdminForm
from apps.faskes.models import Faskes, Nakes, SesiNakes
from apps.members.models import Member
from apps.pos import services as pos_services
from apps.pos import subdomains

from .helpers import SeededTestCase, login_fully, make_admin
from .test_members import login_member, make_member
from .test_pos import kasir_login, make_cashier, make_store, store_client

PW = "Bidan-Jaga-Pagi-Contoh-2026"
PW_BARU = "Perawat-Shift-Malam-Contoh-27"
SUB = "pkm-contoh"


def make_faskes(pengelola, sub=SUB, nama="Puskesmas Contoh", **kwargs) -> Faskes:
    return Faskes.objects.create(pengelola=pengelola, subdomain=sub, nama=nama, **kwargs)


def make_nakes(faskes, username="siti", nama="Siti Contoh", password=PW, must_change=False) -> Nakes:
    nakes = Nakes(faskes=faskes, username=username, nama=nama)
    nakes_auth.set_password(nakes, password, must_change=must_change)
    nakes.save()
    return nakes


def nakes_client(sub=SUB) -> Client:
    return Client(HTTP_HOST=f"{sub}.hansproject.app")


def nakes_login(client, username="siti", password=PW):
    return client.post("/masuk/", {"username": username, "password": password})


class FaskesCase(SeededTestCase):
    def setUp(self):
        super().setUp()
        self.pengelola = make_member(sub="sub-pengelola", email="pengelola@example.com")
        self.faskes = make_faskes(self.pengelola)


# ---------------------------------------------------------------------------
# Alamat: puskesmas dan toko tidak boleh memakai nama yang sama
# ---------------------------------------------------------------------------
class SubdomainTests(FaskesCase):
    def test_faskes_name_is_taken_for_stores(self):
        self.assertTrue(pos_services.subdomain_taken(SUB))
        order = SimpleNamespace(member_id=1, is_addon=False, is_renewal=False, subdomain=SUB)
        self.assertIn("puskesmas", pos_services.activation_problem(order))

    def test_store_name_is_taken_for_faskes(self):
        make_store(self.pengelola, sub="warungbudi")
        form = FaskesAdminForm(data={"nama": "Puskesmas Lain", "subdomain": "warungbudi", "pengelola_email": "pengelola@example.com", "aktif": "on"})
        self.assertFalse(form.is_valid())
        self.assertIn("subdomain", form.errors)

    def test_reserved_names_and_wording(self):
        for name in ("puskesmas", "kemkes", "nakes", "sehat"):
            with self.assertRaises(ValidationError):
                subdomains.validate(name, noun="puskesmas")
        with self.assertRaisesMessage(ValidationError, "alamat puskesmas"):
            subdomains.validate("", noun="puskesmas")
        with self.assertRaisesMessage(ValidationError, "alamat toko"):
            subdomains.validate("")  # pesan toko tidak berubah

    def test_same_faskes_can_keep_its_name(self):
        form = FaskesAdminForm(
            data={"nama": "Puskesmas Contoh Baru", "subdomain": SUB, "pengelola_email": "pengelola@example.com", "aktif": "on"},
            instance=self.faskes,
        )
        self.assertTrue(form.is_valid(), form.errors)


# ---------------------------------------------------------------------------
# Panel pemilik
# ---------------------------------------------------------------------------
class PanelTests(FaskesCase):
    def setUp(self):
        super().setUp()
        login_fully(self.client, make_admin(with_2fa=True))

    def test_owner_creates_faskes_with_manager_email(self):
        other = make_member(sub="sub-2", email="kepala@example.com")
        r = self.client.post(reverse("panel:puskesmas-create"), {
            "nama": "Puskesmas Dua", "subdomain": "pkm-dua", "pengelola_email": "KEPALA@example.com", "aktif": "on",
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Faskes.objects.get(subdomain="pkm-dua").pengelola, other)
        self.assertContains(self.client.get(reverse("panel:puskesmas-list")), "Puskesmas Dua")

    def test_unknown_manager_email_is_rejected(self):
        r = self.client.post(reverse("panel:puskesmas-create"), {
            "nama": "Puskesmas Dua", "subdomain": "pkm-dua", "pengelola_email": "belum@example.com", "aktif": "on",
        })
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "Belum ada pelanggan aktif", status_code=400)
        self.assertFalse(Faskes.objects.filter(subdomain="pkm-dua").exists())

    def test_faskes_cannot_be_deleted(self):
        with self.assertRaises(NoReverseMatch):
            reverse("panel:puskesmas-delete", args=[self.faskes.pk])

    def test_deleting_manager_is_blocked_with_clear_message(self):
        r = self.client.post(reverse("panel:pelanggan-delete", args=[self.pengelola.pk]), follow=True)
        self.assertContains(r, "tidak bisa dihapus")
        self.assertTrue(Member.objects.filter(pk=self.pengelola.pk).exists())
        self.assertTrue(Faskes.objects.filter(pk=self.faskes.pk).exists())

    def test_deleting_other_members_still_works(self):
        other = make_member(sub="sub-3", email="lain@example.com")
        self.client.post(reverse("panel:pelanggan-delete", args=[other.pk]))
        self.assertFalse(Member.objects.filter(pk=other.pk).exists())


# ---------------------------------------------------------------------------
# Subdomain puskesmas
# ---------------------------------------------------------------------------
class RoutingTests(FaskesCase):
    def test_anonymous_sees_only_login(self):
        c = nakes_client()
        self.assertRedirects(c.get("/"), "/masuk/", fetch_redirect_response=False)
        self.assertRedirects(c.get("/password/"), "/masuk/", fetch_redirect_response=False)
        page = c.get("/masuk/")
        self.assertContains(page, "Puskesmas Contoh")
        self.assertEqual(page["Cache-Control"], "no-store, max-age=0")
        self.assertIn("noindex", page["X-Robots-Tag"])
        self.assertIn("Disallow: /", c.get("/robots.txt").content.decode())

    def test_store_and_other_urls_do_not_exist(self):
        c = nakes_client()
        for path in ("/kasir/", "/kasir/masuk/", "/akun/", "/stempel/"):
            r = c.get(path)
            self.assertEqual(r.status_code, 404, path)
        self.assertContains(c.get("/kasir/"), "Ke halaman awal", status_code=404)

    def test_stores_still_work(self):
        store = make_store(self.pengelola, sub="warungbudi")
        make_cashier(store)
        kasir = store_client()
        self.assertEqual(kasir_login(kasir).status_code, 302)
        self.assertEqual(kasir.get("/kasir/").status_code, 200)
        self.assertEqual(kasir.get("/masuk/").status_code, 404)

    def test_tls_certificate_allowed_for_faskes(self):
        c = Client(HTTP_HOST="127.0.0.1:8432", REMOTE_ADDR="127.0.0.1")
        self.assertEqual(c.get("/_tls/izin/", {"domain": f"{SUB}.hansproject.app"}).status_code, 200)
        self.assertEqual(c.get("/_tls/izin/", {"domain": "tidak-ada.hansproject.app"}).status_code, 404)
        with override_settings(FASKES_AKTIF=False):
            self.assertEqual(c.get("/_tls/izin/", {"domain": f"{SUB}.hansproject.app"}).status_code, 404)

    @override_settings(FASKES_AKTIF=False)
    def test_module_off_hides_everything(self):
        self.assertEqual(nakes_client().get("/masuk/").status_code, 404)
        login_member(self.client, self.pengelola)
        self.assertEqual(self.client.get(f"/akun/faskes/{SUB}/").status_code, 404)
        self.assertNotContains(self.client.get(reverse("akun:layanan")), "Puskesmas Contoh")


# ---------------------------------------------------------------------------
# Login nakes
# ---------------------------------------------------------------------------
class LoginTests(FaskesCase):
    def setUp(self):
        super().setUp()
        self.nakes = make_nakes(self.faskes)

    def test_login_and_logout(self):
        c = nakes_client()
        r = nakes_login(c)
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        cookie = r.cookies[nakes_auth.COOKIE]
        self.assertEqual(cookie["domain"], "")  # hanya subdomain puskesmas ini
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertContains(c.get("/"), "Halo, Siti Contoh")
        self.assertEqual(SesiNakes.objects.count(), 1)
        self.assertRedirects(c.post("/keluar/"), "/masuk/", fetch_redirect_response=False)
        self.assertEqual(SesiNakes.objects.count(), 0)
        self.assertRedirects(c.get("/"), "/masuk/", fetch_redirect_response=False)

    def test_password_is_hashed(self):
        self.assertNotIn(PW, self.nakes.password_hash)
        self.assertFalse(Nakes.objects.filter(password_hash=PW).exists())

    def test_wrong_password_and_unknown_user_look_the_same(self):
        c = nakes_client()
        wrong = nakes_login(c, password="salah-salah-salah")
        unknown = nakes_login(c, username="tidakada")
        for r in (wrong, unknown):
            self.assertContains(r, nakes_auth.GENERIC_ERROR, status_code=400)

    def test_five_failures_lock_account(self):
        c = nakes_client()
        for _ in range(nakes_auth.MAX_FAILURES):
            nakes_login(c, password="salah-salah-salah")
        self.nakes.refresh_from_db()
        self.assertTrue(self.nakes.terkunci)
        self.assertContains(nakes_login(c), "terkunci sementara", status_code=400)

    def test_ip_rate_limit(self):
        c = nakes_client()
        for _ in range(20):
            nakes_login(c, username="tidakada")
        self.assertContains(nakes_login(c), "Terlalu banyak percobaan masuk", status_code=400)

    def test_first_login_must_change_password(self):
        nakes = make_nakes(self.faskes, username="budi", nama="Budi Contoh", must_change=True)
        c = nakes_client()
        self.assertRedirects(nakes_login(c, "budi"), "/password/", fetch_redirect_response=False)
        self.assertRedirects(c.get("/"), "/password/", fetch_redirect_response=False)
        # Password lemah, sama dengan yang lama, atau password lama salah: ditolak.
        weak = c.post("/password/", {"password_lama": PW, "password_baru": "123456789012", "password_baru2": "123456789012"})
        self.assertEqual(weak.status_code, 400)
        same = c.post("/password/", {"password_lama": PW, "password_baru": PW, "password_baru2": PW})
        self.assertContains(same, "harus berbeda", status_code=400)
        bad_old = c.post("/password/", {"password_lama": "bukan-ini-ya", "password_baru": PW_BARU, "password_baru2": PW_BARU})
        self.assertContains(bad_old, "Password sekarang salah", status_code=400)
        # Perangkat lain yang masuk dengan akun yang sama ikut keluar setelah password diganti.
        other = nakes_client()
        nakes_login(other, "budi")
        ok = c.post("/password/", {"password_lama": PW, "password_baru": PW_BARU, "password_baru2": PW_BARU})
        self.assertRedirects(ok, "/", fetch_redirect_response=False)
        nakes.refresh_from_db()
        self.assertFalse(nakes.wajib_ganti_password)
        self.assertEqual(c.get("/").status_code, 200)
        self.assertRedirects(other.get("/"), "/masuk/", fetch_redirect_response=False)
        self.assertRedirects(nakes_login(nakes_client(), "budi", PW_BARU), "/", fetch_redirect_response=False)

    def test_idle_and_absolute_timeout(self):
        c = nakes_client()
        nakes_login(c)
        SesiNakes.objects.update(terakhir_aktif=timezone.now() - nakes_auth.IDLE_MAX - timedelta(minutes=1))
        r = c.get("/")
        self.assertRedirects(r, "/masuk/", fetch_redirect_response=False)
        self.assertEqual(r.cookies[nakes_auth.COOKIE].value, "")  # cookie yang basi dihapus

        c = nakes_client()
        nakes_login(c)
        SesiNakes.objects.update(berakhir_pada=timezone.now() - timedelta(seconds=1))
        self.assertRedirects(c.get("/"), "/masuk/", fetch_redirect_response=False)

    def test_activity_keeps_session_alive(self):
        c = nakes_client()
        nakes_login(c)
        SesiNakes.objects.update(terakhir_aktif=timezone.now() - timedelta(minutes=50))
        self.assertEqual(c.get("/").status_code, 200)
        self.assertGreater(SesiNakes.objects.get().terakhir_aktif, timezone.now() - timedelta(minutes=1))

    def test_cookie_from_other_faskes_is_useless(self):
        other = make_faskes(make_member(sub="sub-lain", email="lain@example.com"), sub="pkm-lain", nama="Puskesmas Lain")
        make_nakes(other)
        c = nakes_client("pkm-lain")
        nakes_login(c)
        token = c.cookies[nakes_auth.COOKIE].value
        mine = nakes_client()
        mine.cookies[nakes_auth.COOKIE] = token
        self.assertRedirects(mine.get("/"), "/masuk/", fetch_redirect_response=False)

    def test_inactive_account_and_faskes(self):
        c = nakes_client()
        nakes_login(c)
        Nakes.objects.filter(pk=self.nakes.pk).update(aktif=False)
        self.assertRedirects(c.get("/"), "/masuk/", fetch_redirect_response=False)
        self.assertContains(nakes_login(c), nakes_auth.GENERIC_ERROR, status_code=400)

        Nakes.objects.filter(pk=self.nakes.pk).update(aktif=True)
        Faskes.objects.filter(pk=self.faskes.pk).update(aktif=False)
        self.assertContains(c.get("/masuk/"), "sedang dinonaktifkan", status_code=403)
        self.assertEqual(c.get("/").status_code, 403)


# ---------------------------------------------------------------------------
# Halaman pengelola
# ---------------------------------------------------------------------------
class PengelolaTests(FaskesCase):
    def setUp(self):
        super().setUp()
        login_member(self.client, self.pengelola)
        self.url = f"/akun/faskes/{SUB}/"

    def create(self, **overrides):
        data = {"nama": "Rina Contoh", "username": "Rina.C", "password": PW, "password2": PW}
        data.update(overrides)
        return self.client.post(self.url, data)

    def test_only_the_manager_can_open(self):
        stranger = Client(HTTP_HOST="testserver")
        login_member(stranger, make_member(sub="sub-asing", email="asing@example.com"))
        self.assertEqual(stranger.get(self.url).status_code, 404)
        anonymous = Client(HTTP_HOST="testserver")
        self.assertEqual(anonymous.get(self.url).status_code, 302)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertRedirects(self.client.get("/akun/faskes/"), self.url, fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("akun:layanan")), "Puskesmas Contoh")
        self.assertNotContains(stranger.get(reverse("akun:layanan")), "Puskesmas Contoh")

    def test_create_nakes(self):
        self.assertRedirects(self.create(), self.url + "?ok=baru", fetch_redirect_response=False)
        nakes = Nakes.objects.get(faskes=self.faskes)
        self.assertEqual((nakes.username, nakes.wajib_ganti_password, nakes.aktif), ("rina.c", True, True))
        self.assertNotIn(PW, nakes.password_hash)
        # Nama pengguna dobel, password lemah, password tidak sama: ditolak.
        self.assertContains(self.create(), "sudah dipakai", status_code=400)
        self.assertEqual(self.create(username="rina2", password="12345678", password2="12345678").status_code, 400)
        self.assertContains(self.create(username="rina3", password2=PW_BARU), "tidak sama", status_code=400)
        self.assertEqual(Nakes.objects.count(), 1)

    def test_reset_password_and_deactivate_log_out_devices(self):
        nakes = make_nakes(self.faskes)
        url = f"{self.url}nakes/{nakes.pk}/"
        c = nakes_client()
        nakes_login(c)
        r = self.client.post(url, {"nama": "Siti Contoh", "password": PW_BARU, "password2": PW_BARU, "aktif": "on"})
        self.assertRedirects(r, url + "?ok=password", fetch_redirect_response=False)
        nakes.refresh_from_db()
        self.assertTrue(nakes.wajib_ganti_password)
        self.assertRedirects(c.get("/"), "/masuk/", fetch_redirect_response=False)

        nakes_login(c, password=PW_BARU)
        self.client.post(url, {"nama": "Siti Contoh"})  # "aktif" tidak dicentang
        nakes.refresh_from_db()
        self.assertFalse(nakes.aktif)
        self.assertFalse(SesiNakes.objects.exists())
        self.assertTrue(Nakes.objects.filter(pk=nakes.pk).exists())  # akun tidak dihapus

    def test_log_out_everywhere(self):
        nakes = make_nakes(self.faskes)
        c = nakes_client()
        nakes_login(c)
        self.client.post(f"{self.url}nakes/{nakes.pk}/", {"aksi": "keluar-semua"})
        self.assertFalse(SesiNakes.objects.exists())

    def test_other_faskes_nakes_not_reachable(self):
        other = make_faskes(make_member(sub="sub-lain", email="lain@example.com"), sub="pkm-lain", nama="Puskesmas Lain")
        foreign = make_nakes(other)
        self.assertEqual(self.client.get(f"{self.url}nakes/{foreign.pk}/").status_code, 404)
        self.assertEqual(self.client.get("/akun/faskes/pkm-lain/").status_code, 404)

    def test_inactive_faskes_blocks_changes(self):
        Faskes.objects.filter(pk=self.faskes.pk).update(aktif=False)
        self.assertRedirects(self.create(), self.url + "?ok=nonaktif", fetch_redirect_response=False)
        self.assertFalse(Nakes.objects.exists())


# ---------------------------------------------------------------------------
# Data tidak boleh terhapus
# ---------------------------------------------------------------------------
class DataSafetyTests(FaskesCase):
    def test_manager_account_cannot_cascade_delete_faskes(self):
        make_nakes(self.faskes)
        with self.assertRaises(ProtectedError):
            self.pengelola.delete()
        self.assertEqual((Faskes.objects.count(), Nakes.objects.count()), (1, 1))

    def test_nightly_cleanup_keeps_faskes_and_nakes(self):
        make_nakes(self.faskes)
        call_command("bersihkan_data", stdout=io.StringIO())
        self.assertEqual((Faskes.objects.count(), Nakes.objects.count()), (1, 1))
