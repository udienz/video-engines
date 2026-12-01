# Lingkungan Developer

Panduan menjalankan fondasi Milestone 1 di komputer sendiri. Semua perintah di sini sudah dijalankan pada 1 Desember 2026 (lihat [Implementation Roadmap](implementation-roadmap.md) untuk buktinya). Stack mengikuti [MVP Implementation Stack](decisions/mvp-implementation-stack.md).

## Yang sudah ada

- Layanan Python: API (port 8000), Worker Gateway (8100), Orchestrator (8200), dan dispatch agent (8300); dua yang terakhir tidak dipublikasikan ke host. Satu worker echo untuk pengembangan.
- Skema PostgreSQL dengan migrasi Alembic (`packages/persistence`) dan kontrak berversi (`packages/contracts`).
- Mesin workflow sebagai lapisan layanan Python, belum lewat HTTP: draft, validasi ketat, publish, rollback, proyeksi, dan pembuatan instance ([Workflow Engine](architecture/workflow-engine.md)).
- Eksekusi task: state machine, attempt dengan lease dan fencing, penjadwal, outbox dispatch ke Dramatiq, rekonsiliasi, notifikasi HOLD, dan `/metrics` ([Task Execution](architecture/task-execution.md)). Worker masih tiruan di tes.
- Worker Gateway ([Worker Gateway](architecture/worker-gateway.md)): autentikasi token per worker, registrasi, claim, heartbeat, progress, handoff artefak, hasil, dan pembatalan lewat HTTP.
- Dispatch agent per node ([Dispatch Agent](architecture/dispatch-agent.md)), SDK worker, worker echo, dan suite konformansi ([Worker Conformance](architecture/worker-conformance.md)).
- Setiap layanan baru punya `/healthz` dan `/readyz`, logging JSON dengan correlation ID, format galat yang stabil, dan validasi konfigurasi saat start. Belum ada logika domain.
- PostgreSQL 16 dan Redis 7.4 lewat Docker Compose.

