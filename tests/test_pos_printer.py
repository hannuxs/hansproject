"""Cetak struk langsung ke printer thermal (ESC/POS) dari layar kasir: struk dari server, halaman
"Hubungkan printer", dan izin Bluetooth/serial/USB yang hanya dibuka di halaman kasir."""
from __future__ import annotations

from django.test import SimpleTestCase

from apps.pos import escpos
from apps.pos.models import Sale

from .test_members import make_member
from .test_pos import kasir_login, make_cashier, make_store, pay, store_client
from .test_pos_kasir_kontrol import KasirCase

CUT = escpos.FEED_CUT


def text_lines(data: bytes) -> list[str]:
    """Baris teks yang tercetak (perintah ESC/GS dibuang)."""
    import re
    cleaned = re.sub(rb"\x1b[@]|\x1b[aEd].|\x1d[!].|\x1dV.", b"", data)
    return cleaned.decode("ascii").split("\n")


class EscposTextTests(SimpleTestCase):
    def test_ascii_only_and_no_control_characters(self):
        self.assertEqual(escpos.ascii_text("Kopi Susu Café – 50%"), "Kopi Susu Cafe - 50%")
        self.assertEqual(escpos.ascii_text("Mie\x1b@\nGoreng"), "Mie @ Goreng")  # tidak bisa menyisipkan perintah
        self.assertEqual(escpos.ascii_text("Teh 🍵"), "Teh ?")

    def test_wrap_respects_width(self):
        rows = escpos.wrap("Indomie Goreng Rendang Spesial Jumbo Pedas Level Sepuluh", 16)
        self.assertTrue(all(len(r) <= 16 for r in rows))
        self.assertEqual(" ".join(rows), "Indomie Goreng Rendang Spesial Jumbo Pedas Level Sepuluh")
        self.assertEqual(escpos.wrap("A" * 40, 16), ["A" * 16, "A" * 16, "A" * 8])

    def test_pair_moves_right_side_when_too_long(self):
        r = escpos.Receipt(32).pair("No.", "00012")
        self.assertIn(b"No." + b" " * 24 + b"00012\n", bytes(r.out))
        r = escpos.Receipt(32).pair("Nama barang yang panjang sekali", "1.250.000")
        self.assertTrue(bytes(r.out).endswith(b"1.250.000".rjust(32) + b"\n"))

    def test_ruler_is_exact_width(self):
        for _, cols, paper in escpos.RULERS:
            line = escpos.ruler(f"A {paper}", cols)
            self.assertEqual(len(line), cols)
            self.assertTrue(line.endswith("|"))


class EscposReceiptTests(KasirCase):
    def setUp(self):
        super().setUp()
        self.store.address = "Jl. Ahmad Yani No. 5, Banjarmasin"
        self.store.phone = "0511 123456"
        self.store.receipt_footer = "Terima kasih, sampai jumpa lagi!"
        self.store.save()
        self.product("Indomie Goreng Rendang Spesial Jumbo", 3500)
        r = pay(self.kasir, [{"id": self.kopi.pk, "qty": 2}], paid=50000, discount_type="persen", discount_value=10,
                discount_reason="Pelanggan tetap")
        self.sale = Sale.objects.get(pk=r.json()["sale"]["id"])
        self.assertEqual(r.json()["sale"]["escpos_url"], f"/kasir/struk/{self.sale.pk}/escpos/")

    def test_receipt_content_and_width(self):
        for cols in escpos.COLUMNS:
            data = escpos.sale_receipt(self.store, self.sale, cols)
            self.assertTrue(data.startswith(escpos.INIT))
            self.assertTrue(data.endswith(CUT))
            lines = text_lines(data)
            self.assertTrue(all(len(line) <= cols for line in lines), [x for x in lines if len(x) > cols])
            body = "\n".join(lines)
            for part in ("Warung Budi", self.sale.number, "Kopi", "2 x 10.000", "20.000", "Diskon 10%", "-2.000",
                         "Rp18.000", "Tunai", "50.000", "Kembalian", "32.000", "Terima kasih", "kasir1"):
                self.assertIn(part, body)
            self.assertNotIn("DIBATALKAN", body)

    def test_void_receipt_is_marked(self):
        from apps.pos import services
        services.void_sale(self.sale, "salah input")
        body = "\n".join(text_lines(escpos.sale_receipt(self.store, self.sale, 32)))
        self.assertIn("*** DIBATALKAN ***", body)
        self.assertIn("Dibatalkan: salah input", body)

    def test_endpoint(self):
        url = f"/kasir/struk/{self.sale.pk}/escpos/"
        r = self.kasir.get(url + "?kolom=48")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/octet-stream")
        self.assertIn("no-store", r["Cache-Control"])
        self.assertEqual(r.content, escpos.sale_receipt(self.store, self.sale, 48))
        # Lebar tidak dikenal -> mengikuti ukuran kertas toko (58 mm = 32 huruf).
        self.assertEqual(self.kasir.get(url + "?kolom=999").content, escpos.sale_receipt(self.store, self.sale, 32))
        self.store.receipt_width = 80
        self.store.save()
        self.assertEqual(self.kasir.get(url).content, escpos.sale_receipt(self.store, self.sale, 48))

    def test_endpoint_requires_cashier_of_same_store(self):
        url = f"/kasir/struk/{self.sale.pk}/escpos/"
        # Belum masuk: aplikasi menerima 401 (JSON), bukan halaman login.
        r = store_client().get(url, HTTP_ACCEPT="application/json, application/octet-stream")
        self.assertEqual(r.status_code, 401)
        self.assertTrue(r.json()["login"])
        # Kasir toko lain tidak bisa mengambil struk toko ini.
        make_store(make_member(sub="s2", email="b@gmail.com"), "tokolain")
        from apps.pos.models import Store
        make_cashier(Store.objects.get(subdomain="tokolain"), "kasir9")
        other = store_client("tokolain")
        kasir_login(other, "kasir9")
        self.assertEqual(other.get(url).status_code, 404)


