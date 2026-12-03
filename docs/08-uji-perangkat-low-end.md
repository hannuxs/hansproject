# 08 — Uji perangkat low-end (27 November 2026)

Tujuan: memastikan website, akun, kasir, dan SIM tetap nyaman di HP kelas bawah (RAM ≤ 4 GB) dan sinyal lemah.

## Cara uji

Chrome headless dikendalikan lewat DevTools Protocol, server pratinjau (SQLite, data palsu) dengan kompresi gzip
seperti Caddy di produksi. Data uji: toko 300 barang, 40 KK / 121 warga, foto KK sintetis 12 MP (3 MB, seperti kamera HP).

| Profil | CPU | Jaringan | Layar |
|---|---|---|---|
| **Normal low-end** (HP RAM 3–4 GB) | 6× lebih lambat | 4G lambat: 1,6 Mbps turun, 750 kbps naik, jeda 150 ms | 360 px, DPR 2, 4 inti |
| **Berat** (HP RAM 2–3 GB / sinyal lemah) | 10× lebih lambat | 3G: 750 kbps turun, 250 kbps naik, jeda 300 ms | sama |

Diukur: waktu muat, FCP/LCP, TBT (lama layar "beku"), CLS, besar unduhan, JS heap, jumlah elemen, dan latensi
interaksi (ketuk barang kasir, cari, bayar, editor KK, unggah foto KK).

## Hasil halaman (buka pertama, tanpa cache)

| Halaman | Unduhan | Normal: muat / TBT | Berat: muat / TBT |
|---|---|---|---|
| Beranda | 72 KB | 1,4 dtk / 139 ms | 2,9 dtk / 465 ms |
| Halaman SIM | 73 KB | 1,2 dtk / 209 ms | 2,4 dtk / 628 ms |
| Warga: halaman instansi | 78 KB | 1,0 dtk / 0 ms | 1,9 dtk / 170 ms |
| Warga: formulir surat (NIK) | 78 KB | 0,9 dtk / 0 ms | 1,9 dtk / 154 ms |
| Akun: dashboard | 79 KB | 1,0 dtk / 0 ms | 2,1 dtk / 0 ms |
| SIM: data warga (40 KK) | 86 KB | 1,1 dtk / 0 ms | 2,1 dtk / 240 ms |
| SIM: KK baru | 90 KB | 1,3 dtk / 49 ms | 2,7 dtk / 166 ms |
| SIM: hasil scan KK | 93 KB | 1,4 dtk / 129 ms | 3,0 dtk / 780 ms |
| Toko: ringkasan | 79 KB | 1,0 dtk / 0 ms | 1,8 dtk / 81 ms |
| Toko: halaman publik | 67 KB | 1,4 dtk / 102 ms | 2,4 dtk / 256 ms |
| Kasir: layar kasir (300 barang) | 55 KB | 0,9 dtk / 219 ms | 1,5 dtk / 553 ms |

Semua halaman: CLS 0 (tidak ada lompatan tata letak), JS heap ≤ 1,6 MB, ≤ 1.336 elemen. Buka kedua (cache) ± 0,7–1,1 dtk.

## Interaksi

| Uji | Normal | Berat |
|---|---|---|
| Kasir: ketuk barang (12×) | 32–56 ms | 65–154 ms (rata-rata ±90 ms) |
| Kasir: cari per huruf | 27–96 ms | 46–167 ms |
| Kasir: bayar tunai sampai struk | 0,3 dtk | 0,5 dtk |
| Editor KK: ketik nama / ganti hubungan / tambah baris | 24 / 33 / 85 ms | 47 / 40 / 104 ms |
| Unggah foto KK 12 MP sampai formulir terisi | **8,3 dtk** | **14,3 dtk** |

## Perbaikan dari uji ini

1. **Unggah foto KK** (`static/js/sim.js`): foto dikecilkan ke 2600 px **WebP 0,8** (JPEG 0,8 bila browser tidak bisa
   membuat WebP) — 3 MB → ±160–300 KB (sebelumnya JPEG 0,9 ±780 KB). Diuji pada foto KK asli: hasil baca sama persis
   dengan foto asli di semua varian (2000–2600 px, WebP/JPEG 75–90). Memori gambar asli dilepas segera (`bitmap.close`).
   Dikirim lewat XHR dengan **persentase unggahan**; bila ditolak server, halaman berisi pesan kesalahan ditampilkan.
   Hasil: 19,6 → 8,3 dtk (4G lambat), 37 → 14,3 dtk (3G).
