# Penunjuk untuk AI dan programmer

File ini hanya penunjuk. Aturan proyek ini tetap ada di `PROMPT.md`, `README.md`, dan `docs/`.

## Modul puskesmas dan robot Sehat Indonesiaku

Kalau pekerjaan Anda menyentuh salah satu hal berikut:

- `apps/faskes/`, robot `robot_sehat`, atau `requirements/robot.*`
- subdomain puskesmas, login nakes, atau data pasien
- file lama yang ikut diubah demi modul itu (misalnya `apps/pos/middleware.py`)

**baca dulu `D:\pkm-bumi\AGENTS.md` sampai selesai**, lalu dokumen yang ditunjuk di sana. Aturan, keputusan pemilik, rancangan, dan tahapan modul itu disimpan di folder tersebut, bukan di sini. Kalau aturannya berubah, ubah di sana.

Tiga hal yang paling sering terlewat:

1. Jangan mulai menulis kode modul itu sebelum pemilik menyuruh mengerjakan tahap tertentu.
2. Data pasien tidak pernah dihapus, dan tidak boleh muncul di log, tes, atau dokumen.
3. Tes tidak pernah menghubungi `kemkes.go.id`, dan tidak ada data palsu yang dikirim ke situs asli.
