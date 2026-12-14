# Panduan Instalasi

Panduan ini membawa Anda dari mesin Linux yang baru sampai Video Engines berjalan di komputer sendiri (topologi development), lengkap dengan uji bahwa semuanya bekerja. Tidak perlu mengenal proyek ini sebelumnya.

Untuk server produksi, jangan pakai panduan ini. Ikuti [MVP Host Bring-up](docs/runbooks/mvp-host-bringup.md): di sana ada disk artefak khusus, secret strict, HTTPS untuk LAN, dan backup.

## Yang akan Anda dapatkan

Setelah selesai, mesin Anda menjalankan lewat Docker Compose:

| Layanan | Alamat | Fungsi |
|---|---|---|
| API | `http://127.0.0.1:8000` | API aplikasi dan Owner API |
| Worker Gateway | `http://127.0.0.1:8100` | Pintu komunikasi worker |
| Ingress HTTPS (Caddy) | `https://127.0.0.1:8443` | Satu pintu HTTPS ke API dan Gateway |
| PostgreSQL | `127.0.0.1:55432` | Sumber kebenaran status operasional |
| Redis | `127.0.0.1:56379` | Perantara dispatch task |

Orchestrator, dispatch agent, dan satu worker echo ikut berjalan di jaringan internal Compose (tidak dipublikasikan ke host).

