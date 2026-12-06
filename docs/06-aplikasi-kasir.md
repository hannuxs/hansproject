# 06 — Aplikasi Kasir (POS) — Fase 1

Rancangan dan keputusan pemilik untuk aplikasi kasir Paket Tunas & Tumbuh.
Petunjuk pemakaian sehari-hari ada di `README.md` bagian 4 (“Aplikasi kasir”).

---

## Keputusan pemilik (17–18 November 2026)

| Topik | Keputusan |
|---|---|
| Domain & HTTPS | DNS di **Hostinger**, server memakai **Caddy** (seperti proyek SIGAP). Record `A *` → IP server. Sertifikat per toko lewat *On-Demand TLS* (tanpa plugin) |
| Port | **Satu aplikasi, satu port (8432)** untuk semua toko. Toko dikenali dari alamat (`<nama>.hansproject.app`), bukan dari port |
| Pengelolaan toko | **Semua di `hansproject.app`** (dashboard pemilik, login Google): toko, barang, akun kasir, transaksi, laporan, pengaturan, perpanjang |
| Subdomain toko | **Halaman toko** di `/` + **login kasir** di `/kasir/` |
| Toko & akun kasir | **1 toko = 1 subdomain = 1 akun kasir**, dengan barang, transaksi, dan laporan sendiri. Akun kasir (nama pengguna + PIN 6 angka) **dibuat oleh pemilik toko** dan boleh masuk di banyak perangkat sekaligus |
| Aktivasi | Pelanggan memilih alamat toko saat memesan; toko dibuat otomatis saat admin mengubah pesanan menjadi **Aktif** |
| Internet | Fase awal **online saja** (tanpa mode offline) |
| Cetak struk | Fitur cetak bawaan browser, HP maupun PC |
| Penyimpanan Tunas | **1 GB** (sebelumnya 1,5 GB) |
| Masa aktif habis | 7 hari tenggang (kasir jalan + peringatan) → terkunci → **data dihapus permanen 30 hari setelah masa aktif habis**. Bayar sebelum itu = data kembali |
| Stok barang | Fase 2 |
| Halaman depan toko | Diatur pemilik (menu **Halaman toko**): 4 template, **1 warna** → palet otomatis (`apps/pos/palette.py`, CSS `/_tema/v1/<hex>.css`), isi, logo/sampul, barang unggulan (maks. 6), draf → pratinjau → terbitkan (`StorePage.live`). Belum terbit: “segera hadir”, tidak diindeks |
| Panduan pemilik | “Langkah memulai toko” (barang → akun kasir → buka kasir → terbitkan halaman) tampil di atas tab di semua menu toko sampai selesai |
| Perpanjangan | Alur sama dengan pesanan, plus: **bisa pindah paket** dan **minta ganti alamat** (perlu persetujuan admin) |

---

## Alamat & alur permintaan

```
hansproject.app/...            → URL utama (config/urls.py): situs, /akun/, /akun/toko/<nama>/, panel
<nama>.hansproject.app/...     → URL toko (apps/pos/urls_store.py): /, /kasir/..., robots.txt
```

- `StoreHostMiddleware` memilih URL toko bila Host = `<nama>.STORE_BASE_DOMAIN`. Panel dan `/akun/` **tidak ada** di subdomain.
- `ALLOWED_HOSTS` otomatis ditambah `.STORE_BASE_DOMAIN`.
- Caddy: `on_demand_tls { ask http://127.0.0.1:8432/_tls/izin/ }`. `TlsAskMiddleware` (paling atas) menjawab 200 hanya untuk toko yang ada & belum dihapus, dan hanya untuk permintaan langsung dari 127.0.0.1 tanpa `X-Forwarded-For`. Caddy juga memblokir `/_tls/*` dari luar.
- Pengembangan: `STORE_BASE_DOMAIN=localhost` → `http://<nama>.localhost:8432`.

## Data (tabel `hp_pos_*`)