class PrinterPageTests(KasirCase):
    def test_page_and_device_permissions(self):
        r = self.kasir.get("/kasir/printer/")
        self.assertContains(r, "Hubungkan printer")
        self.assertContains(r, "js/printer.js")
        self.assertContains(r, 'data-default-cols="32"')
        policy = r["Permissions-Policy"]
        for feature in ("bluetooth=(self)", "serial=(self)", "usb=(self)", "camera=()"):
            self.assertIn(feature, policy)
        # Layar kasir: kamera (scan) + printer. Struk di kasir: printer.
        pos = self.kasir.get("/kasir/")
        for feature in ("camera=(self)", "bluetooth=(self)", "serial=(self)", "usb=(self)"):
            self.assertIn(feature, pos["Permissions-Policy"])
        self.assertContains(pos, "/kasir/printer/")
        self.assertEqual(pos.context["pos_data"]["printer_url"], "/kasir/printer/")
        # Halaman lain tetap tertutup.
        for path in ("/kasir/riwayat/", "/kasir/shift/"):
            policy = self.kasir.get(path)["Permissions-Policy"]
            for feature in ("bluetooth=()", "serial=()", "usb=()"):
                self.assertIn(feature, policy)
        self.assertIn("usb=()", self.client.get("/")["Permissions-Policy"])

    def test_test_receipt(self):
        r = self.kasir.get("/kasir/printer/?tes=1&cara=Bluetooth%20biasa\x1b")
        self.assertEqual(r["Content-Type"], "application/octet-stream")
        body = "\n".join(text_lines(r.content))
        self.assertIn("TES PRINTER", body)
        self.assertIn("Warung Budi", body)
        self.assertIn("Bluetooth biasa", body)
        self.assertNotIn("\x1b", body)
        for _, cols, paper in escpos.RULERS:
            self.assertIn(escpos.ruler(f"{_} {paper}", cols), body)

    def test_page_requires_login(self):
        r = store_client().get("/kasir/printer/")
        self.assertRedirects(r, "/kasir/masuk/", fetch_redirect_response=False)

    def test_receipt_page_offers_direct_print(self):
        sale_id = pay(self.kasir, [{"id": self.kopi.pk, "qty": 1}], paid=10000).json()["sale"]["id"]
        r = self.kasir.get(f"/kasir/struk/{sale_id}/")
        self.assertContains(r, f'data-escpos="/kasir/struk/{sale_id}/escpos/"')
        self.assertContains(r, "js/printer.js")
        self.assertIn("bluetooth=(self)", r["Permissions-Policy"])
        # Struk di dashboard pemilik: hanya dialog cetak browser.
        owner = self.client.get(self.url("transaksi-struk", sale_id))
        self.assertEqual(owner.status_code, 200)
        self.assertNotContains(owner, "data-escpos")
        self.assertNotContains(owner, "js/printer.js")
