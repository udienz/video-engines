# Lingkungan Developer

Panduan menjalankan fondasi Milestone 1 di komputer sendiri. Semua perintah di sini sudah dijalankan pada 1 Desember 2026 (lihat [Implementation Roadmap](implementation-roadmap.md) untuk buktinya). Stack mengikuti [MVP Implementation Stack](decisions/mvp-implementation-stack.md).

## Yang sudah ada

- Tiga layanan Python: API (port 8000), Worker Gateway (8100), dan Orchestrator (8200, tidak dipublikasikan ke host).
- Setiap layanan baru punya `/healthz` dan `/readyz`, logging JSON dengan correlation ID, format galat yang stabil, dan validasi konfigurasi saat start. Belum ada logika domain.
- PostgreSQL 16 dan Redis 7.4 lewat Docker Compose.

Belum ada: skema database (Milestone 2), worker dan dispatch agent (Milestone 5), dashboard (Milestone 7).

## Prasyarat

| Alat | Versi yang dipakai | Untuk |
|---|---|---|
| uv | 0.11.x | Python, dependensi, menjalankan alat |
| Python | 3.13 (uv bisa mengunduhnya) | layanan |
| Docker Engine dengan Compose v2 | Compose 2.17 atau lebih baru (butuh `--wait`) | PostgreSQL, Redis, image layanan |
| GNU make | apa saja | perintah developer |

Tidak ada secret sungguhan yang dibutuhkan. Semua nilai di `config/.env.example` adalah placeholder.

## Langkah pertama

```bash
make setup     # uv sync --locked --all-packages
make check     # ruff, mypy strict, tes unit, pemeriksaan dokumentasi
make env       # salin config/.env.example ke .env (sekali saja)
make up        # build image, jalankan semua layanan, tunggu sampai healthy
```

Cek layanan:

```bash
curl -s http://127.0.0.1:8000/readyz    # API
curl -s http://127.0.0.1:8100/readyz    # Worker Gateway
make ps
make logs
make down      # berhenti, volume database tetap ada
```

`/healthz` hanya menjawab bahwa proses hidup. `/readyz` memeriksa dependensi (PostgreSQL untuk API dan Gateway, PostgreSQL dan Redis untuk Orchestrator) dengan batas waktu `VE_DEPENDENCY_TIMEOUT_SECONDS`, lalu mengembalikan 503 bila ada yang gagal. Isi respons hanya memuat kode alasan dan nama kelas galat, bukan pesan galat mentah.

## Pemeriksaan dokumentasi

```bash
make docs-check
```

Memeriksa tautan relatif dan anchor yang rusak, dokumen orphan (tidak bisa dicapai dari `README.md`, `CLAUDE.md`, atau `AGENTS.md`), dan tautan ke dokumen di `docs/archive/`. Aturannya ada di bagian "Documentation rules" pada [CLAUDE.md](../CLAUDE.md). Pemeriksaan ini juga berjalan di CI.

## Tes integrasi

Tes integrasi butuh PostgreSQL dan Redis sungguhan. Paling mudah memakai Compose yang sedang berjalan:

```bash
make up
set -a; . ./.env; set +a
make test-integration
```

Tanpa `VE_TEST_DATABASE_URL` dan `VE_TEST_REDIS_URL`, tes integrasi dilewati. CI memasang `VE_REQUIRE_INTEGRATION=1` sehingga variabel yang hilang membuat tes gagal, bukan dilewati diam-diam.

## Menjalankan satu layanan tanpa Docker

```bash
set -a; . ./.env; set +a
uv run python -m ve_api            # atau ve_orchestrator, ve_worker_gateway
```

Layanan membaca variabel berawalan `VE_`. Tanpa konfigurasi wajib, proses berhenti dengan kode keluar 2 dan log yang menyebut nama variabelnya, tanpa menampilkan nilainya. Dengan `VE_ENVIRONMENT=prod`, nilai yang masih memuat `change-me` ditolak.

## Konfigurasi

| Variabel | Default | Keterangan |
|---|---|---|
| `VE_ENVIRONMENT` | `dev` | `dev`, `test`, atau `prod` |
| `VE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `VE_LOG_FORMAT` | `json` | `json` atau `console` |
| `VE_HTTP_HOST` | `127.0.0.1` (`0.0.0.0` di image) | alamat bind |
| `VE_HTTP_PORT` | 8000, 8100, 8200 | per layanan |
| `VE_DEPENDENCY_TIMEOUT_SECONDS` | `2` | batas tiap pemeriksaan readiness |
| `VE_DATABASE_URL` | wajib | `postgresql://...` |
| `VE_REDIS_URL` | wajib untuk Orchestrator | `redis://...` atau `rediss://...` |

## Tata letak kode

```
pyproject.toml              root workspace uv, konfigurasi ruff, mypy, pytest
uv.lock                     lockfile, selalu di-commit
packages/shared/            ve_shared: config, logging, errors, health, service (app factory)
services/api/               ve_api
services/orchestrator/      ve_orchestrator
services/worker-gateway/    ve_worker_gateway
tests/unit/                 tes tanpa layanan luar
tests/integration/          tes dengan PostgreSQL dan Redis sungguhan (marker integration)
infrastructure/docker/      satu Dockerfile untuk semua layanan Python
infrastructure/compose/     compose.dev.yaml
.github/workflows/ci.yml    lint, tipe, tes unit, tes integrasi, build image, boot Compose
```

## Catatan untuk jaringan dengan proxy TLS

Build image mengunduh paket dari PyPI. Di jaringan yang memasang proxy TLS sendiri, langkah `pip install uv` dan `uv sync` di dalam build gagal dengan galat sertifikat. Dockerfile di repo tidak menangani hal ini. Untuk lingkungan seperti itu, buat salinan Dockerfile lokal yang memasang CA proxy di tahap build. Jangan mematikan verifikasi TLS.

Docker Hub juga bisa membalas `429 Too Many Requests` untuk pull anonim. Base image Python bisa diganti tanpa mengubah file lewat `--build-arg PYTHON_IMAGE=...`, misalnya ke mirror yang memuat tag yang sama.
