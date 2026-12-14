# Panduan Instalasi Production

Panduan ini membawa Anda dari mesin Linux yang baru sampai Video Engines berjalan di production, lengkap dengan checklist penerimaan MVP. Setiap perintah ada di repositori ini.

**Status (2026-12-14): panduan ini ditulis berdasarkan desain, CI, dan uji di VPS sementara. Belum ada langkah yang dijalankan di host target produksi (Dell 5070 milik pemilik).** Bagian yang belum dijalankan di host target disebutkan di tiap langkah. Jangan catat MVP atau production readiness sebagai tercapai sampai [checklist penerimaan](#checklist-penerimaan-mvp) terisi dengan bukti dari host nyata.

Untuk menjalankan di mesin development (lokal, tanpa disk khusus), gunakan `make up` biasa seperti yang dijelaskan di [Lingkungan Developer](docs/development.md).

---

## 0. Periksa host lebih dulu

Jalankan ini sebelum apa pun. Skrip ini hanya membaca; ia tidak menjalankan container, tidak menulis berkas, dan tidak mencetak secret. Kode keluar 1 bila ada yang gagal.

```bash
python3 scripts/preflight.py --production --render \
  --secrets-dir /etc/video-engines/secrets --env-file .env
```

`FAIL` menghentikan instalasi; `WARN` perlu dibaca.

### Prasyarat host

| Kebutuhan | Nilai | Sumber |
|---|---|---|
| Arsitektur | x86-64 Linux | — |
| OS | Linux apa saja yang menjalankan Docker Engine. Image memakai Debian bookworm; CI memakai Ubuntu 24.04 | `Dockerfile` |
| RAM | Minimal 4 GB (control plane + worker media). 8 GB bila render dengan F5 (model F5 saja bisa puncak 3,3 GB) | [render README](workers/render/README.md) |
| Disk | Minimal 20 GiB bebas untuk image (render image ~1,7 GB; ~7,7 GB dengan F5), ditambah disk khusus artefak | `scripts/preflight.py` |
| Docker | Engine 24 atau lebih baru, Compose v2 2.17+ (butuh `--wait`), dijalankan user yang bisa menjangkau daemon | `scripts/preflight.py` |
| Alat host | `make`, `git`, `python3` 3.11 atau lebih baru. `ffmpeg` hanya untuk `make test-integration` | [development.md](docs/development.md) |
| Versi yang dipatok di image | Python 3.13, Node 22, PostgreSQL 19.0, Redis 8.4.0, Remotion dari `package-lock.json` | Dockerfile dan `compose.dev.yaml` |
| Jaringan | Keluar ke Docker Hub dan Hugging Face saat build; keluar ke penyedia stock dan Google saat `footage` dan publisher berjalan. Worker tidak punya rute keluar | [Worker Gateway](docs/architecture/worker-gateway.md) |

---

## 1. Ambil kode

```bash
git clone https://github.com/udienz/video-engines.git
cd video-engines
git checkout <SHA rilis>      # selalu commit tertentu di host production, bukan branch yang bergerak
```

---

## 2. Buat konfigurasi

```bash
make env-production    # menyalin config/.env.production.example ke .env (tidak menimpa yang sudah ada)
```

Jika `.env` sudah ada dari development, cadangkan dan ganti dengan `config/.env.production.example` sebelum lanjut.

Edit `.env`:

| Variabel | Isi | Alasan |
|---|---|---|
| `VE_ENVIRONMENT` | `prod` | Layanan menolak nilai `change-me` di mode prod |
| `VE_INGRESS_BIND`, `VE_INGRESS_ADDRESS` | Alamat LAN host | HTTPS ingress melayani LAN; jangan `0.0.0.0` |
| `VE_OWNER_SUBJECT`, `VE_OIDC_*`, `VE_OWNER_PUBLIC_ORIGIN` | Per [Owner Access](docs/runbooks/owner-access.md#api-configuration) | Login pemilik |
| `VE_INTAKE_WORKFLOW_KEY` | `production` (atau isi dari dashboard) | Intake menjawab 503 selama kosong |
| `VE_NOTIFY_TELEGRAM_CHAT_ID` | Chat ID | Notifikasi HOLD; juga butuh file token bot |
| `VE_RENDER_MEMORY_LIMIT`, `VE_RENDER_CONCURRENCY` | Nilai terukur di host | Default Compose adalah 1500m, 1 |
| `VE_RENDER_WITH_HYPERFRAMES`, `VE_RENDER_RENDERERS` | `0` / `remotion` kecuali pemilik memilih HyperFrames | Renderer kedua adalah opt-in |
| `VE_HOST_ARTIFACTS_DIR` | Path absolut di disk khusus, misal `/srv/video-engines/artifacts` | Compose production mengikat `staging/` dan `objects/` di sini |
| `VE_PRODUCTION_NODE_NAME` | `video-engine-primary` | Identitas worker/dispatch production |
| `VE_IMAGE_TAG` | SHA commit 12 karakter yang di-checkout | Tag image yang reproducible |

---

## 3. Siapkan disk artefak dan secret

### Disk artefak

Mount disk khusus sebelum membuat direktori artefak. Jangan inisialisasi storage pada mount point yang tidak terpasang.

```bash
set -a; . ./.env; set +a
findmnt -T "$VE_HOST_ARTIFACTS_DIR" -o SOURCE,TARGET,FSTYPE    # pastikan disk yang benar
sudo install -d -o 10001 -g 10001 -m 0750 \
  "$VE_HOST_ARTIFACTS_DIR/staging" \
  "$VE_HOST_ARTIFACTS_DIR/objects"
```

### Secret

Secret adalah berkas, bukan variabel lingkungan ([Secret Handling](docs/decisions/mvp-secret-handling.md)). Compose memasang tiap berkas di `/run/secrets` hanya ke layanan yang memerlukannya; worker tidak menerima secret database atau Redis.

```bash
sudo make secrets \
  SECRETS_DIR=/etc/video-engines/secrets \
  NODE_NAMES=video-engine-primary \
  SECRETS_MODE= \
  SECRETS_ARGS=--external
```

Perintah ini membangkitkan secret internal (password database dan URL, credential key, Redis ACL, token node) dan meminta secret eksternal: OIDC client secret, token bot Telegram, dan token Cloudflare tunnel. Ia tidak pernah menimpa berkas yang sudah ada dan tidak pernah mencetak nilainya.

> **Cadangkan `ve_credential_key` di luar host.** Tanpa kunci ini semua kredensial yang disimpan di dashboard (API key footage, OAuth Google, token bot Telegram) tidak bisa dibaca.

Jalankan `preflight.py` lagi setelah langkah ini untuk memastikan semua berkas secret terbaca:

```bash
python3 scripts/preflight.py --production --render \
  --secrets-dir /etc/video-engines/secrets --env-file .env
```

---

## 4. Jalankan control plane

```bash
make compose-production-config \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=

make storage-init-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # sekali saja, setelah verifikasi findmnt

make up-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
```

`make up-production` menjalankan PostgreSQL, Redis, `migrate` (menerapkan migrasi), `storage-init` (memeriksa store), `api`, `orchestrator`, `footage`, `worker-gateway`, `dispatch-agent` di bawah `VE_PRODUCTION_NODE_NAME`, dan ingress. Worker echo development tidak aktif secara default.

```bash
make ps-production                              # semua layanan harus healthy
curl -fsS http://127.0.0.1:8000/readyz         # API; dependensi yang gagal disebutkan berdasarkan kode
make smoke-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # harus berakhir SUCCEEDED
```

Ekspor sertifikat root CA ingress ke perangkat yang perlu mengakses dashboard via HTTPS:

```bash
make ingress-ca-production \
  SECRETS_DIR=/etc/video-engines/secrets
```

Layanan dan port yang diperiksa:

| Layanan | Port | Endpoint |
|---|---|---|
| api | 8000 | `/healthz`, `/readyz` |
| orchestrator | 8200 | `/healthz`, `/readyz`, `/metrics` (hanya dari dalam jaringan Compose) |
| worker-gateway | 8100 | `/healthz`, `/readyz` |
| footage | 8210 | `/healthz`, `/readyz` |
| dispatch-agent | 8300 | `/healthz` |
| ingress | 443 | Pakai sertifikat internal; `/metrics` selalu ditolak |

> **Belum dijalankan di host target.** Compose berjalan di CI dan di VPS sementara, bukan di Dell 5070 target. Lihat [MVP Host Bring-up](docs/runbooks/mvp-host-bringup.md) untuk status setiap langkah.

---

## 5. Login dan isi kredensial

Kredensial disimpan di database, diisi sekali di dashboard (**Pengaturan**), write-only, dan dienkripsi dengan `ve_credential_key`.

| Kredensial | Lokasi | Yang diperlukan | Status |
|---|---|---|---|
| Login pemilik | Klien authentik per [Owner Access](docs/runbooks/owner-access.md) | OIDC client dan `sub` pemilik | Berhasil di VPS sementara; jalur LAN dan Cloudflare Access belum diuji |
| Kunci Pexels `footage.pexels_api_key` | Pengaturan | API key Pexels | Belum pernah dijalankan ke Pexels |
| Kunci Pixabay `footage.pixabay_api_key` | Pengaturan | API key Pixabay | Belum pernah dijalankan ke Pixabay |
| Google OAuth lalu **Sambungkan** per tujuan YouTube | Pengaturan, tab Publikasi | Google Cloud project, redirect `<public origin>/api/v1/owner/oauth/callback` | Belum pernah dijalankan ke YouTube |
| Token bot Telegram dan chat ID | Berkas secret + `VE_NOTIFY_TELEGRAM_CHAT_ID`, atau dashboard | Bot dan chat ID | Belum ada pesan terkirim di host nyata |

---

## 6. Tambahkan worker

```bash
make probe-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # buktikan apa yang bisa dilakukan CPU ini

make up-production-media \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # worker FFmpeg: transcode dan QC

make up-production-render \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # worker render + TTS; image ~7,7 GB dengan F5, build pertama lama
```

**Kebijakan suara:** proyek ini **hanya memakai Libra TTS** untuk semua sintesis suara dan tidak pernah memakai Piper, termasuk untuk uji atau cadangan. Bila Libra tidak tersedia, sintesis berhenti dan melaporkan galat. Lihat [runbook narasi](docs/runbooks/narration.md).

Pastikan kapabilitas worker berstatus `validated` di dashboard (Workers) atau lewat:

```bash
curl -fsS -H "Authorization: Bearer <owner-token>" \
  http://127.0.0.1:8000/v1/owner/workers
```

---

## 7. Buka intake untuk editorial

```bash
make submitter-production \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=    # menulis ve_submitter_token

make publish-workflow-production \
  WORKFLOW=production-master \
  SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
```

Berikan `secrets/ve_submitter_token` ke scheduler editorial melalui secret store-nya. Untuk scheduler cloud, tambahkan forwarding nginx dari [Intake Reachable from Outside](docs/decisions/mvp-public-intake.md).

---

## 8. Siapkan backup

Siapkan sebelum production pertama karena artefak hanya ada sekali di antara dua backup.

1. Pasang `restic` dan `rclone` di host, buat `/etc/video-engines/backup.env` (mode 0600) seperti yang dijelaskan di [Backup README](infrastructure/backup/README.md).
2. Buktikan password Restic, lalu:
   ```bash
   make restic-password-production \
     SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
   ```
3. Jalankan `VE_BACKUP_ENV_FILE=/etc/video-engines/backup.env infrastructure/backup/host-test.sh` — harus membuat snapshot, merestorenya, dan memverifikasi setiap artefak yang sudah dipromosikan. Pastikan minimal satu artefak sudah dipromosikan sebelum menjalankan ini.
4. Jadwalkan backup harian (contoh cron ada di Backup README) dan jalankan `verify-restore.sh` terjadwal juga.

> Belum pernah diuji dari tujuan off-site nyata.

---

## 9. Pemantauan

Belum ada stack koleksi yang di-deploy. Yang tersedia sekarang: log JSON dengan correlation ID, `/metrics` pada setiap layanan dari dalam jaringan Compose, notifikasi HOLD via Telegram atau webhook, dan tampilan **Attention** di dashboard.

```bash
make ps-production
make logs-production
set -a; . ./.env; set +a
df -h /var/lib/docker /etc/video-engines "$VE_HOST_ARTIFACTS_DIR"    # peringatan di 80%
```

---

## 10. Upgrade dan rollback

Lihat [Deployment, Upgrade, and Rollback](docs/runbooks/deployment.md). Sebelum upgrade:

1. Jalankan `python3 scripts/preflight.py --production --render`.
2. Ambil backup terverifikasi.
3. `git pull --ff-only`, perbarui `VE_IMAGE_TAG` di `.env` ke SHA commit baru.
4. `make up-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`.

Rollback dengan migrasi baru: restore database dari backup sebelum upgrade, lalu jalankan `make up-production` dengan SHA lama. Rollback belum pernah dilatih di host.

---

## Masalah umum

| Gejala | Penyebab | Jalan keluar |
|---|---|---|
| `make up-production` berhenti di `migrate` | Revisi database dari skema lebih lama | Buat ulang database; lihat [Roadmap](docs/implementation-roadmap.md) |
| `/readyz` 503 `storage.unavailable` | Store belum di-mount atau penanda hilang | Verifikasi `findmnt`; baru jalankan `make storage-init-production` sekali. Jangan inisialisasi mount point yang tidak terpasang |
| Intake menjawab 503 | Belum ada workflow key | Isi di Pengaturan atau `.env` |
| Intake menjawab 401 | Token submitter hilang atau dicabut | Jalankan `make submitter-production` lagi, berikan berkas baru ke editorial |
| Footage gagal `footage.credential_missing` | Kunci provider belum diisi | Isi di Pengaturan |
| `footage.rate_limited` | Kuota provider habis | Tunggu; layanan backoff dan cache 24 jam |
| Render task HOLD `render.renderer_unavailable` | Bundle meminta renderer yang tidak ditawarkan worker | Aktifkan renderer di `VE_RENDER_RENDERERS` dan rebuild |
| Render OOM-killed | Memory limit terlalu rendah | Naikkan `VE_RENDER_MEMORY_LIMIT`; 1500m adalah nilai terkecil yang berhasil menyelesaikan satu scene |
| Tidak ada worker yang mengambil task | `scheduling.no_eligible_worker` | Cek state worker, heartbeat, dan kapabilitas `validated` |
| Google **Sambungkan** ditolak | Request bukan dari public origin | Mulai dari `VE_OWNER_PUBLIC_ORIGIN` dan daftarkan callback di Google Cloud |
| Backup `wrong password or no key found` | Berkas password Restic salah | Lihat Backup README, bagian "The restic password in the dashboard" |
| Notifikasi HOLD tidak sampai ke Telegram | Token atau chat ID hilang | Cek berkas secret dan `VE_NOTIFY_TELEGRAM_CHAT_ID`; pesan tersimpan tertunda sampai diisi |

---

## Checklist penerimaan MVP

MVP dianggap tercapai ketika setiap kotak terisi bukti (output perintah, link run, atau catatan bertanggal). Kotak yang hanya diuji dengan mock tetap terbuka. Bukti dicatat di [Implementation Roadmap](docs/implementation-roadmap.md) dan [release checklist](docs/runbooks/release-checklist.md).

- [ ] `scripts/preflight.py --production --render` tidak ada `FAIL` di host target
- [ ] `make up-production` healthy dan `make smoke-production` berakhir `SUCCEEDED` di host target
- [ ] Pemilik login lewat jalur LAN dan jalur remote
- [ ] Satu permintaan footage nyata (Pexels atau Pixabay) mengembalikan kandidat dengan provenance di host
- [ ] Satu klip stock nyata dijuri, di-bundle sebagai versi 3, dan dirender
- [ ] `make up-production-media` dan `make up-production-render` healthy; worker render mengiklankan `media.render` sebagai `validated`; satu video minimal 5 menit dirender dengan narasi sinkron dan caption
- [ ] Waktu, puncak memori, dan ukuran output tertulis di render README
- [ ] QC lulus; halaman approval menampilkan kredit footage; deskripsi YouTube memuat kredit
- [ ] Satu private upload sampai ke channel YouTube uji; link video dicatat
- [ ] Satu notifikasi HOLD sampai ke Telegram
- [ ] Satu paket berjalan dari scheduler editorial ke video selesai tanpa langkah manual
- [ ] Backup berhasil di-restore dari tujuan off-site dan setiap artefak terverifikasi
- [ ] NAS atau store yang dipilih lulus pemeriksaan kegagalan di host
- [ ] Rollback dilatih
- [ ] Pemilik menyetujui rilis

---

## Langkah berikutnya

- [MVP Host Bring-up](docs/runbooks/mvp-host-bringup.md): runbook lengkap dengan status setiap langkah.
- [Lingkungan Developer](docs/development.md): menjalankan di mesin lokal tanpa disk khusus.
- [Owner Access](docs/runbooks/owner-access.md): setup login pemilik.
- [Narration Runbook](docs/runbooks/narration.md): memilih dan mengonfigurasi mesin TTS.
- [Backup](infrastructure/backup/README.md): prosedur backup dan restore lengkap.
- [AGENTS.md](AGENTS.md): aturan kerja kontributor.
