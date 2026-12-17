"""Formulir puskesmas (panel), akun nakes (pengelola), login, dan ganti password (nakes)."""
from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from apps.members.models import Member

from . import nakes_auth, services
from .models import MAX_NAKES, Faskes, Nakes

PASSWORD_HELP = "Minimal 12 karakter. Jangan memakai nama, tanggal lahir, atau kata yang mudah ditebak."  # nosec B105 - teks bantuan


def _password_field(label: str, *, autocomplete: str = "new-password", help_text: str = "") -> forms.CharField:
    return forms.CharField(
        label=label, required=False, strip=False, max_length=128, help_text=help_text,
        widget=forms.PasswordInput(attrs={"autocomplete": autocomplete}),
    )


# ---------------------------------------------------------------------------
# Panel pemilik HANS Project
# ---------------------------------------------------------------------------
class FaskesAdminForm(forms.ModelForm):
    """Panel: membuat puskesmas dan menunjuk pengelolanya (akun Google pelanggan)."""

    pengelola_email = forms.EmailField(
        label="Email Google pengelola", max_length=254,
        help_text="Pengelola harus sudah pernah masuk ke hansproject.app dengan Google. Ia yang membuat akun nakes.",
    )

    class Meta:
        model = Faskes
        fields = ["nama", "subdomain", "aktif", "catatan_admin"]
        widgets = {
            "subdomain": forms.TextInput(attrs={"autocapitalize": "none", "autocomplete": "off", "spellcheck": "false"}),
            "catatan_admin": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["pengelola_email"].initial = self.instance.pengelola.email
            self.fields["subdomain"].help_text += " Mengganti alamat membuat nakes harus membuka alamat baru."
        # Urutan tampil: pengelola setelah nama & alamat.
        self.order_fields(["nama", "subdomain", "pengelola_email", "aktif", "catatan_admin"])

    def clean_subdomain(self):
        return services.validate_subdomain(self.cleaned_data["subdomain"], instance=self.instance)

    def clean_pengelola_email(self):
        email = self.cleaned_data["pengelola_email"].strip()
        members = list(Member.objects.filter(email__iexact=email, is_active=True)[:2])
        if not members:
            raise ValidationError(
                "Belum ada pelanggan aktif dengan email ini. Minta pengelola masuk sekali ke hansproject.app dengan Google."
            )
        if len(members) > 1:
            raise ValidationError("Ada lebih dari satu akun dengan email ini. Hubungi pengembang.")
        self.instance.pengelola = members[0]
        return email


# ---------------------------------------------------------------------------
# Pengelola puskesmas: akun nakes
# ---------------------------------------------------------------------------
class NakesForm(forms.ModelForm):
    """Akun nakes per orang. Password dari pengelola wajib diganti nakes saat pertama masuk."""

    password = _password_field("Password awal", help_text=PASSWORD_HELP)
    password2 = _password_field("Ulangi password")

    class Meta:
        model = Nakes
        fields = ["nama", "username", "aktif"]
        labels = {"aktif": "Akun aktif"}
        help_texts = {
            "username": "Dipakai nakes untuk masuk. Huruf kecil, angka, titik, minus. Contoh: siti.rahma",
        }
        widgets = {
            "username": forms.TextInput(attrs={"autocapitalize": "none", "autocomplete": "off", "spellcheck": "false"}),
        }

    def __init__(self, *args, faskes: Faskes, **kwargs):
        super().__init__(*args, **kwargs)
        self.faskes = faskes
        if self.instance.pk:
            # Nama pengguna adalah identitas petugas di catatan kerja: tidak diganti.
            del self.fields["username"]
            self.fields["password"].label = "Password baru"
            self.fields["password"].help_text = (
                "Kosongkan bila tidak ingin mengganti. Password baru membuat nakes keluar dari semua perangkat "
                "dan wajib menggantinya lagi saat masuk."
            )
        else:
            self.fields["password"].required = True
            self.fields["password2"].required = True
            del self.fields["aktif"]  # akun baru selalu aktif

    def clean_username(self):
        username = self.cleaned_data["username"].strip().lower()
        if Nakes.objects.filter(faskes=self.faskes, username=username).exists():
            raise ValidationError("Nama pengguna ini sudah dipakai di puskesmas ini.")
        return username

    def clean(self):
        data = super().clean()
        if not self.instance.pk and self.faskes.nakes_set.count() >= MAX_NAKES:
            raise ValidationError(f"Sudah {MAX_NAKES} akun nakes (batas per puskesmas). Nonaktifkan akun yang tidak dipakai.")
        password, password2 = data.get("password") or "", data.get("password2") or ""
        if password or password2:
            if password != password2:
                self.add_error("password2", "Password tidak sama.")
            else:
                probe = Nakes(username=data.get("username") or self.instance.username, nama=data.get("nama") or "")
                try:
                    nakes_auth.check_new_password(probe, password)
                except ValidationError as exc:
                    self.add_error("password", exc)
        return data

    def save(self, commit: bool = True):
        nakes = super().save(commit=False)
        nakes.faskes = self.faskes
        password = self.cleaned_data.get("password")
        if password:
            nakes_auth.set_password(nakes, password, must_change=True)
        if self.instance.pk and "aktif" in self.changed_data and not nakes.aktif:
            nakes_auth.logout_everywhere(nakes)
        if commit:
            nakes.save()
        return nakes


# ---------------------------------------------------------------------------
# Nakes: masuk dan ganti password
# ---------------------------------------------------------------------------
class NakesLoginForm(forms.Form):
    username = forms.CharField(
        label="Nama pengguna", max_length=30,
        widget=forms.TextInput(attrs={"autocapitalize": "none", "autocomplete": "username", "spellcheck": "false", "autofocus": True}),
    )
    password = forms.CharField(
        label="Password", max_length=128, strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class GantiPasswordForm(forms.Form):
    password_lama = forms.CharField(
        label="Password sekarang", max_length=128, strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "autofocus": True}),
    )
    password_baru = forms.CharField(
        label="Password baru", max_length=128, strip=False, help_text=PASSWORD_HELP,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password_baru2 = forms.CharField(
        label="Ulangi password baru", max_length=128, strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, nakes: Nakes, **kwargs):
        super().__init__(*args, **kwargs)
        self.nakes = nakes

    def clean_password_lama(self):
        value = self.cleaned_data["password_lama"]
        if not nakes_auth.password_matches(self.nakes, value):
            raise ValidationError("Password sekarang salah.")
        return value

    def clean(self):
        data = super().clean()
        new, new2 = data.get("password_baru"), data.get("password_baru2")
        if new and new2 and new != new2:
            self.add_error("password_baru2", "Password baru tidak sama.")
        elif new:
            if data.get("password_lama") == new:
                self.add_error("password_baru", "Password baru harus berbeda dari password sekarang.")
            else:
                try:
                    nakes_auth.check_new_password(self.nakes, new)
                except ValidationError as exc:
                    self.add_error("password_baru", exc)
        return data