> **Batas klaim panduan ini.** Yang sudah dijalankan pada Debian dengan uv 0.13.15 dan Node 22.24: pemasangan uv, `make setup`, `make lint typecheck`, `make docs-check`, `make test` (1049 tes lulus), dan `make dashboard-setup` serta lint, typecheck, dan tes dashboard. `make up`, `make smoke`, dan worker media/render **tidak dijalankan saat panduan ini ditulis** karena mesin uji tidak punya Docker. CI menjalankan `make up`, `make smoke`, `make up-media`, dan build render tanpa F5 (`make up-render-ci`) pada setiap pull request; `make up-render` penuh dengan F5/torch tidak dijalankan CI. Jika ada langkah Docker yang gagal di mesin Anda, lihat [Masalah umum](#masalah-umum) dan laporkan.

## 1. Prasyarat

Spesifikasi minimum mesin: Linux x86-64, 4 GB RAM (8 GB bila akan menjalankan worker render dengan suara F5), dan sekitar 20 GiB disk kosong (image render saja sekitar 1,7 GB; 7,7 GB dengan F5). Selain itu butuh akses internet keluar untuk mengunduh image dan paket.

| Alat | Versi | Untuk |
|---|---|---|
| git | apa saja | mengambil kode |
| GNU make | apa saja | semua perintah developer |
| python3 | 3.11 atau lebih baru | `scripts/preflight.py` dan `make secrets` (uv mengunduh Python 3.13 untuk layanan sendiri) |
| curl | apa saja | memasang uv dan mengecek layanan |
| Docker Engine + Compose v2 | Engine 24+, Compose 2.17+ (butuh `--wait`) | PostgreSQL, Redis, dan semua layanan |
| uv | 0.13.x | Python, dependensi, dan menjalankan alat |
| Node.js | 22.19 atau lebih baru | dashboard (lihat catatan di bawah) |
| Corepack + pnpm | pnpm 12.17.0, dipatok di workspace | dashboard |
| FFmpeg | dari paket distro | hanya untuk `make test-integration` |

> **Node 20 tidak cukup.** Vitest 5 memakai `undici` 8 yang mensyaratkan Node 22.19 ke atas. Di Node 20, `make dashboard-test` gagal dengan `Failed to start forks worker ... Cannot read properties of undefined (reading 'bind')`. CI memakai Node 22.

### Debian atau Ubuntu

```bash
sudo apt-get update
sudo apt-get install -y git make curl ca-certificates python3
```

**Docker.** Pasang Docker Engine dari repositori resmi Docker, bukan paket `docker.io` bawaan distro, supaya Compose v2 ikut: <https://docs.docker.com/engine/install/>. Lalu izinkan akun Anda memakai daemon dan masuk ulang (atau jalankan `newgrp docker`):

```bash
sudo usermod -aG docker "$USER"
docker version && docker compose version     # keduanya harus menjawab tanpa sudo
```

**uv.**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"          # tambahkan juga ke ~/.bashrc
uv --version
```

**Node.js 22 dan pnpm.** Pasang Node 22 terbaru lewat <https://nodejs.org/en/download> (atau nvm), lalu aktifkan Corepack. Perintah `corepack pnpm` di Makefile akan mengunduh pnpm 12.17.0 sesuai pin workspace.

```bash
node --version        # v22.19 atau lebih baru
corepack enable
```

Distro lain: pasang padanan paket yang sama; sisanya tidak berubah.

## 2. Ambil kode

```bash
git clone https://github.com/udienz/video-engines.git
cd video-engines
```

## 3. Pasang dependensi Python dan verifikasi

```bash
make setup             # uv sync --locked --all-packages; uv mengunduh Python 3.13 bila perlu
make lint typecheck    # ruff dan mypy strict; keduanya harus lulus
make docs-check        # tautan, anchor, dan dokumen yatim
```

Opsional, untuk memastikan kode sehat sebelum menjalankan apa pun: `make test` menjalankan tes unit (sekitar 1049 tes, kira-kira 15 detik di mesin 4 core). `make check` menjalankan lint, typecheck, tes unit, dan docs-check sekaligus.

## 4. Buat konfigurasi dan secret

```bash
make env        # menyalin config/.env.example ke .env (tidak menimpa yang sudah ada)
make secrets    # membangkitkan password dan token sebagai berkas di ./secrets
```

`.env` hanya berisi port dan placeholder; tidak ada secret yang perlu Anda ketik. Semua password dan token adalah berkas di `./secrets`, dibangkitkan acak, dan tidak pernah ditimpa bila sudah ada. **Jangan commit `.env` atau `secrets/`.**

Jika port bawaan sudah dipakai program lain, ubah `VE_DEV_*_PORT` di `.env` sekarang (lihat [Masalah umum](#masalah-umum)).

Sekarang periksa mesin dengan `scripts/preflight.py`. Skrip ini hanya membaca: ia tidak menjalankan container, tidak menulis berkas, dan tidak mencetak secret. Ia memeriksa Docker dan Compose, `make`, `python3`, ruang disk (minimal 20 GiB), memori, serta keberadaan `.env` dan `secrets/`, karena itu jalankan setelah `make env` dan `make secrets`.

```bash
python3 scripts/preflight.py
```

Setiap pemeriksaan berstatus `OK`, `WARN` (jalan, tapi baca catatannya), atau `FAIL` (tumpukan tidak akan naik). Selesaikan semua `FAIL` sebelum lanjut; kode keluarnya 1 bila ada yang gagal.

## 5. Jalankan tumpukan

```bash
make up
```

Perintah ini membangun image, menerapkan migrasi database, menjalankan semua layanan, dan menunggu sampai semuanya `healthy`. **Build pertama lama** (beberapa menit, tergantung koneksi). Cek hasilnya:

```bash
make ps                                   # semua layanan harus healthy
curl -s http://127.0.0.1:8000/readyz      # API
curl -s http://127.0.0.1:8100/readyz      # Worker Gateway
```

`/healthz` hanya menjawab bahwa proses hidup. `/readyz` memeriksa dependensi dan menjawab 503 dengan kode alasan bila ada yang gagal.

## 6. Uji ujung ke ujung

```bash
make smoke
```

Perintah ini menjalankan satu task echo lewat penjadwal, outbox, Redis, dispatch agent, Worker Gateway, worker, dan artifact store. Berhasil bila berakhir dengan `SUCCEEDED` dan kode keluar 0. Ini bukti terkuat bahwa instalasi Anda utuh.

Opsional: buktikan HTTPS ingress dengan sertifikat internalnya:

```bash
make ingress-ca     # menulis secrets/video-engines-root.crt dan mencetak langkah mempercayainya
curl --cacert secrets/video-engines-root.crt https://127.0.0.1:8443/api/healthz
```

## 7. Dashboard (opsional)

Dashboard dikembangkan terpisah dari layanan Python:

```bash
make dashboard-setup            # pnpm install --frozen-lockfile
make dashboard-generate-api     # membuat klien API bertipe dari skema OpenAPI
make dashboard-check            # lint, typecheck, tes, dan build
corepack pnpm --filter @video-engines/dashboard dev    # mendengarkan di 127.0.0.1 (alamat tercetak di terminal), meneruskan /api ke API di port 8000
```

Login dan data operasional butuh konfigurasi akun pemilik (OIDC). Cara menyiapkannya ada di [README dashboard](apps/dashboard/README.md) dan [Owner Access](docs/runbooks/owner-access.md).

## 8. Worker tambahan (opsional)

```bash
make up-media      # worker FFmpeg: transcode dan QC
make up-render     # worker render (Remotion) dan worker TTS; image besar, build pertama lama
```

Aturan suara: proyek ini **hanya memakai Libra TTS** untuk semua sintesis suara dan tidak pernah memakai Piper, termasuk untuk uji atau cadangan. Bila Libra tidak tersedia, sintesis berhenti dan melaporkan galat. Detail dan cara memilih mesin ada di [runbook narasi](docs/runbooks/narration.md). Pastikan kapabilitas worker berstatus `validated` di dashboard (Workers) atau lewat `GET /v1/owner/workers`.

Untuk tes integrasi yang memerlukan FFmpeg: pasang `ffmpeg` dari paket distro, lalu `make test-integration`. Jalankan sebelum deploy atau saat mengubah kode transcode dan QC.

## Menghentikan dan membersihkan

```bash
make down      # menghentikan semua layanan; data database tetap ada
make up        # menyalakan lagi
make logs      # mengikuti log semua layanan
```

`make down` tidak menghapus volume. Bila Anda ingin menghapus seluruh data development (database, artefak dev, token worker dev), tambahkan `--volumes` pada perintah `down` Compose. Itu **menghapus data tanpa bisa dikembalikan**; jangan lakukan di mesin yang menyimpan pekerjaan yang penting:

```bash
docker compose --env-file .env -f infrastructure/compose/compose.dev.yaml --profile media --profile render down --volumes
```

## Masalah umum

| Gejala | Penyebab dan jalan keluar |
|---|---|
| `permission denied ... /var/run/docker.sock` | Akun belum masuk grup `docker`. Jalankan `sudo usermod -aG docker "$USER"`, lalu masuk ulang. |
| `unknown flag: --wait` atau `up` tidak menunggu | Compose terlalu lama. Pasang Docker Engine resmi dengan Compose v2 2.17+ (`docker compose version`). |
| `port is already allocated` atau `address already in use` | Port bawaan terpakai. Ubah `VE_DEV_API_PORT`, `VE_DEV_GATEWAY_PORT`, `VE_DEV_POSTGRES_PORT`, `VE_DEV_REDIS_PORT`, `VE_DEV_HTTPS_PORT`, atau `VE_DEV_PROXY_PORT` di `.env`, lalu `make up` lagi. |
| `uv: command not found` | `export PATH="$HOME/.local/bin:$PATH"` (dan tambahkan ke `~/.bashrc`). |
| `make dashboard-test`: `Failed to start forks worker` | Node di bawah 22.19. Pasang Node 22 terbaru; lihat [Prasyarat](#1-prasyarat). |
| `ERR_PNPM_OUTDATED_LOCKFILE` | `pnpm-lock.yaml` tidak cocok dengan `package.json`. Pada checkout bersih ini tidak terjadi; bila Anda mengubah dependensi, jalankan `corepack pnpm install` lalu commit lockfile. |
| `/readyz` menjawab 503 | Baca kode alasannya: `dependency.schema_missing` berarti migrasi belum jalan (`make up` lagi), `storage.unavailable` berarti penanda artifact store belum ada. Daftar lengkap di [Incident Response](docs/runbooks/incident-response.md). |
| `make up` gagal karena berkas secret hilang | Jalankan `make secrets` (aman diulang), lalu `make up`. |
| Kesalahan `compose-config` atau variabel kosong | Pastikan `.env` ada (`make env`) dan Anda menjalankan dari akar repositori. |

## Langkah berikutnya

- [Lingkungan Developer](docs/development.md): rincian secret, migrasi database, worker, dan penjadwal.
- [Getting Started](docs/getting-started.md): memahami tujuan dan arsitektur platform.
- [Komponen repositori](docs/components.md) dan [Alur kerja produksi](docs/workflow.md).
- [MVP Host Bring-up](docs/runbooks/mvp-host-bringup.md): memasang di server sungguhan.
- [AGENTS.md](AGENTS.md): aturan kerja kontributor, termasuk branch, pull request, dan tes.
