"""URL dashboard pemilik toko: hansproject.app/akun/toko/..."""
from django.urls import path

from . import views_owner as views

app_name = "toko"

urlpatterns = [
    path("", views.daftar, name="daftar"),
    path("tambah/", views.tambah, name="tambah"),
    path("tambah/<int:pk>/", views.buat_toko, name="buat"),
    path("<slug:sub>/", views.ringkasan, name="ringkasan"),
    path("<slug:sub>/barang/", views.barang, name="barang"),
    path("<slug:sub>/barang/baru/", views.barang_form, name="barang-baru"),
    path("<slug:sub>/barang/cari/", views.barang_cari, name="barang-cari"),
    path("<slug:sub>/barang/label/", views.barang_label, name="barang-label"),
    path("<slug:sub>/barang/impor/", views.barang_impor, name="barang-impor"),
    path("<slug:sub>/barang/ekspor/", views.barang_ekspor, name="barang-ekspor"),
    path("<slug:sub>/barang/hitung/", views.barang_hitung, name="barang-hitung"),
    path("<slug:sub>/barang/hitung/<int:pk>/", views.barang_hitung_hasil, name="barang-hitung-hasil"),
    path("<slug:sub>/barang/<int:pk>/", views.barang_form, name="barang-ubah"),
    path("<slug:sub>/barang/<int:pk>/hapus/", views.barang_hapus, name="barang-hapus"),
    path("<slug:sub>/barang/<int:pk>/pulihkan/", views.barang_pulihkan, name="barang-pulihkan"),
    path("<slug:sub>/kategori/", views.kategori, name="kategori"),
    path("<slug:sub>/kategori/<int:pk>/", views.kategori, name="kategori-ubah"),
    path("<slug:sub>/kategori/<int:pk>/hapus/", views.kategori_hapus, name="kategori-hapus"),
    path("<slug:sub>/kasir/", views.kasir, name="kasir"),
    path("<slug:sub>/kasir/<int:pk>/", views.kasir_akun, name="kasir-akun"),
    path("<slug:sub>/halaman/", views.halaman, name="halaman"),
    path("<slug:sub>/halaman/pratinjau/", views.halaman_pratinjau, name="halaman-pratinjau"),
    path("<slug:sub>/beli-toko/", views.beli_toko, name="beli-toko"),
    path("<slug:sub>/laporan/tinjauan/", views.tinjauan, name="tinjauan"),
    path("<slug:sub>/laporan/shift/", views.shift_list, name="shift"),
    path("<slug:sub>/laporan/shift/<int:pk>/", views.shift_detail, name="shift-detail"),
    path("<slug:sub>/transaksi/persetujuan/", views.persetujuan, name="persetujuan"),
    path("<slug:sub>/transaksi/", views.transaksi, name="transaksi"),
    path("<slug:sub>/transaksi/<int:pk>/", views.transaksi_detail, name="transaksi-detail"),
    path("<slug:sub>/transaksi/<int:pk>/struk/", views.transaksi_struk, name="transaksi-struk"),
    path("<slug:sub>/laporan/", views.laporan, name="laporan"),
    path("<slug:sub>/laporan/unduh/", views.laporan_unduh, name="laporan-unduh"),
    path("<slug:sub>/stempel/", views.stempel, name="stempel"),
    path("<slug:sub>/stempel/poster/", views.stempel_poster, name="stempel-poster"),
    path("<slug:sub>/stempel/<int:pk>/", views.stempel_kartu, name="stempel-kartu"),
    path("<slug:sub>/pengaturan/", views.pengaturan, name="pengaturan"),
    path("<slug:sub>/status/", views.status_toko, name="status"),
    path("<slug:sub>/perpanjang/", views.perpanjang, name="perpanjang"),
]
