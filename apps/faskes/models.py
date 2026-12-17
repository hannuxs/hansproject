"""Puskesmas dan akun nakes untuk robot pengisi CKG (Sehat Indonesiaku).

Aturan, keputusan pemilik, dan rancangan modul ini TIDAK disimpan di proyek ini, tetapi di
folder dokumen yang ditunjuk ``AGENTS.md`` di akar proyek. Baca itu dulu sebelum mengubah apa pun.

Susunannya (tahap 2: puskesmas, akun nakes, login):
- ``Faskes``: satu puskesmas = satu subdomain (``<nama>.hansproject.app``). Dibuat pemilik
  HANS Project lewat panel, dengan satu pengelola (akun Google pelanggan).
- ``Nakes``: akun per orang (nama pengguna + password), dibuat pengelola. Namanya nanti dicatat
  sebagai petugas di setiap pekerjaan, jadi satu akun TIDAK boleh dipakai bergantian.
- ``SesiNakes``: sesi login nakes. Cookie berisi token acak; database menyimpan hash-nya.

Data puskesmas dan nakes TIDAK pernah dihapus oleh sistem: hubungannya memakai ``PROTECT``,
supaya menghapus akun pelanggan di panel tidak ikut menghapus data puskesmas (dan nanti data pasien).
"""
from __future__ import annotations

from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

from apps.pos import subdomains

MAX_NAKES = 50  # akun nakes per puskesmas

username_validator = RegexValidator(
    r"^[a-z0-9][a-z0-9._-]{2,29}$",
    "3–30 karakter: huruf kecil, angka, titik, minus, atau garis bawah. Tanpa spasi.",
)


class Faskes(models.Model):
    """Satu puskesmas. Nakes masuk di ``<subdomain>.hansproject.app``."""

    nama = models.CharField("nama puskesmas", max_length=100)
    subdomain = models.CharField(
        "alamat web nakes", max_length=30, unique=True,
        help_text="Nakes membuka <alamat>.hansproject.app. Huruf kecil, angka, dan tanda minus.",
    )
    pengelola = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="faskes_dikelola", verbose_name="pengelola",
    )
    aktif = models.BooleanField(
        "aktif", default=True,
        help_text="Matikan untuk mengunci web nakes. Data tetap tersimpan dan tidak dihapus.",
    )
    catatan_admin = models.TextField(
        "catatan untuk pengelola", blank=True, help_text="Tampil di halaman pengelola, misalnya alasan dinonaktifkan.",
    )
    dibuat_pada = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hp_faskes_faskes"
        ordering = ["nama"]
        verbose_name = "puskesmas"
        verbose_name_plural = "puskesmas"

    def __str__(self) -> str:
        return self.nama

    @property
    def host(self) -> str:
        return subdomains.store_host(self.subdomain)

    @property
    def nakes_url(self) -> str:
        return subdomains.store_url(self.subdomain, "/")

    @property
    def status_label(self) -> str:
        return "Aktif" if self.aktif else "Nonaktif"


class Nakes(models.Model):
    """Akun satu tenaga kesehatan. Dibuat pengelola; password awal wajib diganti saat pertama masuk."""

    faskes = models.ForeignKey(Faskes, on_delete=models.PROTECT, related_name="nakes_set")
    nama = models.CharField("nama lengkap", max_length=80, help_text="Dicatat sebagai nama petugas.")
    username = models.CharField("nama pengguna", max_length=30, validators=[username_validator])
    password_hash = models.CharField(max_length=128)
    wajib_ganti_password = models.BooleanField(default=True)
    aktif = models.BooleanField("aktif", default=True)
    gagal = models.PositiveSmallIntegerField(default=0)
    terkunci_sampai = models.DateTimeField(null=True, blank=True)
    terakhir_masuk = models.DateTimeField("terakhir masuk", null=True, blank=True)
    password_diganti = models.DateTimeField(null=True, blank=True)
    dibuat_pada = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "hp_faskes_nakes"
        ordering = ["-aktif", "nama"]
        constraints = [models.UniqueConstraint(fields=["faskes", "username"], name="hp_faskes_nakes_username_uniq")]
        verbose_name = "nakes"
        verbose_name_plural = "nakes"

    def __str__(self) -> str:
        return self.username

    @property
    def label(self) -> str:
        return f"{self.nama} ({self.username})"

    @property
    def terkunci(self) -> bool:
        return bool(self.terkunci_sampai and self.terkunci_sampai > timezone.now())


class SesiNakes(models.Model):
    """Sesi login nakes. Berakhir paling lambat ``berakhir_pada``, atau lebih cepat bila lama tidak dipakai."""

    nakes = models.ForeignKey(Nakes, on_delete=models.CASCADE, related_name="sesi")
    key_hash = models.CharField(max_length=64, unique=True)
    dibuat_pada = models.DateTimeField(auto_now_add=True)
    terakhir_aktif = models.DateTimeField()
    berakhir_pada = models.DateTimeField(db_index=True)

    class Meta:
        db_table = "hp_faskes_sesi_nakes"