| Model | Isi |
|---|---|
| `Subscription` | langganan = satu pesanan paket: pemilik, paket, toko dari paket + tambahan, status (normal/ditangguhkan), **aktif sampai**, catatan admin. Berlaku untuk semua tokonya |
| `Store` | langganan, pemilik, alamat (subdomain, unik), nama, alamat & telepon struk, tulisan bawah struk, lebar kertas, aktif/nonaktif (nonaktif tidak memakai kuota), penghitung nomor struk |
| `Cashier` | **1 per toko** (OneToOne), nama pengguna, hash PIN, aktif, hitungan salah PIN, kunci sementara. Boleh punya banyak sesi (perangkat) |
| `CashierSession` | sesi kasir (hash token), 7 hari diperpanjang otomatis |
| `Category`, `Product` | kategori; barang (nama, barcode/kode opsional unik per toko, harga rupiah bulat, dijual/tidak, **hitung stok** ya/tidak, stok, batas stok menipis) |
| `StockMove` | riwayat stok per barang, **tidak pernah diubah/dihapus**: jenis (terjual, transaksi batal, stok masuk, retur ke pemasok, rusak, kedaluwarsa, hilang, ambil pribadi, koreksi, hitung stok), perubahan, stok sesudahnya, harga jual saat itu, struk / hitung stok terkait, catatan, oleh siapa |
| `StockCount` | satu kali hitung stok buta: cara memilih barang (acak/dipilih), jumlah barang, barang selisih, kurang & lebih (jumlah dan Rp harga jual) |
| `Sale`, `SaleItem` | transaksi (nomor urut per toko `00001`, kode unik dari layar kasir, subtotal, diskon Rp/%, total, dibayar, kembalian, cara bayar, status selesai/batal + alasan); salinan nama & harga barang |
| `StampProgram`, `StampCard`, `StampEvent` | kartu stempel: pengaturan per toko (aktif, jumlah stempel untuk 1 hadiah 2–30, hadiah, ketentuan, batas per nomor per hari); kartu per nomor HP (stempel sekarang, total, hadiah ditukar); riwayat (stempel / tukar hadiah / koreksi, tertaut ke struk) |

`members.Order` ditambah: `order_type` (baru/perpanjang/tambahan), `subdomain`, `store` (perpanjangan & tambahan berlaku untuk langganan toko itu), `activated_at`.

Migrasi `pos 0002–0004` memindahkan data lama: setiap toko lama mendapat langganan; outlet pertama menyatu dengan tokonya; outlet ke-2 dst. menjadi **toko baru** dengan subdomain `<alamat-lama>-<nomor>`, salinan kategori & barang, serta akun kasir dan transaksi outlet itu.

## Aturan penting

- **Isolasi toko**: dashboard mengambil toko lewat `Store.objects.owned_by(member)`, lalu semua data lewat relasi (`store.products`, `store.sales`, …). Kasir: sesi hanya berlaku bila `cashier.store` = toko dari alamat yang dibuka. Diuji di `tests/test_pos.py`.
- **Transaksi**: harga & total dihitung ulang di server dari database. Kode unik per transaksi (`client_key`) mencegah transaksi ganda saat internet putus. Nomor struk dibuat dengan kunci baris toko (`select_for_update`).
- **Batal transaksi**: hanya pemilik, wajib alasan, data tidak dihapus, tidak dihitung di laporan.
- **Laporan**: dihitung per hari di Python (tidak bergantung tabel zona waktu MariaDB). Unduh CSV (`;`, UTF-8 BOM, aman dari *CSV injection*).
- **PIN**: 6 angka, tolak yang mudah ditebak (111111, 123456, …), hash Argon2, 5 kali salah → terkunci 15 menit, plus batas percobaan per IP. Ganti PIN / nonaktifkan = semua perangkat kasir keluar.
- **Cookie kasir** `hp_kasir`: HttpOnly, SameSite=Strict, Secure di produksi, **tanpa atribut Domain** (hanya untuk subdomain itu).
- **Masa aktif**: `Subscription.state()` → aktif / tenggang / terkunci / ditangguhkan / dihapus; `Store.state()` mengikuti langganannya, plus *nonaktif* bila toko dinonaktifkan. Toko lewat batas hapus langsung dianggap tidak ada (404) walau penghapusan fisik belum berjalan.
- **Penghapusan**: `manage.py pos_bersihkan` (otomatis setelah backup malam). Penghapusan per langganan (semua tokonya). Langganan yang perpanjangannya sedang dicek admin tidak dihapus.
- **Turun paket**: toko terbaru di atas batas dinonaktifkan (kasirnya langsung keluar), data tetap.

