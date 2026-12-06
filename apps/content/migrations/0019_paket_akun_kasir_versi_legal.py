"""Akun kasir per karyawan: teks fitur paket kasir + versi legal baru 6 Desember 2026.

Belum ada pelanggan (keputusan pemilik 6 Desember 2026), jadi versi S&K/Privasi langsung dinaikkan:
setiap akun diminta menyetujui ulang saat masuk berikutnya. Teks fitur paket hanya diganti bila masih sama
dengan bawaan lama (belum diubah pemilik di panel).
"""
import datetime

from django.db import migrations, models

NEW_VERSION = datetime.date(2026, 12, 6)
FEATURES = {
    "2 toko, 1 subdomain & 1 akun kasir per toko": "2 toko, 1 subdomain per toko, akun kasir per karyawan",
    "10 toko, 1 subdomain & 1 akun kasir per toko": "10 toko, 1 subdomain per toko, akun kasir per karyawan",
}


def forwards(apps, schema_editor):
    PackageFeature = apps.get_model("content", "PackageFeature")
    SiteSettings = apps.get_model("content", "SiteSettings")
    for old, new in FEATURES.items():
        PackageFeature.objects.filter(technical=old).update(technical=new)
    SiteSettings.objects.filter(legal_version__lt=NEW_VERSION).update(legal_version=NEW_VERSION)


class Migration(migrations.Migration):
    dependencies = [("content", "0018_legal_akun_kasir_per_karyawan")]

    operations = [
        migrations.AlterField(
            model_name="sitesettings",
            name="legal_version",
            field=models.DateField(
                default=NEW_VERSION, verbose_name="versi Syarat & Ketentuan dan Kebijakan Privasi",
                help_text=(
                    "Tanggal versi yang berlaku. Ubah tanggal ini HANYA bila isi Syarat & Ketentuan atau Kebijakan Privasi "
                    "berubah penting: setiap pelanggan akan diminta menyetujui ulang saat masuk berikutnya."
                ),
            ),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