Belum ada: API HTTP pemilik (issue #62, bersama login), worker sungguhan (media, AI, QC, publishing; Milestone 6 dan 7), dashboard (Milestone 7).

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

`/healthz` hanya menjawab bahwa proses hidup. `/readyz` memeriksa dependensi (PostgreSQL dan versi skema untuk ketiga layanan, ditambah Redis untuk Orchestrator) dengan batas waktu `VE_DEPENDENCY_TIMEOUT_SECONDS`, lalu mengembalikan 503 bila ada yang gagal. Isi respons hanya memuat kode alasan dan nama kelas galat, bukan pesan galat mentah.

## Database dan migrasi

`make up` menjalankan layanan sekali-jalan `migrate` yang menerapkan semua migrasi sebelum layanan lain dinyalakan. Di luar Compose:

```bash
set -a; . ./.env; set +a
make db-upgrade      # terapkan migrasi
make db-check        # gagal bila schema.py berubah tanpa migrasi
make db-revision MSG="tambah kolom x"   # bangkitkan migrasi baru, lalu review
```

Migrasi hanya maju (tanpa downgrade). Aturan menambah migrasi ada di [README paket persistence](../packages/persistence/README.md), dan desain tabel di [Data Model](architecture/data-model.md).

## Workers

Worker Gateway menerima worker yang membawa token bearer sendiri ([Worker Gateway](architecture/worker-gateway.md)). Daftarkan worker dan tulis tokennya ke berkas (mode 0400):

```bash
set -a; . ./.env; set +a
uv run python -m ve_worker_gateway.enroll enroll --node n1 --name w1 --token-file ./secrets/worker-w1.token
uv run python -m ve_worker_gateway.enroll enroll ... --rotate    # token baru, yang lama dicabut
uv run python -m ve_worker_gateway.enroll revoke --node n1 --name w1
```

Perintah `enroll` aman diulang: kalau berkas sudah berisi token yang masih berlaku, tidak ada yang berubah. Hanya nama yang dicetak, tidak pernah tokennya. Database hanya menyimpan SHA-256 token.

## Worker dev dan smoke test

`make up` menjalankan satu node (`dev-node`) dengan dispatch agent dan worker echo. Worker berada di jaringan `workers` dan `node` saja: ia tidak bisa menjangkau PostgreSQL atau Redis, dan tidak memegang kredensial keduanya. Tokennya dibuat otomatis oleh layanan `enroll-worker` dan disimpan di volume `dev-secrets`. Token node dev ada di `.env` (`VE_DEV_NODE_TOKEN`).

```bash
make up
make smoke     # satu task echo lewat scheduler, outbox, Redis, agent, Gateway, worker
```

`make smoke` membuat workflow echo, memulainya, dan menunggu sampai `SUCCEEDED` (batas `SMOKE_TIMEOUT`, bawaan 90 detik). Kode keluar 0 berarti seluruh jalur bekerja. Aturan worker dan cara menguji worker baru ada di [Worker Conformance](architecture/worker-conformance.md).

## Penjadwal dan notifikasi

Layanan Orchestrator menjalankan penjadwal di dalam prosesnya: tiap `VE_EXEC_TICK_INTERVAL_SECONDS` (bawaan 5 detik) ia merekonsiliasi, mendispatch, menerbitkan pesan outbox ke Redis (Dramatiq), dan mengirim notifikasi. Matikan dengan `VE_SCHEDULER_ENABLED=false`. Semua angka eksekusi adalah konfigurasi `VE_EXEC_*` dan daftar lengkapnya ada di [Task Execution](architecture/task-execution.md#configuration).

Notifikasi HOLD terkirim hanya jika salah satu saluran diisi di `.env`: `VE_NOTIFY_WEBHOOK_URL`, atau `VE_NOTIFY_TELEGRAM_BOT_TOKEN` bersama `VE_NOTIFY_TELEGRAM_CHAT_ID`. Tanpa itu, notifikasi tetap tersimpan di tabel `notification` dan tidak ada yang rusak. `VE_NOTIFY_DASHBOARD_BASE_URL` menambahkan tautan ke pesan.

Metrik Prometheus ada di `/metrics` tiap layanan. Jangan diteruskan lewat ingress publik.

## CI

Tiap pull request dan push ke `main` menjalankan job `what changed` yang membandingkan dua commit dengan `scripts/ci_changes.py`. Kalau yang berubah hanya berkas dokumentasi (`*.md`, isi `docs/`, `LICENSE*`, `.editorconfig`, `.gitignore`), job `lint, types, tests` dan `build images and boot dev topology` dilewati, dan hanya `documentation check` yang berjalan (sekitar sepuluh detik, tanpa dependensi). Perubahan lain, termasuk workflow, skrip, konfigurasi, Dockerfile, dan `uv.lock`, menjalankan semuanya. Kalau daftar berkas tidak bisa ditentukan (cabang baru, push pertama), semuanya juga berjalan.

Job dilewati lewat kondisi `if` pada job, bukan filter path pada workflow. Job yang dilewati dilaporkan sebagai lolos, jadi pengecekan wajib di branch protection kelak tidak menunggu tanpa akhir.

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

Tes database membuat dan menghapus database sendiri, jadi role di `VE_TEST_DATABASE_URL` harus boleh `CREATE DATABASE`. Tanpa `VE_TEST_DATABASE_URL` dan `VE_TEST_REDIS_URL`, tes integrasi dilewati. CI memasang `VE_REQUIRE_INTEGRATION=1` sehingga variabel yang hilang membuat tes gagal, bukan dilewati diam-diam.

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
packages/contracts/         ve_contracts: JSON Schema, model Pydantic, JSON kanonis dan SHA-256
packages/persistence/       ve_persistence: skema tabel, migrasi, readiness skema
services/api/               ve_api
services/orchestrator/      ve_orchestrator
services/worker-gateway/    ve_worker_gateway
tests/unit/                 tes tanpa layanan luar
tests/contract/             fixture kontrak: JSON Schema dan Pydantic harus sepakat
tests/integration/          tes dengan PostgreSQL dan Redis sungguhan (marker integration)
infrastructure/docker/      satu Dockerfile untuk semua layanan Python
infrastructure/compose/     compose.dev.yaml
.github/workflows/ci.yml    lint, tipe, tes unit, tes integrasi, build image, boot Compose
```

## Catatan untuk jaringan dengan proxy TLS

Build image mengunduh paket dari PyPI. Di jaringan yang memasang proxy TLS sendiri, langkah `pip install uv` dan `uv sync` di dalam build gagal dengan galat sertifikat. Dockerfile di repo tidak menangani hal ini. Untuk lingkungan seperti itu, buat salinan Dockerfile lokal yang memasang CA proxy di tahap build. Jangan mematikan verifikasi TLS.

Docker Hub juga bisa membalas `429 Too Many Requests` untuk pull anonim. Base image Python bisa diganti tanpa mengubah file lewat `--build-arg PYTHON_IMAGE=...`, misalnya ke mirror yang memuat tag yang sama.
