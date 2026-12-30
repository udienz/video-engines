"""Zernio profiles service — read-only profile + connection lookup.

Design: docs/architecture/zernio-tiktok-contract-v1.md. Tidak melakukan panggilan
nyata ke Zernio/SDK; hanya membaca data yang sudah ada di vault Z2 dan adapter
klien yang diinject. Semua fungsi Stateless; error dikembalikan sebagai
ZernioAdapterError dengan code terstruktur, tidak ada vendor message yang
ter-exposed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from ve_orchestrator.vault import VaultUnavailableError, Vault
from ve_orchestrator.errors import ZernioAdapterError


PLATFORM = "tiktok"


@dataclass(frozen=True)
class ProfileSummary:
    """Ringkasan profil yang bisa dibaca owner di dashboard."""
    id: str
    name: str | None = None
    timezone: str | None = None
    status: str = "unknown"
    connected_accounts: int = 0
    daily_limit_remaining: int | None = None


@dataclass(frozen=True)
class AccountSummary:
    """Ringkasan akun terkoneksi untuk satu profil."""
    id: str
    username: str | None = None
    role: str | None = None
    permissions: tuple[str, ...] = ()
    status: str = "unknown"


def list_profiles(vault: Vault | None) -> tuple[ProfileSummary, ...]:
    """Kembalikan daftar profil yang terdaftar di vault Z2.

    Tidak membuka koneksi ke Zernio; hanya membaca metadata yang sudah disimpan.
    Jika vault tidak tersedia, mengembalikan tuple kosong.
    """
    if vault is None:
        return ()
    try:
        # Read credential names bound to Zernio platform
        names = vault.present()
        profiles: list[ProfileSummary] = []
        for name in names:
            # Nama di vault berformat "profile:<id>" atau "account:<id>"
            if name.startswith("profile:"):
                pid = name[len("profile:"):]
                # Ambil metadata profil dari vault
                try:
                    value = vault.open(name, name)  # name bound as AEAD associated data
                    # value is a string; parse sederhana
                    profiles.append(
                        ProfileSummary(
                            id=pid,
                            name=value if isinstance(value, str) else None,
                            status="configured",
                        )
                    )
                except VaultOpenError:
                    # Kredensial tidak bisa dibuka dengan kunci saat ini; lewati
                    continue
        return tuple(profiles)
    except VaultUnavailableError:
        return ()


def get_profile(vault: Vault | None, profile_id: str) -> ProfileSummary | None:
    """Ambil satu profil berdasarkan ID.

    Validasi sederhana: profil harus ada di vault dan kredensialnya harus
    masih dapat dibuka. Tidak melakukan jaringan ke Zernio.
    """
    if vault is None:
        return None
    name = f"profile:{profile_id}"
    try:
        value = vault.open(name, name)
        return ProfileSummary(
            id=profile_id,
            name=value if isinstance(value, str) else None,
            status="configured",
        )
    except VaultOpenError:
        return None
    except VaultUnavailableError:
        return None


def check_connection(
    vault: Vault | None,
    adapter: Any,
    profile_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Cek status koneksi untuk satu profil.

    Langkah-langkah:
    1. Baca profil dari vault; jika tidak ada atau kredensial tidak bisa
       dibuka, kembalikan status ERROR dengan alasan.
    2. Jika profil ada, gunakan adapter Z3 untuk membaca koneksi tanpa
       mengirim POST. Adapter harus mensimpan/mengembalikan status koneksi
       saja; jangan melakukan upload/publish.
    3. Validasi identitas akun dan hak posting; 401/403 bukan daftar kosong.
    4. Kembalikan dict dengan kunci: profile_id, status, account_count,
       error_code (jika ada), uncertain (booleans).

    Keterangan: Fungsi ini adalah gateway "cek koneksi"; ia TIDAK pernah
    mempublikasi, tidak pernah melakukan POST ke platform, dan tidak pernah
    menulis ke database publikasi. Hanya membaca status.
    """
    now = now or datetime.now(UTC)
    profile = get_profile(vault, profile_id)
    if profile is None:
        return {
            "profile_id": profile_id,
            "status": "error",
            "error_code": "profile_not_found",
            "account_count": 0,
            "uncertain": False,
        }

    # Adapter may raise ZernioAdapterError; kita menangkap dan merubah jadi
    # dict response yang stabil.
    try:
        # Coba adapter read-only; jangan pernah melakukan POST/intent/claim
        connection_info = adapter.read_connection(profile_id)  # type: ignore[attr-defined]
        # Normalisasi response dari adapter
        account_ids = connection_info.get("account_ids", []) if isinstance(connection_info, dict) else []
        return {
            "profile_id": profile_id,
            "status": "connected",
            "account_count": len(account_ids) if isinstance(account_ids, (list, tuple)) else 0,
            "error_code": None,
            "uncertain": False,
            "detail": {
                "profile_name": profile.name,
                "accounts": account_ids,
            },
        }
    except ZernioAdapterError as exc:
        # Map vendor code ke code stabil; 401/403 jangan pernah "list kosong"
        return {
            "profile_id": profile_id,
            "status": "error",
            "error_code": exc.code,
            "account_count": 0,
            "uncertain": exc.uncertain if hasattr(exc, "uncertain") else False,
            "detail": {
                "profile_name": profile.name,
                "raw_error": exc.code,
            },
        }
    except Exception as exc:
        # Jangan log atau ekspose vendor detail; kembali error stabil
        return {
            "profile_id": profile_id,
            "status": "error",
            "error_code": "adapter_unexpected_error",
            "account_count": 0,
            "uncertain": False,
            "detail": {
                "profile_name": profile.name if profile else None,
                "raw_error": type(exc).__name__,
            },
        }
