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
| Toko & akun kasir | **1 toko = 1 subdomain**, dengan barang, transaksi, dan laporan sendiri. Akun kasir (nama pengguna + PIN 6 angka) **dibuat oleh pemilik toko**, **satu akun per karyawan** (maks. 20 per toko; sejak 6 Desember 2026, sebelumnya 1 akun per toko) dan boleh masuk di beberapa perangkat |
| Aktivasi | Pelanggan memilih alamat toko saat memesan; toko dibuat otomatis saat admin mengubah pesanan menjadi **Aktif** |
| Internet | Fase awal **online saja** (tanpa mode offline) |
| Cetak struk | **Langsung ke printer thermal** (Bluetooth biasa, BLE, kabel USB/OTG, atau aplikasi RawBT) dengan perintah ESC/POS, bisa otomatis setelah bayar; atau dialog cetak browser (PC dengan driver, iPhone/AirPrint). Diatur per perangkat di `/kasir/printer/` |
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
| `Cashier` | **per karyawan** (maks. 20 per toko, nama pengguna unik per toko): nama karyawan, nama pengguna, hash PIN, aktif, hitungan salah PIN, kunci sementara. Boleh punya banyak sesi (perangkat) |
| `CashierSession` | sesi kasir (hash token), 7 hari diperpanjang otomatis |
| `Category`, `Product` | kategori; barang (nama, barcode/kode opsional unik per toko, harga rupiah bulat, dijual/tidak, **hitung stok** ya/tidak, stok, batas stok menipis) |
| `StockMove` | riwayat stok per barang, **tidak pernah diubah/dihapus**: jenis (terjual, transaksi batal, stok masuk, retur ke pemasok, rusak, kedaluwarsa, hilang, ambil pribadi, koreksi, hitung stok), perubahan, stok sesudahnya, harga jual saat itu, struk / hitung stok terkait, catatan, oleh siapa |
| `StockCount` | satu kali hitung stok buta: cara memilih barang (harian/acak/dipilih), daftar harian terkait, jumlah barang, barang selisih, kurang & lebih (jumlah dan Rp harga jual) |
| `CountPlan` | daftar hitung stok harian per toko per tanggal (barang acak, dikunci seharian) |
| `WeeklyReview` | tanda pemilik sudah meninjau satu minggu (Senin–Minggu): jumlah hal yang dicek saat itu, catatan tindak lanjut |
| `Shift` | shift kasir: kasir, dibuka (oleh kasir/otomatis), modal awal, ditutup (oleh kasir/pemilik), **uang dihitung kasir (buta)**, uang seharusnya, selisih, transaksi & penjualan tunai/nontunai saat ditutup, catatan kasir, diperiksa pemilik + catatannya |
| `Approval` | persetujuan pemilik **sesudah kejadian**: struk, jenis (diskon di atas batas / permintaan batal dari kasir), status (menunggu/setuju/tolak), alasan kasir, nilai, diajukan oleh, diputuskan kapan/oleh, catatan pemilik. Satu per struk per jenis |
| `Sale`, `SaleItem` | transaksi (nomor urut per toko `00001`, kode unik dari layar kasir, kasir, **shift**, subtotal, diskon Rp/%, total, dibayar, kembalian, cara bayar, status selesai/batal + alasan); salinan nama & harga barang |
| `StampProgram`, `StampCard`, `StampEvent` | kartu stempel: pengaturan per toko (aktif, jumlah stempel untuk 1 hadiah 2–30, hadiah, ketentuan, batas per nomor per hari); kartu per nomor HP (stempel sekarang, total, hadiah ditukar); riwayat (stempel / tukar hadiah / koreksi, tertaut ke struk) |

`Store` ditambah `daily_count_size` (0/5/10/20 barang per hari, bawaan 10), `review_discount_pct` (diskon yang perlu persetujuan sesudahnya & alarm, bawaan 20%), `require_shift` (wajib buka shift, bawaan mati), `shift_tolerance` (selisih kas wajar, bawaan Rp5.000), `cashier_count` (kasir ikut hitung stok harian, bawaan nyala).

