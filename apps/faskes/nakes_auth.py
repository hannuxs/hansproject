"""Login nakes di subdomain puskesmas (``<puskesmas>.hansproject.app``).

Meniru ``apps/pos/cashier_auth.py``, dengan aturan yang lebih ketat karena nanti ada data pasien:

- Password minimal 12 karakter, diperiksa dengan pemeriksa password yang sama dengan panel
  (``AUTH_PASSWORD_VALIDATORS``). Disimpan sebagai hash, tidak pernah apa adanya.
- Password dari pengelola WAJIB diganti saat pertama masuk.
- Sesi paling lama 12 jam, dan berakhir setelah 60 menit tidak dipakai.
- 5 kali salah: akun terkunci 15 menit. Ditambah batas percobaan per alamat IP (di view).
- Cookie ``hp_nakes`` TANPA atribut Domain, jadi hanya berlaku di subdomain puskesmas itu sendiri.
  Sesi juga diperiksa milik puskesmas yang sedang dibuka.
- Mengganti password atau menonaktifkan akun langsung mengeluarkan semua perangkatnya.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.utils import timezone

from .models import Faskes, Nakes, SesiNakes

COOKIE = "hp_nakes"
SESSION_MAX = timedelta(hours=12)
IDLE_MAX = timedelta(minutes=60)
TOUCH_EVERY = timedelta(minutes=1)  # "terakhir aktif" tidak perlu ditulis di setiap permintaan
MAX_FAILURES = 5
LOCK_MINUTES = 15
GENERIC_ERROR = "Nama pengguna atau password salah."
_DUMMY_HASH = None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii", "ignore")).hexdigest()


class _PasswordOwner:
    """Bahan untuk pemeriksa "password terlalu mirip dengan nama pengguna/nama"."""

    def __init__(self, nakes: Nakes):
        self.username = nakes.username
        self.first_name = nakes.nama


def check_new_password(nakes: Nakes, raw: str) -> None:
    """ValidationError bila password terlalu pendek, terlalu umum, hanya angka, atau mirip nama."""
    validate_password(raw, user=_PasswordOwner(nakes))


def set_password(nakes: Nakes, raw: str, *, must_change: bool) -> None:
    """Simpan password baru (sudah diperiksa). Semua perangkat yang sedang masuk ikut keluar.

    ``must_change``: True bila password dibuat pengelola (nakes wajib menggantinya saat masuk).
    Pemanggil yang menyimpan ``nakes``.
    """
    nakes.password_hash = make_password(raw)
    nakes.wajib_ganti_password = must_change
    nakes.gagal = 0
    nakes.terkunci_sampai = None
    nakes.password_diganti = timezone.now()
    if nakes.pk:
        nakes.sesi.all().delete()


def logout_everywhere(nakes: Nakes) -> int:
    deleted, _ = nakes.sesi.all().delete()
    return deleted


def _dummy_check(password: str) -> None:
    """Samakan waktu proses walau nama pengguna tidak ada (cegah menebak nama pengguna)."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = make_password("dummy-password-yang-tidak-dipakai")
    check_password(password, _DUMMY_HASH)


class LoginResult:
    def __init__(self, nakes: Nakes | None = None, error: str = ""):
        self.nakes = nakes
        self.error = error


def authenticate(faskes: Faskes, username: str, password: str) -> LoginResult:
    username = (username or "").strip().lower()
    nakes = Nakes.objects.filter(faskes=faskes, username=username, aktif=True, faskes__aktif=True).first()
    if nakes is None:
        _dummy_check(password)
        return LoginResult(error=GENERIC_ERROR)
    if nakes.terkunci:
        minutes = max(1, int((nakes.terkunci_sampai - timezone.now()).total_seconds() // 60) + 1)
        return LoginResult(error=f"Terlalu banyak password salah. Akun ini terkunci sementara, coba lagi {minutes} menit lagi.")
    if not check_password(password, nakes.password_hash):
        nakes.gagal += 1
        if nakes.gagal >= MAX_FAILURES:
            nakes.terkunci_sampai = timezone.now() + timedelta(minutes=LOCK_MINUTES)
            nakes.gagal = 0
        nakes.save(update_fields=["gagal", "terkunci_sampai"])
        return LoginResult(error=GENERIC_ERROR)
    return LoginResult(nakes=nakes)


def password_matches(nakes: Nakes, password: str) -> bool:
    return check_password(password, nakes.password_hash)


def _set_cookie(response, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(SESSION_MAX.total_seconds()),
        path="/",
        secure=settings.MEMBER_COOKIE_SECURE,
        httponly=True,
        samesite="Strict",
    )


def login(request, response, nakes: Nakes) -> None:
    now = timezone.now()
    SesiNakes.objects.filter(nakes=nakes, berakhir_pada__lt=now).delete()  # bersih-bersih sesi lama
    token = secrets.token_urlsafe(32)
    SesiNakes.objects.create(nakes=nakes, key_hash=_hash(token), terakhir_aktif=now, berakhir_pada=now + SESSION_MAX)
    Nakes.objects.filter(pk=nakes.pk).update(terakhir_masuk=now, gagal=0, terkunci_sampai=None)
    _set_cookie(response, token)
    request._nakes = nakes


def logout(request, response) -> None:
    if token := request.COOKIES.get(COOKIE):
        SesiNakes.objects.filter(key_hash=_hash(token)).delete()
    response.delete_cookie(COOKIE, path="/", samesite="Strict")
    request._nakes = None


def get_nakes(request, faskes: Faskes) -> Nakes | None:
    """Nakes yang sedang masuk di puskesmas ini (atau None). Hasilnya disimpan di request."""
    if hasattr(request, "_nakes"):
        return request._nakes
    nakes = None
    token = request.COOKIES.get(COOKIE, "")
    if 20 <= len(token) <= 100:
        now = timezone.now()
        session = (
            SesiNakes.objects.select_related("nakes")
            .filter(
                key_hash=_hash(token),
                berakhir_pada__gt=now,
                terakhir_aktif__gt=now - IDLE_MAX,
                nakes__faskes=faskes,
                nakes__aktif=True,
                nakes__faskes__aktif=True,
            )
            .first()
        )
        if session:
            nakes = session.nakes
            nakes.faskes = faskes  # objek puskesmas yang sama dengan request ini
            if now - session.terakhir_aktif > TOUCH_EVERY:
                SesiNakes.objects.filter(pk=session.pk).update(terakhir_aktif=now)
    request._nakes = nakes
    return nakes


def finish_response(request, response):
    """Hapus cookie yang sudah tidak berlaku, supaya browser tidak terus mengirimnya."""
    if request.COOKIES.get(COOKIE) and getattr(request, "_nakes", "unset") is None:
        response.delete_cookie(COOKIE, path="/", samesite="Strict")
    return response
