# Implementation Roadmap

**Status:** Milestone 1 selesai (menunggu merge PR #1); Milestone 2 berikutnya  
**Last reviewed:** 2026-12-01  
**Branch reviewed:** `main` (Milestone 0); Milestone 1 dikerjakan di branch `m1-project-foundation`

Dokumen ini mencatat posisi implementasi berdasarkan isi repositori yang benar-benar diperiksa. Status milestone tidak boleh dinaikkan hanya karena README, TODO, atau rancangan sudah tersedia.

## Ringkasan status

| Milestone | Cakupan | Status |
|---|---|---|
| 0 | Reconnaissance dan rencana implementasi | `DONE` |
| 1 | Fondasi proyek dan developer experience | `DONE` |
| 2 | Database dan kontrak data durable | `NOT_STARTED` |
| 3 | Workflow definition dan instance engine | `NOT_STARTED` |
| 4 | Orchestrator, dispatch durability, dan recovery | `NOT_STARTED` |
| 5 | Worker Gateway dan runtime worker | `NOT_STARTED` |
| 6 | Artifact Storage Manager dan adaptor media | `NOT_STARTED` |
| 7 | Dashboard, QC, approval, dan publishing handoff | `NOT_STARTED` |
| 8 | Validasi end-to-end dan rilis MVP | `NOT_STARTED` |

Status ini adalah snapshot, bukan perkiraan persentase penyelesaian.

## Hasil reconnaissance

Pemeriksaan dilakukan terhadap root repository, panduan implementasi, instruksi agen, TODO, README komponen, dokumen arsitektur, dan decision records yang diterima.

### Yang sudah tersedia

- Prinsip arsitektur modular monolith dan pemisahan Control Plane/Execution Plane.
- Keputusan MVP untuk PostgreSQL, Dramatiq + Redis, NAS, SSD lokal, dan backup off-site.
- Kebijakan worker runtime, kapabilitas, resource admission, scheduling, retry, timeout, cancellation, heartbeat, dan progress.
- Definisi workflow DAG, versi immutable, pinning instance, migrasi N-2, rollback, projection recovery, dan retensi versi terpublikasi tanpa batas waktu.
- Batas integrasi editorial dengan `udienz/video-editorial`.
- Model identitas single-owner berbasis authentik OIDC, dengan Cloudflare Access Free sebagai gerbang tambahan untuk akses remote.
- `IMPLEMENTATION_GUIDE.md` yang mengatur milestone, praktik engineering, acceptance test, dan change control.
- Dokumentasi pengantar: Getting Started, komponen, workflow, input/output, dan arsitektur.

### Yang belum dapat dibuktikan tersedia

Pada tree yang diperiksa, direktori aplikasi/layanan/worker/package/infrastruktur masih berupa kerangka dokumentasi. Belum ditemukan implementasi runnable yang dapat diverifikasi untuk:

- Manifest dependensi dan definisi workspace/build.
- Kode aplikasi dashboard, API, Orchestrator, Node Manager, dan Worker Gateway.
- Skema/kontrak mesin yang dapat divalidasi dan database migrations.
- Docker Compose deployment yang dapat dijalankan.
- Worker executable dan adaptor media.
- Automated test suite dan CI workflow.
- Runbook operasional yang dapat dieksekusi.

Daftar ini berarti belum ditemukan bukti pada pemeriksaan repositori, bukan klaim bahwa tidak ada rencana atau pekerjaan lokal di luar branch yang diperiksa.

> Pembaruan Milestone 1: manifest dependensi, kerangka API/Orchestrator/Worker Gateway, Compose dev, tes otomatis, dan CI sekarang tersedia. Daftar di atas tetap berlaku untuk logika domain, migrasi database, worker, adaptor media, dashboard, dan runbook.

## Rencana per milestone

### Milestone 0 — Repository reconnaissance and execution plan

**Tujuan:** mengetahui kondisi awal, menjaga keputusan yang sudah diterima, dan mengunci urutan kerja.

Pekerjaan:
- [x] Memeriksa struktur root dan direktori utama.
- [x] Membaca Implementation Guide, AGENTS, TODO, serta decision records inti.
- [x] Memisahkan materi editorial dan tanggung jawab engine.
- [x] Menyusun dokumentasi onboarding dan peta komponen.
- [x] Mencatat status implementasi secara eksplisit.
- [x] Memeriksa seluruh file, manifest, CI, dan tes yang mungkin ada di subdirektori secara sistematis sebelum memilih stack implementasi. Hasil: 56 file, tidak ada kode, manifest, CI, atau tes (2026-12-01).
- [x] Mengidentifikasi konflik keputusan yang belum terselesaikan dan meminta keputusan pemilik bila diperlukan. Konflik Dramatiq versus larangan Redis untuk worker diselesaikan lewat [MVP Dispatch Agent](decisions/mvp-dispatch-agent.md); teks retensi lama di `mvp-task-dependency-workflow.md` diberi catatan superseded (2026-12-01).
- [x] Menetapkan rencana file-level untuk Milestone 1 berdasarkan konvensi yang benar-benar ada. Stack disetujui di [MVP Implementation Stack](decisions/mvp-implementation-stack.md) (2026-12-01).

**Exit criteria:** inventaris kode dan tooling lengkap, tidak ada konflik arsitektur tersembunyi, dan rencana Milestone 1 disetujui.

### Milestone 1 — Project foundation and developer experience

Branch `m1-project-foundation`, satu PR draft. Panduan pemakaian: [Lingkungan Developer](development.md).

- [x] Workspace uv (`pyproject.toml`, `uv.lock`) dengan paket `ve-shared`, `ve-api`, `ve-orchestrator`, `ve-worker-gateway`.
- [x] Formatting dan lint (ruff), pemeriksaan tipe (mypy strict), test runner (pytest), perintah developer (`Makefile`).
- [x] Konfigurasi `VE_*` divalidasi saat start; galat menyebut nama variabel tanpa nilainya; placeholder `change-me` ditolak di `prod`.
- [x] Logging JSON terstruktur dengan correlation ID (request, workflow, task, attempt, worker, artifact) dan redaksi kunci rahasia.
- [x] Format galat API yang stabil dan kode alasan yang dapat dibaca mesin.
- [x] `/healthz` (proses hidup) dan `/readyz` (dependensi menjawab dalam batas waktu) di setiap layanan.
- [x] `config/.env.example` berisi placeholder saja.
- [x] Topologi Compose dev: PostgreSQL, Redis, API, Orchestrator, Worker Gateway. Worker dev ditunda ke Milestone 5 karena kontrak worker dan dispatch agent belum ada.
- [x] CI: lint, tipe, tes unit, tes integrasi dengan PostgreSQL dan Redis, build image, boot Compose.
- [x] CI hijau di GitHub untuk PR Milestone 1: [run 46549788078](https://github.com/udienz/video-engines/actions/runs/46549788078) pada commit `24edc23`. Job `lint, types, tests`: ruff bersih, mypy 18 file tanpa masalah, 23 tes unit dan 3 tes integrasi lulus. Job `build images and boot dev topology`: image dibangun dari Dockerfile asli, kelima layanan healthy, `/readyz` lolos.
- [ ] PR Milestone 1 direview dan di-merge.

Bukti lokal (2026-12-01, sesi cloud):

- `make lint`, `make typecheck` (18 file sumber, tanpa masalah), `make test` (23 lulus).
- `make test-integration` dengan `VE_REQUIRE_INTEGRATION=1`: 3 lulus terhadap PostgreSQL 16.15 dan Redis 7.0 lokal, lalu 3 lulus lagi terhadap PostgreSQL 16.16 dan Redis 7.4.12 dari Compose.
- Compose: `up --wait` membuat kelima layanan healthy dalam 12 detik; `/readyz` API, Gateway, dan Orchestrator 200; Redis dihentikan membuat Orchestrator 503, Redis dinyalakan kembali membuatnya 200; container berjalan sebagai uid 10001.
- Image dibangun dari salinan Dockerfile yang ditambah CA proxy sesi dan base image dari `mirror.gcr.io`, karena sesi cloud memakai proxy TLS dan Docker Hub membalas 429. Build dengan Dockerfile asli dibuktikan oleh job `compose` di CI.
- Tanpa `VE_DATABASE_URL`, layanan keluar dengan kode 2 dan log JSON yang menyebut nama variabel.

Belum termasuk: pemeriksaan migrasi database di CI (mulai Milestone 2), pengecekan "migrasi terkini" di `/readyz` (Milestone 2).

**Exit criteria:** developer baru dapat menjalankan dependensi, pemeriksaan, dan layanan minimum mengikuti dokumentasi tanpa secret produksi.

### Milestone 2 — Database and durable contracts

- Implementasikan migration PostgreSQL dan constraint untuk workflow, task, attempt/lease, worker, outbox, artifact metadata, approval, audit, serta cache normalisasi.
- Tetapkan kontrak API, pesan, workflow, task, dan artefak yang berversi.
- Implementasikan registry migrasi workflow N-2.
- Uji integritas payload kanonis, determinisme, idempotensi, dan full migration chain.

**Exit criteria:** database bersih dapat dibangun dari migration; constraint dan tes kontrak/migrasi lulus.

### Milestone 3 — Workflow definition and instance engine

- Draft CRUD dengan optimistic concurrency.
- Strict validation, immutable publish, dan aktivasi atomik.
- JSONB kanonis, proyeksi node/edge, checksum, cache normalisasi, dan projection rebuild.
- Rollback dengan audit.
- Materialisasi DAG statis, all-of dependency, graph limit, dan instance version pinning.

**Exit criteria:** invariant lifecycle dibuktikan oleh unit dan PostgreSQL integration tests.

### Milestone 4 — Orchestrator, dispatch durability, and recovery

- Satu state machine task yang otoritatif.
- Dependency readiness, prioritas/aging, eligibility worker, dan resource admission.
- Dispatch-intent/outbox yang tahan crash.
- Lease, heartbeat, fencing, retry terbatas, timeout, cancellation, HOLD, dan reconciliation.

**Exit criteria:** tes race, duplicate delivery, broker outage, worker loss, stale result, cancellation, dan recovery lulus.

### Milestone 5 — Worker Gateway and worker runtime

- Autentikasi worker dan registrasi kapabilitas.
- Claim, lease renewal, heartbeat, progress, cancellation, dan result reporting.
- Runtime container default dan device passthrough terbatas untuk worker iGPU.
- Worker contoh dengan kontrak input/output yang dapat diuji.

**Exit criteria:** worker dapat menjalankan task melalui gateway tanpa akses langsung ke PostgreSQL/Redis; duplicate dan stale execution aman.

### Milestone 6 — Artifact Storage Manager and media adapters

- Provider-neutral artifact ID dan object key.
- NAS durable storage, local SSD staging, checksum, validation, dan promotion.
- Adaptor media bertahap, dimulai dari satu vertical slice yang terukur.
- Backup off-site dan uji restore.

**Exit criteria:** artefak dapat dibuat, divalidasi, dipromosikan, dibaca lintas-node, dan dipulihkan sesuai prosedur.

### Milestone 7 — Dashboard, QC, approval, and publishing handoff

- Dashboard membaca API sebagai sumber status.
- Monitoring job/task/node/worker dan artifact review.
- QC report yang tertaut pada artefak dan versi pemeriksa.
- Approval produksi oleh pemilik.
- Publishing adapter yang hanya berjalan setelah approval.

**Exit criteria:** seluruh tindakan UI melewati API dan gerbang approval tidak dapat dilewati oleh worker atau dashboard.

### Milestone 8 — End-to-end validation and MVP release

- Uji alur penuh dari intake sampai hasil publikasi.
- Uji keamanan akses LAN/remote dan secret handling.
- Uji backup/restore, NAS outage, Redis outage, worker loss, dan recovery.
- Uji beban dan benchmark resource/timeout.
- Lengkapi runbook, release notes, known limitations, dan rollback deployment.

**Exit criteria:** acceptance test wajib lulus, prosedur operasi teruji, dan bukti kesiapan rilis disetujui pemilik.

## Nilai default yang belum dikonfirmasi

Sesuai keputusan D8 di [MVP Implementation Stack](decisions/mvp-implementation-stack.md). Semua nilai lewat konfigurasi.

| Nilai | Default | Dipakai sejak |
|---|---|---|
| Batas waktu tiap pemeriksaan readiness (`VE_DEPENDENCY_TIMEOUT_SECONDS`) | 2 detik | Milestone 1 |
| Port layanan | API 8000, Worker Gateway 8100, Orchestrator 8200 | Milestone 1 |

## Keputusan yang masih terbuka

| # | Topik | Dibutuhkan sebelum |
|---|---|---|
| D9a | Manajemen secret di deployment (file env, Docker secrets, atau lainnya) | deployment pertama di luar dev |
| D9b | Ingress LAN dan TLS internal (reverse proxy) | deployment pertama di luar dev |
| D9c | Tumpukan observabilitas (metrik, log, alert) | Milestone 4 |
| D9d | Saluran notifikasi HOLD | Milestone 4 |
| D10 | Inventaris hardware: node, NAS, generasi iGPU | Milestone 5 |
| — | Batas editorial dan kontrak intake ([Editorial Integration Boundary](architecture/editorial-integration-boundary.md) masih Proposed) | intake dari Video Editorial |
| — | Parameter yang ditunda di decision record (lease, heartbeat, retry, prioritas, aging, timeout, bobot skor, protokol NAS) | milestone yang memakainya |

## Aturan perubahan status

- `NOT_STARTED`: pekerjaan belum dimulai.
- `IN_PROGRESS`: ada perubahan nyata yang sedang dikerjakan.
- `BLOCKED`: menunggu keputusan, dependensi, atau akses yang jelas.
- `DONE`: seluruh exit criteria milestone terpenuhi dengan bukti kode, tes, konfigurasi, dan dokumentasi.

Jangan menggunakan persentase progres tanpa dasar pengukuran. Setiap perubahan status harus menyebut commit, tes, atau bukti yang relevan.

## Sumber rujukan

- [Implementation Guide](../IMPLEMENTATION_GUIDE.md)
- [Getting Started](getting-started.md)
- [Arsitektur](architecture.md)
- [Decision records](decisions/README.md)