`members.Order` ditambah: `order_type` (baru/perpanjang/tambahan), `subdomain`, `store` (perpanjangan & tambahan berlaku untuk langganan toko itu), `activated_at`.

Migrasi `pos 0002–0004` memindahkan data lama: setiap toko lama mendapat langganan; outlet pertama menyatu dengan tokonya; outlet ke-2 dst. menjadi **toko baru** dengan subdomain `<alamat-lama>-<nomor>`, salinan kategori & barang, serta akun kasir dan transaksi outlet itu.

## Aturan penting

- **Isolasi toko**: dashboard mengambil toko lewat `Store.objects.owned_by(member)`, lalu semua data lewat relasi (`store.products`, `store.sales`, …). Kasir: sesi hanya berlaku bila `cashier.store` = toko dari alamat yang dibuka. Diuji di `tests/test_pos.py`.
- **Transaksi**: harga & total dihitung ulang di server dari database. Kode unik per transaksi (`client_key`) mencegah transaksi ganda saat internet putus. Nomor struk dibuat dengan kunci baris toko (`select_for_update`).
- **Batal transaksi**: hanya pemilik yang membatalkan (langsung, atau dengan menyetujui permintaan batal dari kasir), wajib alasan, data tidak dihapus, tidak dihitung di laporan.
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
- Tes: `tests/test_pos_stok.py`.

## Kontrol stok anti-curang, tahap 2: ritual pemilik (6 Desember 2026)

- **Hitung stok harian**: setiap hari aplikasi memilih N barang acak (bawaan 10) saat daftar pertama kali dibuka,
  lalu **menguncinya seharian** (`CountPlan`): tidak bisa diacak ulang sampai barang "bermasalah" tidak terpilih,
  dan setelah dikerjakan tidak bisa diulang hari itu. Diatur/dimatikan di Tinjauan mingguan. Hitung *acak tambahan*,
  per kategori, dan pilihan sendiri tetap ada.
- **Tinjauan mingguan** (`/laporan/tinjauan/`, logika di `apps/pos/review.py`): 7 alarm per minggu Senin–Minggu:
  transaksi dibatalkan; diskon ≥ batas (bawaan 20%); barang keluar selain penjualan & koreksi; selisih hitung stok
  (ditandai **kurang berulang** bila barang yang sama kurang ≥ 2 kali dalam 8 minggu); stok minus sekarang; stempel
  tanpa struk (nomor tersamar); hari hitung harian yang terlewat. Setiap butir menautkan ke struk/barang/kartu.
  Pemilik menandai minggu yang sudah lewat **"sudah ditinjau"** + catatan tindak lanjut (riwayatnya tersimpan);
  minggu berjalan belum bisa ditandai. Teks halaman menegaskan alarm bukan tuduhan.
- **Pengingat**: Ringkasan toko punya kartu *Tugas pemilik* (hitung hari ini, tinjauan minggu lalu). Dashboard akun
  menampilkan "Tinjauan mingguan belum dibuka" hanya bila minggu lalu ada transaksi dan belum ditinjau.
- Tes: `tests/test_pos_tinjauan.py`.

## Kontrol kasir anti-curang, tahap 3 (6 Desember 2026)

Keputusan pemilik: **apa pun yang perlu persetujuan pemilik tidak boleh memperlambat antrian pembayaran**. Jadi
persetujuan selalu *sesudah kejadian*: transaksi langsung sah, pemilik memutuskan belakangan, dan semuanya tercatat
atas nama kasir.

- **Akun per karyawan** (menu **Kasir**): daftar akun, tambah akun (nama karyawan, nama pengguna, PIN), halaman per
  akun (ubah/ganti PIN/nonaktifkan, perangkat yang masuk + keluarkan, angka 7 hari terakhir, shift terakhir). Akun yang
  sudah punya riwayat tidak bisa dihapus, hanya dinonaktifkan. Maks. 20 akun per toko.