## Kartu stempel (3 Desember 2026)

- **Pemilik** (tab *Kartu stempel*): aktifkan, atur jumlah stempel untuk 1 hadiah, hadiahnya (diskon, barang gratis, dll.),
  ketentuan, dan batas stempel per nomor per hari. Dapat QR + **poster A5** siap cetak, daftar kartu (cari nomor),
  koreksi jumlah stempel (tercatat), hapus kartu (bila pelanggan minta nomornya dihapus).
- **Pembeli**: pindai QR → `<toko>.hansproject.app/stempel/` → isi **nomor HP** saja → lihat kartu (nomor tampil tersamar
  `0812-••••-7890`). Nomor diingat di cookie bertanda tangan (`hp_stempel`, 1 tahun, HttpOnly) dan bisa diganti.
  Batas 20 percobaan / 10 menit per IP per toko; halaman `no-store`.
- **Kasir**: setelah transaksi berhasil, ketik nomor HP pembeli di dialog → **+1 stempel** untuk struk itu (satu struk
  hanya sekali). Menu *Stempel* di layar kasir untuk cek kartu, memberi 1–5 stempel, dan **tukar hadiah** (stempel
  dikurangi sejumlah yang dibutuhkan; kelebihan stempel tetap tersimpan). Kasir hanya melihat nomor tersamar.
- **Batal transaksi** oleh pemilik → stempel dari struk itu ikut ditarik otomatis.
- Stempel tidak hangus. Mematikan program tidak menghapus stempel. Logika di `apps/pos/stamps.py`, tes di
  `tests/test_pos_stempel.py`.

## Toko barang: barcode, scan kamera, stok (6 Desember 2026)

- **Barcode barang**: kolom *Barcode / kode barang* menerima EAN-13, EAN-8, UPC-A (angka cek diperiksa; salah ketik ditolak)
  atau kode bebas (mis. `KS01`). Unik per toko, tanpa beda huruf besar/kecil. UPC-A 12 angka dianggap sama dengan EAN-13
  berawalan 0. Barang tanpa barcode bisa diberi **barcode toko otomatis** `200` + nomor barang + angka cek
  (awalan 200–299 = kode internal toko menurut GS1, tidak bentrok dengan barcode pabrik). Logika di `apps/pos/barcodes.py`.
- **Scan kamera** (`static/js/scanner.js`): `BarcodeDetector` bila ada (Chrome Android), selain itu pembaca EAN/UPC
  buatan sendiri (`static/js/ean-decoder.js`, tanpa pustaka pihak ketiga) untuk iPhone & Chrome laptop. Kamera hanya
  diizinkan di halaman yang memakainya: `allow_camera()` mengubah `Permissions-Policy` menjadi `camera=(self)`, halaman
  lain tetap `camera=()`. Butuh HTTPS (atau `localhost`).
- **Layar kasir**: tombol *Scan* membuka kamera terus-menerus (setiap barcode = +1, barcode yang masih di depan kamera
  tidak dihitung dua kali). Pemindai USB/Bluetooth (mengetik + Enter) bekerja di kotak cari maupun tanpa fokus.
  Barcode belum terdaftar → pemberitahuan. Barang yang dihitung stoknya menampilkan sisa stok.
- **Pemilik, menu Barang**: *Scan barcode* → barang terdaftar langsung terbuka, barcode baru langsung jadi formulir barang
  baru berisi barcode itu (*Simpan & scan lagi* untuk mendaftarkan banyak barang berturut-turut). Filter *stok menipis* /
  *belum ada barcode*. Centang barang → **cetak label** (nama, harga, barcode; A4, 3 kolom, 1–50 lembar per barang).
