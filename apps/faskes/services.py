"""Aturan bisnis puskesmas dan akun nakes."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.utils import timezone

from apps.pos import subdomains

from . import nakes_auth
from .models import Faskes


def faskes_subdomain_taken(name: str, *, exclude: Faskes | None = None) -> bool:
    """Alamat sudah dipakai puskesmas lain."""
    qs = Faskes.objects.filter(subdomain=name)
    if exclude is not None and exclude.pk:
        qs = qs.exclude(pk=exclude.pk)
    return qs.exists()


def validate_subdomain(value: str, *, instance: Faskes | None = None) -> str:
    """Alamat puskesmas: aturan sama dengan alamat toko, dan tidak boleh bentrok dengan toko mana pun."""
    from apps.pos import services as pos_services

    name = subdomains.validate(value, noun="puskesmas")
    if pos_services.subdomain_taken(name, exclude_faskes=instance):
        raise ValidationError("Alamat ini sudah dipakai toko atau puskesmas lain, atau sedang dipesan pelanggan.")
    return name


def nakes_rows(faskes: Faskes) -> list:
    """Daftar nakes untuk halaman pengelola, dengan jumlah perangkat yang sedang masuk."""
    now = timezone.now()
    return list(
        faskes.nakes_set.annotate(
            perangkat=Count(
                "sesi",
                filter=Q(sesi__berakhir_pada__gt=now, sesi__terakhir_aktif__gt=now - nakes_auth.IDLE_MAX),
            )
        ).order_by("-aktif", "nama")
    )