- **Diskon di atas batas** (`review_discount_pct`, bawaan 20%): di keranjang muncul pilihan alasan (Pelanggan tetap,
  Barang cacat/hampir kedaluwarsa, Promo toko, Beli banyak, Disuruh pemilik, Lainnya + teks). Tombol bayar hanya meminta
  alasan dipilih (satu ketukan), lalu transaksi **langsung tersimpan** dan `Approval` *menunggu* dibuat. Klien lama tanpa
  alasan tetap tersimpan dengan alasan "(alasan tidak diisi)". Dialog sukses memberi tahu kasir bahwa diskon akan diperiksa.
- **Permintaan batal dari kasir** (`/kasir/batal/<id>/`, dari Riwayat): hanya untuk transaksi akunnya sendiri, hari ini
  & kemarin. Transaksi **tetap tercatat** sampai pemilik setuju; setuju = `void_sale` (stok & stempel kembali). Pemilik
  yang membatalkan langsung dari halaman transaksi otomatis menyelesaikan permintaannya.
- **Persetujuan** (`/transaksi/persetujuan/`): daftar menunggu (setujui/tolak + catatan, "setujui semua diskon"), 30
  keputusan terakhir. Juga bisa diputuskan di halaman detail transaksi. Ringkasan toko dan Dashboard akun menampilkan
  jumlah yang menunggu. Menolak diskon tidak mengubah transaksi, tetapi tercatat dan masuk tinjauan/laporan per kasir.
- **Shift & setoran buta** (`/kasir/shift/`): buka shift dengan modal awal; tutup shift dengan menghitung uang laci.
  Kasir **tidak pernah melihat** angka seharusnya atau selisihnya (riwayat kasir juga tidak lagi menampilkan total
  penjualan). Seharusnya = modal + penjualan tunai yang tidak dibatalkan. `require_shift` (bawaan mati): layar kasir
  meminta buka shift dulu; bila shift tidak ada saat membayar (mis. ditutup pemilik), shift dibuka otomatis supaya
  pembayaran **tidak pernah tertahan**. Pemilik: daftar shift (`/laporan/shift/`), detail (rincian, transaksi, permintaan
  batal di shift itu), tandai diperiksa + catatan, tutup paksa shift yang lupa ditutup.
- **Hitung stok oleh kasir** (`/kasir/hitung/`, bila `cashier_count` & hitung harian nyala): kasir mengerjakan daftar
  harian yang sama dengan pemilik (sekali sehari), buta, tanpa melihat hasil/selisih. Tombol **Hitung stok** (bertanda
  titik) muncul di layar kasir selama hari itu belum dikerjakan. Layar kasir **tidak lagi menerima angka stok** (hanya
  tanda "stok tercatat habis" / "sisa sedikit"), supaya hitungan kasir benar-benar buta.
- **Tinjauan mingguan** bertambah: diskon besar yang belum disetujui (yang disetujui tidak lagi jadi alarm),
  permintaan batal ditolak/belum diputus, selisih kas di atas batas & shift bermasalah (lebih dari 24 jam belum ditutup,
  ditutup tanpa hitungan).
- **Laporan per kasir** (menu Laporan): transaksi, penjualan, diskon, ditolak/menunggu, dibatalkan (+ diajukan), selisih
  kas per shift.
- Migrasi `pos 0010` (hanya tabel `hp_pos_*`). Tes: `tests/test_pos_kasir_kontrol.py`.

## Fase berikutnya (belum dikerjakan)

- **Fase 2**: promo otomatis, halaman promosi toko + editor terbatas + tombol tampilkan daftar harga, PWA (Tumbuh).
- **Fase 3**: pengukuran tempat simpan (1 GB / 5 GB) dan pembelian tambahan dari aplikasi.
- Kemungkinan: mode offline, foto barang, barang timbangan.

## Printer struk: cetak langsung dari browser (7 Desember 2026)

Masalah: tombol "Cetak struk" memakai dialog cetak browser. Di Android, dialog itu hanya menampilkan printer yang
punya *layanan cetak* (Mopria / plugin pabrik). Kebanyakan printer thermal murah, Bluetooth maupun kabel, tidak punya,
jadi tidak muncul. Keputusan pemilik: tetap web (tanpa aplikasi native), dengan **satu alur "Hubungkan printer"** yang
mencoba semua cara, bukan halaman tes terpisah.

