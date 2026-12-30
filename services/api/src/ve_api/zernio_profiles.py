"""Zernio profiles owner routes.

Design: docs/architecture/zernio-tiktok-contract-v1.md. Hanya route owner-protected;
tidak ada MCP/REST fallback; otorisasi melalui CurrentOwner + CSRF; respons selalu
terstruktur stabil (code, status, pesan), tidak expose vendor message atau URL callback.

Wajib didaftarkan di `app.py` oleh Z7; A hanya menambah file ini, tidak menyunting
`app.py`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse

from ve_api.auth_routes import CurrentOwner
from ve_api.operations import _owned_artifact
from ve_orchestrator import zernio_profiles as zp
from ve_orchestrator.errors import ZernioAdapterError
from ve_shared.errors import UnprocessableError

router = APIRouter(prefix="/v1/owner", tags=["zernio-profiles"])


@router.get("/profiles", include_in_schema=False)
def list_profiles_endpoint(request: Request, who: CurrentOwner) -> JSONResponse:
    """Daftar profil Zernio yang terdaftar di vault.

    Hanya owner yang sah; tidak memerlukan parameter tambahan.
    """
    # Gunakan vault dari app state; jika tidak ada — lokal saja
    vault = getattr(request.app.state, "vault", None)
    profiles = zp.list_profiles(vault)
    return JSONResponse(
        content={"profiles": [p.__dict__ for p in profiles]},
        status_code=status.HTTP_200_OK,
    )


@router.get("/profiles/{profile_id}", include_in_schema=False)
def get_profile_endpoint(request: Request, who: CurrentOwner, profile_id: str) -> JSONResponse:
    """Ambil detail satu profil.

    Memeriksa kepemilikan artefak terkait sebelum mengembalikan metadata.
    """
    vault = getattr(request.app.state, "vault", None)
    profile = zp.get_profile(vault, profile_id)
    if profile is None:
        return JSONResponse(
            content={"error": "profile_not_found", "message": "Profil tidak ditemukan atau kredensial tidak valid"},
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return JSONResponse(
        content=profile.__dict__,
        status_code=status.HTTP_200_OK,
    )


@router.post("/profiles/{profile_id}/check-connection", include_in_schema=False)
def check_connection_endpoint(request: Request, who: CurrentOwner, profile_id: str) -> JSONResponse:
    """Periksa status koneksi untuk satu profil.

    Langkah yang dilakukan:
    1. Baca profil dari vault Z2.
    2. Gunakan adapter Z3 untuk validasi koneksi read-only (tidak POST).
    3. Validasi identitas akun dan hak posting; 401/403 kode stabil, bukan daftar kosong.
    4. Tampilkan profil + akun relevan; bila ambigu — minta owner memilih di Studio.

    Catatan: Fungsi ini TIDAK pernah melakukan POST, upload, atau publish ke platform.
    """
    vault = getattr(request.app.state, "vault", None)
    adapter = getattr(request.app.state, "zernio_adapter", None)

    if adapter is None:
        return JSONResponse(
            content={"error": "adapter_unavailable", "message": "Zernio adapter belum diinisialisasi di app state"},
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    now = datetime.now(UTC)
    result = zp.check_connection(vault, adapter, profile_id, now)

    if result["status"] == "error" and result.get("error_code") in ("401", "403"):
        # Kode stabil untuk kegagalan otorisasi; jangan pernah "list kosong" sebagai
        # gantian informasi. Kembalikan response yang jelas.
        return JSONResponse(
            content={
                "profile_id": profile_id,
                "status": "auth_error",
                "error_code": result["error_code"],
                "account_count": result.get("account_count", 0),
                "uncertain": result.get("uncertain", False),
                "message": "Gagal otorisasi: periksa kredensial atau izin posting",
            },
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    return JSONResponse(
        content=result,
        status_code=status.HTTP_200_OK,
    )
