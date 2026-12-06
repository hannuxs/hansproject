"""S&K + Kebijakan Privasi: akun kasir per karyawan dan fitur pengawasan kasir (6 Desember 2026).

- S&K: akun kasir tidak lagi "satu per toko"; ditambah penjelasan fitur pengawasan (persetujuan diskon/pembatalan,
  shift & hitung uang laci, hitung stok) sebagai alat bantu, bukan jaminan, dan tanda di aplikasi bukan bukti kesalahan.
- Privasi: data akun kasir (nama karyawan), alasan diskon, dan catatan pengawasan kasir; pemilik toko pengendali datanya.

Versinya dinaikkan di migrasi 0019 (belum ada pelanggan, keputusan pemilik). Teks hanya diganti bila kalimat lamanya masih ada (belum diubah di panel).
"""
from django.db import migrations

REPLACEMENTS = [
    (
        "Setiap toko punya alamat kasir (subdomain), barang, laporan, dan satu akun kasir sendiri.",
        "Setiap toko punya alamat kasir (subdomain), barang, laporan, dan akun kasir sendiri.",
    ),
    (
        "- **Akun kasir** (nama pengguna dan PIN, satu per toko) dibuat oleh pemilik toko dan boleh dipakai masuk di "
        "beberapa perangkat sekaligus. Pemilik toko bertanggung jawab atas siapa yang diberi akun kasir, perangkat yang "
        "dipakai, dan semua transaksi yang dicatat dengan akun tersebut.",
        "- **Akun kasir** (nama pengguna dan PIN) dibuat oleh pemilik toko, sebaiknya satu akun untuk setiap karyawan. "
        "Satu akun boleh dipakai masuk di beberapa perangkat sekaligus. Pemilik toko bertanggung jawab atas siapa yang "
        "diberi akun kasir, perangkat yang dipakai, dan semua transaksi yang dicatat dengan akun tersebut.\n"
        "- **Fitur pengawasan** (persetujuan diskon dan pembatalan, shift dan hitung uang laci, hitung stok, tinjauan "
        "mingguan) membantu mencatat dan menandai hal yang perlu dicek, tetapi tidak bisa memastikan tidak ada kecurangan "
        "atau kehilangan. Tanda atau selisih di aplikasi bukan bukti kesalahan seseorang. Keputusan terhadap karyawan "
        "menjadi tanggung jawab pemilik toko.",
    ),
    (
        "akun kasir (nama pengguna dan PIN yang disimpan dalam bentuk acak), dan transaksi (barang, jumlah, total, diskon, "
        "cara bayar, nama pengguna kasir, dan waktu).",
        "akun kasir (nama karyawan bila diisi, nama pengguna, dan PIN yang disimpan dalam bentuk acak), dan transaksi "
        "(barang, jumlah, total, diskon beserta alasannya, cara bayar, nama pengguna kasir, dan waktu).",
    ),
    (
        "- **Login kasir**: kode sesi, waktu terakhir aktif, dan jumlah PIN salah untuk penguncian sementara.",
        "- **Login kasir**: kode sesi, waktu terakhir aktif, dan jumlah PIN salah untuk penguncian sementara.\n"
        "- **Catatan pengawasan kasir**: shift kasir (waktu buka dan tutup, modal awal, uang laci yang dihitung kasir, "
        "selisih, catatan kasir dan pemilik), persetujuan diskon dan permintaan batal (alasan dari kasir, keputusan dan "
        "catatan pemilik), serta hitung stok (siapa yang menghitung, jumlah, dan selisihnya). Semuanya tercatat dengan "
        "nama pengguna kasir.",
    ),
    (
        "- Untuk data di dalam toko Anda (termasuk nama pengguna kasir), pemilik toko adalah pengendali data.",
        "- Untuk data di dalam toko Anda (termasuk nama karyawan, nama pengguna kasir, dan catatan pengawasan kasir), "
        "pemilik toko adalah pengendali data.",
    ),
]


def forwards(apps, schema_editor):
    LegalPage = apps.get_model("content", "LegalPage")
    for old, new in REPLACEMENTS:
        for page in LegalPage.objects.filter(body__contains=old):
            page.body = page.body.replace(old, new)
            page.save(update_fields=["body", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("content", "0017_mode_maintenance")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