- **Server** membuat struk dalam perintah ESC/POS (`apps/pos/escpos.py`): hanya ASCII (huruf beraksen diubah, karakter
  kontrol dibuang supaya isi struk tidak bisa menyisipkan perintah), lebar 32/42/48 huruf, tinggi ganda untuk nama
  toko & TOTAL, maju 4 baris + potong (diabaikan printer tanpa pisau). Isi sama dengan struk HTML.
  - `GET /kasir/struk/<id>/escpos/?kolom=32|42|48` (kasir toko itu saja; lebar lain → mengikuti ukuran kertas toko).
  - `GET /kasir/printer/?tes=1&cara=…` → struk tes (selebar 32 huruf + penggaris A/B/C untuk memilih ukuran kertas).
- **Browser** (`static/js/printer.js`) mengirim byte itu lewat:
  | Cara | API | Catatan |
  |---|---|---|
  | Bluetooth biasa | Web Serial + `bluetoothServiceClassId` SPP | Android Chrome 138+ (printer dipasangkan dulu); komputer: port COM/USB-serial |
  | Bluetooth BLE | Web Bluetooth | Layanan printer umum (18f0, e7810a71, 49535343, ff00, ffe0, fee7, ae30), kirim per 20 byte |
  | Kabel USB/OTG | WebUSB | Antarmuka kelas printer (7) + endpoint bulk OUT. Di Windows, printer yang sudah memakai driver ditolak → pakai dialog |
  | RawBT | `intent:base64,…;scheme=rawbt` | Cadangan Android; bila belum terpasang Chrome membuka Play Store |
  | Dialog cetak | `window.print()` | Komputer dengan driver, iPhone (AirPrint) |
  Browser mewajibkan kasir memilih printer sendiri (jendela pilih perangkat) **sekali**; setelah itu printer disambung
  ulang otomatis (`getPorts`/`getDevices`). BLE di Chrome yang belum punya `bluetooth.getDevices()` meminta pilih ulang
  sekali setelah halaman dibuka lagi (jendela hanya menampilkan printer yang sama).
- **Halaman Printer** (`/kasir/printer/`, menu **Printer** di layar kasir): cek perangkat & browser (iPhone, Chrome lama,
  bukan Chrome, Bluetooth mati), pertanyaan *Bluetooth / Kabel USB / Tidak tahu* → urutan cara yang cocok → setiap cara
  satu ketukan → struk tes → "keluar dan terbaca?" → pilih baris A/B/C (58 mm / 80 mm 42 huruf / 80 mm 48 huruf) →
  cetak otomatis ya/tidak. Semua percobaan tercatat di **Hasil percobaan** (untuk bantuan). Pengaturan (cara, printer,
  lebar, otomatis, 1–3 salinan) disimpan di `localStorage` perangkat itu saja, **tidak dikirim ke server**.
- **Layar kasir**: bila *cetak otomatis* nyala, struk dikirim begitu dialog "Transaksi berhasil" muncul (masih dalam
  ketukan Bayar), tombol berubah menjadi "Cetak ulang struk". Status: mencetak / terkirim / pesan gagal + "Cetak lewat
  dialog browser" · "Atur printer". Transaksi **sudah tersimpan** sebelum mencetak; printer bermasalah tidak menahan
  antrian. Tanpa printer: tautan "Printer tidak muncul? Hubungkan printer". Struk dari Riwayat: "Cetak ke printer" +
  "Dialog cetak".
- **Izin perangkat**: `Permissions-Policy` seluruh situs `bluetooth=(), serial=(), usb=()`; dibuka (`self`) hanya di
  layar kasir, halaman Printer, dan struk kasir (`allow_printer` di `apps/core/middleware.py`).
- **Tidak bisa**: iPhone/iPad + printer thermal Bluetooth (Apple tidak menyediakan Bluetooth/serial/USB untuk web; perlu
  aplikasi native), printer yang tidak memakai ESC/POS (printer label TSPL/CPCL, printer mini dengan protokol sendiri).
  Belum diuji dengan printer fisik: alur diuji dengan printer tiruan di Chrome; uji lapangan dengan printer pelanggan.
- Tes: `tests/test_pos_printer.py`.
