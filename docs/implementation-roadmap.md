# Implementation Roadmap

**Status:** Milestone 0 — reconnaissance and execution plan (in progress)  
**Last reviewed:** 2026-12-01  
**Branch reviewed:** `main`

Dokumen ini mencatat posisi implementasi berdasarkan isi repositori yang benar-benar diperiksa. Status milestone tidak boleh dinaikkan hanya karena README, TODO, atau rancangan sudah tersedia.

## Ringkasan status

| Milestone | Cakupan | Status |
|---|---|---|
| 0 | Reconnaissance dan rencana implementasi | `IN_PROGRESS` |
| 1 | Fondasi proyek dan developer experience | `NOT_STARTED` |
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

## Rencana per milestone

### Milestone 0 — Repository reconnaissance and execution plan

**Tujuan:** mengetahui kondisi awal, menjaga keputusan yang sudah diterima, dan mengunci urutan kerja.

Pekerjaan:
- [x] Memeriksa struktur root dan direktori utama.
- [x] Membaca Implementation Guide, AGENTS, TODO, serta decision records inti.
- [x] Memisahkan materi editorial dan tanggung jawab engine.
- [x] Menyusun dokumentasi onboarding dan peta komponen.
- [x] Mencatat status implementasi secara eksplisit.
- [ ] Memeriksa seluruh file, manifest, CI, dan tes yang mungkin ada di subdirektori secara sistematis sebelum memilih stack implementasi.
- [ ] Mengidentifikasi konflik keputusan yang belum terselesaikan dan meminta keputusan pemilik bila diperlukan.
- [ ] Menetapkan rencana file-level untuk Milestone 1 berdasarkan konvensi yang benar-benar ada.

**Exit criteria:** inventaris kode dan tooling lengkap, tidak ada konflik arsitektur tersembunyi, dan rencana Milestone 1 disetujui.

### Milestone 1 — Project foundation and developer experience

- Tentukan stack hanya berdasarkan konvensi yang ada atau keputusan pemilik jika pilihan berdampak besar belum ditetapkan.
- Siapkan formatting, lint, type/static checks, test runner, konfigurasi, structured logging, dan perintah developer.
- Sediakan contoh konfigurasi tanpa secret dan validasi konfigurasi saat startup.
- Siapkan Compose development topology untuk PostgreSQL, Redis, API/Orchestrator, Worker Gateway, dan satu worker pengembangan bila sesuai.
- Sediakan health/readiness check yang memeriksa dependensi.
- Siapkan CI untuk lint, static checks, unit tests, migration checks, dan build.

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
