"""Kebijakan Privasi: kartu stempel toko (nomor HP pembeli + cookie hp_stempel).

Kalimat lama "Aplikasi kasir tidak meminta data pribadi pembeli di toko." tidak lagi tepat bila pemilik toko
mengaktifkan kartu stempel. Versi legal tidak diubah (data pembeli diproses atas nama pemilik toko, seperti data
toko lainnya); pemilik situs bisa menaikkan versi dari panel bila ingin meminta persetujuan ulang.
Teks hanya diganti bila kalimat lamanya masih ada (belum diubah pemilik di panel).
"""
from django.db import migrations

REPLACEMENTS = [
    (
        "- Aplikasi kasir tidak meminta data pribadi pembeli di toko.",
        "- **Kartu stempel** (bila diaktifkan pemilik toko): nomor HP pembeli yang ikut kartu stempel, jumlah stempel, "
        "hadiah yang sudah ditukar, dan riwayatnya (waktu, struk terkait, nama pengguna kasir). Di layar kasir dan "
        "halaman pembeli, nomor HP tampil tersamar. Selain itu, aplikasi kasir tidak meminta data pribadi pembeli di toko.",
    ),
    (
        "- **hp_kasir**: menjaga kasir tetap masuk di alamat toko. Berlaku 7 hari sejak terakhir aktif dan hanya "
        "terkirim ke alamat toko itu.",
        "- **hp_kasir**: menjaga kasir tetap masuk di alamat toko. Berlaku 7 hari sejak terakhir aktif dan hanya "
        "terkirim ke alamat toko itu.\n"
        "- **hp_stempel**: mengingat nomor HP pembeli di halaman kartu stempel toko supaya tidak perlu diketik ulang. "
        "Berlaku 1 tahun, hanya terkirim ke alamat toko itu, dan terhapus saat menekan \"Ganti nomor\".",
    ),
]


def forwards(apps, schema_editor):
    LegalPage = apps.get_model("content", "LegalPage")
    for old, new in REPLACEMENTS:
        for page in LegalPage.objects.filter(body__contains=old):
            page.body = page.body.replace(old, new)
            page.save(update_fields=["body", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("content", "0015_privasi_kolom_kk")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