2. **Kasir** (`static/js/kasir.js`, `static/css/kasir.css`): ketukan hanya memperbarui tombol barang yang diketuk
   (sebelumnya semua ±240 tombol), dan `content-visibility: auto` pada tombol barang sehingga barang di luar layar
   tidak dihitung. TBT layar kasir (berat) 942 → 553 ms. *(Diganti pada uji FPS di bawah: `content-visibility`
   dicabut, diganti penggambaran bertahap.)*

## Server: RAM pembaca KK (komputer dev, RTX 2050)

| Mode | RAM diam | Puncak saat baca | Waktu baca |
|---|---|---|---|
| GPU (CUDA) | ±1,05 GB (pustaka CUDA/cuDNN) | ±1,3 GB | 3,0 dtk |
| CPU | ±135 MB | ±0,8 GB | 4,3 dtk |

Keduanya muat di server 4 GB bersama MariaDB & Caddy (satu proses Waitress, satu dokumen dibaca pada satu waktu).

## Uji FPS (3 Desember 2026)

Jeda antar-frame diukur dengan `requestAnimationFrame` selama gulir sentuh sintetis (turun-naik, 1.500 px/dtk) dan
interaksi, dinormalkan ke layar HP 60 Hz. Dua mode Chrome: **GPU** (Intel UHD terintegrasi) dan **GPU lemah**
(render perangkat lunak, Microsoft Basic Render Driver), masing-masing CPU 6× dan 10× lebih lambat.
Format: FPS / % frame tersendat (> 21 ms).

| Skenario | GPU, CPU 6× | GPU, CPU 10× | GPU lemah, CPU 6× | GPU lemah, CPU 10× |
|---|---|---|---|---|
| Gulir 8 halaman (beranda, SIM, akun, data warga, hasil scan KK, toko, kasir 300 barang) | 60 / 0% | 60 / 0% | 60 / 0% | 60 / 0% |
| Kasir: 16 ketukan barang | 60 / 3% | 60 / 5% | 55–57 / 3–4% | 44–48 / 7–8% |
| Kasir: buka/tutup keranjang | 60 / 0% | 60 / 4–6% | 59–60 / 0–1% | 59 / 2% |
| Editor KK: ketik & tambah baris | 60 / 3–4% | 60 / 8–9% | 44–46 / 15% | 32–36 / 20–23% |

- **Menggulir mulus 60 FPS di semua kondisi.** Uji A/B tanpa efek kaca buram (`backdrop-filter`) tidak berbeda.
  Catatan: simulasi tidak bisa memperlambat GPU itu sendiri, jadi biaya kaca buram di GPU HP sungguhan perlu dicek
  di HP nyata; bila tersendat, efek ini bisa dimatikan untuk HP RAM kecil.
- **Editor KK**: biaya utamanya pekerjaan wajib browser saat mengetik di kolom isian (±78 ms per huruf di CPU 6×,
  masih di bawah 100 ms = terasa langsung). Tidak diubah.

Perbaikan kasir dari uji FPS (diukur ulang, median 5 putaran untuk waktu buka):

1. Transisi `box-shadow` tombol barang dihapus (dihitung ulang di thread utama tiap frame); animasi "bump" memakai
   Web Animations (compositor) tanpa trik `offsetWidth` yang memaksa hitung tata letak.
2. `content-visibility: auto` dari putaran sebelumnya **dicabut**: mempercepat buka layar tetapi menambah beban
   IntersectionObserver di setiap frame saat barang diketuk (A/B CPU 10×: 45,4 → 48,5 FPS tanpa itu). Penggantinya:
   daftar barang **digambar bertahap** (48 barang pertama langsung, sisanya 64 per frame).
   Buka layar kasir (CPU 10× + 3G): muat 1,6 dtk, tampil pertama 1,28 dtk, TBT 572 ms (awal: 2,0 dtk / 2,1 dtk / 942 ms).
3. `clip-path` (sudut terpotong) diuji A/B: tidak berpengaruh berarti, desain dipertahankan.

## Catatan

- Halaman hasil scan KK paling berat (TBT 780 ms di profil berat) karena ±1.300 elemen isian; masih bisa dipakai.
- Batas atas memori di HP tidak bisa diukur langsung dari Chrome desktop; angka di atas (heap & elemen) jauh di bawah
  batas yang membuat HP 2–4 GB menutup tab.