- **Stok** (opsional per barang): berkurang saat transaksi (dalam transaksi database yang sama, `F()`), kembali saat
  transaksi dibatalkan, tidak berkurang dua kali bila transaksi terkirim ulang. Penjualan **tidak pernah ditolak** karena
  stok; stok boleh minus. Pemilik mencatat *stok masuk*, *keluar/rusak*, atau *hitung ulang*; semua tercatat di `StockMove`.
- **Impor/ekspor CSV** (`apps/pos/importer.py`): kolom nama, harga (wajib), barcode, kategori, stok, dijual. Pemisah `,`/`;`
  dikenali otomatis, maks. 2 MB / 5.000 baris. Semua baris diperiksa dulu; satu baris salah = tidak ada yang disimpan.
  Barcode yang sudah dirusak Excel (`8,99E+12`) ditolak dengan pesan jelas. Ekspor menulis barcode angka sebagai
  `="…"` agar angka 0 di depan tidak hilang di Excel, dan bisa langsung diimpor ulang.
- Belum: barang timbangan (jumlah desimal), barcode berharga/berat (awalan 02/2x dengan harga), Code 128 di pembaca
  cadangan (hanya EAN/UPC; `BarcodeDetector` membaca lebih banyak jenis). Tes di `tests/test_pos_barcode.py`.

## Kontrol stok anti-curang, tahap 1 (6 Desember 2026)

Dari riset *Sistem Stok & Anti-Curang untuk UMKM* (prinsip: catatan tidak pernah dihapus, yang menghitung tidak
melihat jawabannya, acak & mendadak, aturan berlaku juga untuk pemilik):

- **Arsip, bukan hapus**: barang yang sudah pernah terjual atau punya riwayat stok tidak bisa dihapus; tombolnya menjadi
  *Arsipkan* (`Product.archived_at`, selalu `is_active=False`). Barang arsip hilang dari kasir & daftar barang
  (lihat di *Tampilkan → Diarsipkan*), riwayatnya utuh, barcodenya tetap terpakai, dan bisa **dipulihkan**.
  Impor CSV menolak barcode milik barang arsip; ekspor melewatinya. Barang tanpa riwayat tetap dihapus biasa.
- **Alasan stok keluar baku**: rusak, kedaluwarsa, hilang, **ambil pribadi** (pemilik, keluarga, karyawan), retur ke
  pemasok. *Koreksi ke angka tertentu* wajib alasan. Setiap baris menyimpan harga jual saat itu, jadi nilainya bisa direkap.
- **Hitung stok buta** (`/barang/hitung/`): daftar barang **tanpa angka sistem**; isi jumlah fisik (atau scan setiap
  barang = +1, kamera/pemindai USB). Barang dipilih **acak oleh aplikasi** (5/10/20; acak berbobot: barang mahal dan
  yang lama tidak dihitung lebih sering muncul), per kategori, atau dicentang di daftar barang. Hasil: tercatat vs
  dihitung, selisih jumlah & Rp, catatan bahwa selisih belum tentu pencurian. Stok disamakan dengan hasil hitung
  (tercatat sebagai jenis *Hitung stok*, termasuk yang cocok sebagai bukti pernah dihitung). Barang yang belum
  dihitung stoknya mulai dihitung dari angka ini. Form stok di halaman barang tidak lagi punya "hitung ulang".
- **Laporan**: bagian *Barang keluar selain penjualan* per alasan (jumlah & nilai) + ringkasan hitung stok pada periode
  itu; **Unduh riwayat stok** (CSV). Halaman Barang mengingatkan kapan terakhir hitung stok + tautan *Hitung 10 barang acak*.
- Tes: `tests/test_pos_stok.py`. Tahap berikutnya (butuh keputusan): akun per karyawan, persetujuan diskon, tutup
  shift dengan setoran buta, hitung stok oleh kasir, laporan pengecualian mingguan.

## Fase berikutnya (belum dikerjakan)

- **Fase 2**: promo otomatis, halaman promosi toko + editor terbatas + tombol tampilkan daftar harga, PWA (Tumbuh).
- **Fase 3**: pengukuran tempat simpan (1 GB / 5 GB) dan pembelian tambahan dari aplikasi.
- Kemungkinan: mode offline, foto barang, barang timbangan.
