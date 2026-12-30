# Implementation Roadmap

**Status:** Milestone 0 sampai 4 selesai. Milestone 5 sampai 7, 9 sampai 12, 3D scenes, dan Studio visual styles tidak punya issue terbuka dan milestone-nya ditutup di GitHub pada 23 Desember 2026; penutupan itu bukan bukti host. Milestone 8 berjalan  
**Last reviewed:** 2026-12-23
**Branch reviewed:** `main`

## TikTok via Zernio (Z0-Z7, 2026-12-30)

Z0 audit, Z1 contract and fixtures, Z2 persistence and native shutdown, Z3 adapter and streaming upload, Z3.1 profile and binding routes, Z3.2 OAuth connect/callback, Z4 publication preview/snapshot/approval, Z4.1/Z5 orchestrator pass and failure coverage, Z5.1/Z6 Studio settings and review, Z6.1 connect UI, and Z7 integration were accepted on separate branches. Z7 joins the accepted commits on `ve-zernio/z7-a1`, registers the profile and OAuth routers in `services/api/src/ve_api/app.py`, regenerates the dashboard OpenAPI schema, and adds rerunnable integration proofs.

Evidence is development-only: tests run against local fake Zernio HTTP transports, an isolated PostgreSQL database, and fake YouTube/Instagram adapters, with no live Zernio, TikTok, or media upload. Zernio TikTok sending follows the global publishing gate once a destination is bound and connected (no separate flag); native TikTok stays `DISABLED_BY_OWNER`. Migration `0046_zernio_provider` adds the Zernio tables and provider triggers. Frozen contract v1 and fixtures are unchanged. Issue and draft PR for Z7 hold the test matrix and exact commands.

## Studio I03 dan I04 (di PROD sejak 23 Desember 2026)

Kalender [#544](https://github.com/udienz/video-engines/pull/544) dan
[memori editorial #546](https://github.com/udienz/video-engines/issues/546) tetap memakai skema
`0036`. Pada 21 Desember 2026, API PREPROD terisolasi menampilkan kalender, meneruskan keputusan
penolakan ke discovery berikutnya, menerima sudut baru, dan mengantrekan ulang judul duplikat
lintas jadwal. Uji memakai hasil runner sintetis tanpa publikasi. Rilis mencakup API, dashboard
dan bundle runner dengan prompt discovery baru. Lihat [kontrak memori](architecture/studio.md#i04-editorial-memory-for-discovery).

## Wave J: AI, skill dan aset produksi

[Kontrak #553](https://github.com/udienz/video-engines/issues/553) berlaku setelah #549 (CLI tiruan) dan #554 (pemakaian ulang setelah penulisan). Kandidat I03/I04 `46e6b45` tidak menunggu J.

1. J-A: satu konfigurasi chat untuk Studio, akuisisi dan perbaikan skill. Satu endpoint cukup. Simpan urutan cadangan opsional dan pisahkan kemampuan gambar Databyte/Appverse.
2. J-B: analisis impor, selesaikan dependensi tepercaya, perbaiki secara deterministik sebelum meminta bantuan model, lalu uji dan aktifkan versi siap pakai secara atomik. Pertahankan versi sehat bila pembaruan gagal.
3. J-C: cari aset yang kompatibel dan berizin di Visual Asset Studio sebelum membuat atau mengunduh. Pertahankan pilihan eksplisit, geometri prosedural #542, WAV Libra dan perlindungan Video final #551. Jangan aktifkan gerbang tunggu. Prioritas sumber: Poly Haven, ambientCG, paket Kenney dan KayKit, kemudian Smithsonian Open Access dan sumber sains NASA. Periksa hak media per aset, simpan dependensi di RustFS dan render tanpa unduhan.

J-A sudah masuk lewat [#555](https://github.com/udienz/video-engines/pull/555). Di PREPROD terisolasi, dua skill adaptasi aktif setelah impor. OpenCode dan worker menghasilkan MP4 dengan QC 9/9 untuk T01 (manual, `story-run@1`), T04 (jadwal, `compose@1` berlapis) dan T06 (geometri prosedural). Migrasi JC06 dari mount baca-saja menghasilkan 33 model draf. Pengulangan memakai ulang seluruhnya; status draf bukan persetujuan hak. T02 memakai komposisi 2D baru (`46dee872`), T03 memakai `story-run-2.5d@1` (`5dbe4244`). T05 (`5cf4dfdd`) menampilkan gerbang Quaternius utuh setelah koreksi skala. Render ulang memakai GLB `646c4a31` dan WAV `de89cf0f` tanpa sintesis baru. T06 (`84ccca3e`) menampilkan kipas prosedural bergerak. Keempat MP4 ini lulus QC 9/9. T04 mendahului pembatasan skill 3D. Uji kontrak Scheduler menolak pasangan 2D yang salah dan meneruskan Full 3D ke develop. Dalam salinan terisolasi, OpenCode memperbaiki komposisi kipas dan menyelesaikan QA terjemahan hingga paket. Dua Video membaca objek yang sama dari RustFS setelah restart, baik untuk KayKit maupun untuk model Smithsonian `nmnhvz_7251582` yang cocok dengan media Voyager CC0. Status penerimaan terintegrasi ada di #553. Tidak ada publikasi atau perubahan PROD tanpa izin. Wave K tetap terpisah.

## Wave K: bukti produksi dan regenerasi selektif (di PROD sejak 23 Desember 2026)

- K01 ([#552](https://github.com/udienz/video-engines/issues/552), [#557](https://github.com/udienz/video-engines/pull/557)): waktu, percobaan, pemulihan, model, token dan biaya per Video, tanpa migrasi. CI hijau pada `c80b960`; uji browser EN/ID desktop dan mobile memakai respons API dari tes, bukan PREPROD. Nama engine di ledger baru tercatat setelah bundle runner baru dipasang. Lihat [kontrak](architecture/studio.md#k01-production-evidence-per-video).
- K02 ([#551](https://github.com/udienz/video-engines/pull/551), [#558](https://github.com/udienz/video-engines/pull/558)): Video final terlindungi; regenerasi satu scene tidak menyentuh aset scene lain, dan perubahan gambar memakai ulang narasi yang sama dengan QC lulus. Suara dan Remotion pada tes adalah tiruan.
- Belum dikerjakan: render multi-scene dengan Libra dan renderer asli di PREPROD (menunggu stack Wave J). Mengubah teks satu scene masih menyuarakan ulang semua scene karena `audio.narration` satu artefak per naskah.

## Rilis produksi terpasang

| Tanggal | Kode | Skema | Runner | Isi |
|---|---|---|---|---|
| 2026-12-23 | `b448a5a` (ingress `ddba248`) | `0038` | `vis-b448a5a` | Kebutuhan visual selalu dibuat, QC potret, label 3D |
| 2026-12-23 | `1081fec` | `0037` | `ml-85f85d9` | Tampilan tabel tersimpan (`owner_view`) dan rangkaian perbaikan UI/UX |
| 2026-12-21 | `30bc4a6` | `0036` | `g14-64f115f` | I02: profil editorial |
| 2026-12-21 | `64f115f` | `0035` | `g14-64f115f` | I01: jadwal Studio dengan konfigurasi editorial dan arsip; APO-05: preferensi notifikasi dan digest produksi |

Bukti rilis dan rollback tiap baris disimpan di workspace operasional privat (`claude-project`,
`project/video-engines/HANDOFF.md`).

Dokumen ini mencatat posisi implementasi berdasarkan isi repositori yang benar-benar diperiksa. Status milestone tidak boleh dinaikkan hanya karena README, TODO, atau rancangan sudah tersedia.

## Ringkasan status

Kolom status mengikuti [aturan perubahan status](#aturan-perubahan-status): `DONE` butuh bukti untuk seluruh exit criteria. Milestone yang ditutup di GitHub tanpa bukti lengkap tetap `IN_PROGRESS`.

| Milestone | Cakupan | Status | Tugas di GitHub |
|---|---|---|---|
| 0 | Reconnaissance dan rencana implementasi | `DONE` | [M0](https://github.com/udienz/video-engines/milestone/1) |
| 1 | Fondasi proyek dan developer experience | `DONE` | [M1](https://github.com/udienz/video-engines/milestone/2) |
| 2 | Database dan kontrak data durable | `DONE` | [M2](https://github.com/udienz/video-engines/milestone/3) |
| 3 | Workflow definition dan instance engine | `DONE` | [M3](https://github.com/udienz/video-engines/milestone/4) |
| 4 | Orchestrator, dispatch durability, dan recovery | `DONE` | [M4](https://github.com/udienz/video-engines/milestone/5) |
| 5 | Worker Gateway dan runtime worker | `DONE` | [M5](https://github.com/udienz/video-engines/milestone/6) |
| 6 | Artifact Storage Manager dan adaptor media | `IN_PROGRESS` | [M6](https://github.com/udienz/video-engines/milestone/7), ditutup 2026-12-23 |
| 7 | Dashboard, QC, approval, dan publishing handoff | `IN_PROGRESS` | [M7](https://github.com/udienz/video-engines/milestone/8), ditutup 2026-12-23 |
| 8 | Validasi end-to-end dan rilis MVP | `IN_PROGRESS` | [M8](https://github.com/udienz/video-engines/milestone/9) |
| 9 | Produksi tanpa langkah manual | `IN_PROGRESS` | [M9](https://github.com/udienz/video-engines/milestone/10), ditutup 2026-12-23 |
| 10 | Layanan footage untuk editorial | `IN_PROGRESS` | [M10](https://github.com/udienz/video-engines/milestone/11), ditutup 2026-12-23 |
| 11 | Editorial mengikuti status produksi | `IN_PROGRESS` | [M11](https://github.com/udienz/video-engines/milestone/12), ditutup 2026-12-23 |

Status ini adalah snapshot, bukan perkiraan persentase penyelesaian.

## Pelacakan pekerjaan

- Roadmap: [GitHub milestones](https://github.com/udienz/video-engines/milestones), satu milestone per baris tabel di atas.
- Tugas: issue di dalam milestone, dengan label `area:*` sebagai kategori. Pekerjaan yang selesai ditutup dengan checklist dan waktu selesai (UTC).
- Keputusan pemilik yang masih terbuka: [issue berlabel `decision-needed`](https://github.com/udienz/video-engines/issues?q=is%3Aissue+is%3Aopen+label%3Adecision-needed).
- Dokumen ini menyimpan status milestone dan buktinya. Daftar tugas rinci hanya ada di GitHub, supaya tidak ada dua daftar yang bisa berbeda.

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

### Milestone 0: Repository reconnaissance and execution plan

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

### Milestone 1: Project foundation and developer experience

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
- [x] PR #1 di-merge sebagai `ec5fed7` (2026-12-01 01:03 UTC). Rincian per kategori dengan waktu selesai: issue #3 sampai #11.

Bukti lokal (2026-12-01, sesi cloud):

- `make lint`, `make typecheck` (18 file sumber, tanpa masalah), `make test` (23 lulus).
- `make test-integration` dengan `VE_REQUIRE_INTEGRATION=1`: 3 lulus terhadap PostgreSQL 16.15 dan Redis 7.0 lokal, lalu 3 lulus lagi terhadap PostgreSQL 16.16 dan Redis 7.4.12 dari Compose.
- Compose: `up --wait` membuat kelima layanan healthy dalam 12 detik; `/readyz` API, Gateway, dan Orchestrator 200; Redis dihentikan membuat Orchestrator 503, Redis dinyalakan kembali membuatnya 200; container berjalan sebagai uid 10001.
- Image dibangun dari salinan Dockerfile yang ditambah CA proxy sesi dan base image dari `mirror.gcr.io`, karena sesi cloud memakai proxy TLS dan Docker Hub membalas 429. Build dengan Dockerfile asli dibuktikan oleh job `compose` di CI.
- Tanpa `VE_DATABASE_URL`, layanan keluar dengan kode 2 dan log JSON yang menyebut nama variabel.

Belum termasuk: pemeriksaan migrasi database di CI (mulai Milestone 2), pengecekan "migrasi terkini" di `/readyz` (Milestone 2).

**Exit criteria:** developer baru dapat menjalankan dependensi, pemeriksaan, dan layanan minimum mengikuti dokumentasi tanpa secret produksi.

### Milestone 2: Database and durable contracts

Tugas dan kategorinya: [M2 di GitHub](https://github.com/udienz/video-engines/milestone/3). Desain tabel: [Data Model](architecture/data-model.md).

Yang dikerjakan (issue #13 sampai #18):

- Paket `ve-persistence`: 18 tabel di `schema.py`, migrasi `0001` (termasuk tiga foreign key yang membentuk siklus) dan trigger untuk versi immutable, audit append-only, proyeksi dan cache yang tidak boleh diedit, serta pinning instance.
- Perintah `python -m ve_persistence.migrate` dan target `make db-*`; layanan `migrate` di Compose; langkah CI yang membangun database dari nol lalu menjalankan `migrate check`.
- Paket `ve-contracts`: JSON Schema 2020-12 untuk `workflow-definition`, `dispatch-message`, dan `artifact-ref` versi 1, model Pydantic yang ketat, JSON kanonis dan SHA-256.
- Rantai upgrade definisi N-2 di `ve_orchestrator.definitions.upgrade`. Hanya skema v1 yang ada, jadi registry produksi belum punya langkah; mesinnya diuji dengan registry sintetis v1 ke v3.
- `/readyz` ketiga layanan memeriksa versi skema (`dependency.schema_missing`, `dependency.schema_outdated`, `dependency.schema_unknown_revision`).

Bukti lokal (2026-12-01, sesi cloud):

- CI hijau di PR #60: [run 46555014843](https://github.com/udienz/video-engines/actions/runs/46555014843) pada commit `149c2ba`. Job `lint, types, tests`: ruff bersih, mypy 32 file tanpa masalah, `docs-check` lolos, 89 tes unit dan kontrak lolos, `migrate upgrade` membangun `0001` di database kosong lalu `migrate check` tidak menemukan selisih, 19 tes integrasi lolos. Job `build images and boot dev topology`: image dari Dockerfile asli, `migrate` lalu layanan sehat.
- `make lint`, `make typecheck` (32 file sumber tanpa masalah), `make docs-check` lolos.
- `make test`: 89 lolos (34 fixture kontrak dengan putusan yang sama dari JSON Schema dan Pydantic, 16 tes rantai upgrade).
- `make test-integration` dengan `VE_REQUIRE_INTEGRATION=1`: 19 lolos terhadap PostgreSQL 16.15 dan Redis 7.0, termasuk 16 tes skema yang masing-masing memakai database baru (trigger, foreign key komposit, check constraint, readiness skema).
- `migrate upgrade` pada database kosong lalu `migrate check`: tanpa selisih.
- Compose: `migrate` menjalankan `0001` dan keluar dengan kode 0; ketiga layanan siap dalam 14 detik; `alembic_version` disembunyikan membuat `/readyz` API 503 `dependency.schema_missing`, dipulihkan membuatnya 200.
- Wheel `ve-persistence` dan `ve-contracts` memuat file migrasi dan JSON Schema.


**Exit criteria:** database bersih dapat dibangun dari migration; constraint dan tes kontrak/migrasi lulus.

### Milestone 3: Workflow definition and instance engine

Tugas dan kategorinya: [M3 di GitHub](https://github.com/udienz/video-engines/milestone/4). Cara kerja mesinnya: [Workflow Engine](architecture/workflow-engine.md).

Kami memutuskan (2026-12-01) M3 dibangun sebagai lapisan layanan Python tanpa endpoint HTTP, karena tidak boleh ada endpoint tanpa autentikasi dan login pemilik baru datang di issue #44. API HTTP dan OpenAPI pindah ke issue #62 (M7).

Yang dikerjakan (issue #19 sampai #26):

- Draft dengan revisi untuk optimistic concurrency; validasi ketat yang mengembalikan semua masalah dengan kode stabil dan path field.
- Publish dan aktivasi atomik: versi, proyeksi, cache normalisasi, pointer aktif, dan event audit dalam satu transaksi; publish yang gagal tidak menulis apa pun.
- Deteksi drift proyeksi dan rebuild di bawah kunci versi; migrasi `0002` membuat foreign key task ke node `DEFERRABLE` agar rebuild tidak terhalang instance yang sudah ada.
- Rollback dengan pemeriksaan kelayakan (checksum, rantai skema, validasi ketat, tipe task, proyeksi) dan audit.
- Materialisasi instance DAG statis yang terpaku pada versi, skema ternormalisasi, dan fingerprint rantai; status workflow diturunkan dari status task.
- Kontrak internal sementara `production-request` v1 dan tipe task `test.echo` yang hanya untuk tes.

Bukti lokal (2026-12-01, sesi cloud):

- CI hijau di PR #63: [run 46556922885](https://github.com/udienz/video-engines/actions/runs/46556922885) pada commit `9108930`. Job `lint, types, tests`: ruff bersih, mypy 40 file tanpa masalah, `docs-check` lolos, 110 tes unit dan kontrak lolos, migrasi `0001` dan `0002` dari database kosong lalu `migrate check` tanpa selisih, 49 tes integrasi lolos. Job `build images and boot dev topology` sukses.
- `make lint`, `make typecheck` (40 file sumber tanpa masalah), `make docs-check` lolos.
- `make test`: 110 lolos (12 tes validator, satu per kode galat; 50 tes kontrak).
- `make test-integration` dengan `VE_REQUIRE_INTEGRATION=1`: 49 lolos terhadap PostgreSQL 16.15 dan Redis 7.0, termasuk 25 tes mesin workflow dan 5 tes konkurensi.
- Uji mutasi: tanpa kunci baris bersama di `create_instance`, tes race rollback gagal karena instance terpaku ke versi yang salah; dengan kunci, lolos.
- `migrate upgrade` sampai `0002` lalu `migrate check`: tanpa selisih.


**Exit criteria:** invariant lifecycle dibuktikan oleh unit dan PostgreSQL integration tests.

### Milestone 4: Orchestrator, dispatch durability, and recovery

Tugas dan kategorinya: [M4 di GitHub](https://github.com/udienz/video-engines/milestone/5). Cara kerjanya: [Task Execution](architecture/task-execution.md).

Yang dikerjakan (issue #27 sampai #32, #69, #70):

- State machine task tunggal (`transition_task`) dengan tabel transisi, audit di setiap transisi, evaluasi dependensi saat task sukses, dan status workflow turunan.
- Operasi worker dengan fencing: claim, start, heartbeat, progres, hasil dengan artefak yang harus `PROMOTED`, gagal, dan konfirmasi batal. Generasi basi ditolak.
- Kebijakan kegagalan: retry transien dengan backoff terbatas, lainnya ke HOLD. Timeout memakai protokol batal dan berakhir di HOLD. Pembatalan task dan workflow, termasuk balapan selesai versus batal.
- Penjadwal: prioritas dengan aging terbatas, syarat keras per worker, peringkat hanya di antara yang lolos, alasan penempatan tersimpan di attempt.
- Outbox dalam transaksi yang sama dengan dispatch, relay ke Dramatiq (Redis), rekonsiliasi dari PostgreSQL, dan perbaikan otomatis drift proyeksi.
- Notifikasi HOLD (tabel, webhook, Telegram) dan `/metrics` di setiap layanan. Orchestrator menjalankan penjadwal di dalam prosesnya.
- Migrasi `0003` (tabel `notification`).

Kekurangan M3 yang ditutup di sini: evaluasi dependensi (membuka task berikutnya setelah predecessor sukses) dan pembatalan workflow ke semua task.

Bukti CI: [run 46572242632](https://github.com/udienz/video-engines/actions/runs/46572242632) pada commit `0a48452`, kedua job sukses. `lint, types, tests`: ruff bersih, mypy 53 file tanpa masalah, `docs-check` lolos, 280 tes unit dan kontrak lolos, migrasi `0001` sampai `0003` dari database kosong lalu `migrate check` tanpa selisih, 99 tes integrasi lolos. `build images and boot dev topology`: image dari Dockerfile asli, kelima layanan sehat.

Bukti lokal (2026-12-01, sesi cloud):

- `make lint`, `make typecheck` (53 file sumber tanpa masalah), `make docs-check` lolos.
- Tes: unit dan kontrak 280 lolos, integrasi 99 lolos terhadap PostgreSQL 16.15 dan Redis 7.0. Termasuk 26 tes alur eksekusi, 10 tes ketahanan, 8 tes notifikasi, dan tabel 150 pasangan state dan event.
- Injeksi kegagalan: broker mati, pesan hilang bersama data broker (dispatch ulang dari PostgreSQL), Orchestrator berhenti di antara langkah, pesan ganda, terlambat, dan terbalik urutan. Redis diuji lewat Dramatiq sungguhan: pesan terbaca kembali sebagai kontrak `dispatch-message`.
- Uji mutasi: tanpa pemeriksaan token generasi, tes lama tetap hijau, jadi saya menambah tes token salah pada attempt yang hidup; dengan mutasi yang sama tes itu gagal. Menulis status task di luar `transitions.py` membuat tes pemindai gagal.
- Compose: migrasi `0001` sampai `0003` berjalan; di dalam container Orchestrator, task yang baru dibuat didispatch penjadwal dalam 1,5 detik, pesannya ada di antrean Redis, `/metrics` benar, tanpa galat.

Default yang ditambahkan M4 dan belum dikonfirmasi: lihat [MVP Execution Defaults](decisions/mvp-execution-defaults.md#added-in-milestone-4).

Belum termasuk (Milestone 5): Worker Gateway (HTTP, autentikasi worker, registrasi dan telemetri worker), dispatch agent, pemetaan `allow_cpu_fallback` ke kapabilitas CPU, dan skema telemetri yang diformalkan sebagai kontrak.

**Exit criteria:** tes race, duplicate delivery, broker outage, worker loss, stale result, cancellation, dan recovery lulus.

### Milestone 5: Worker Gateway and worker runtime

Tugas dan kategorinya: [M5 di GitHub](https://github.com/udienz/video-engines/milestone/6). Cara kerjanya: [Worker Gateway](architecture/worker-gateway.md), [Dispatch Agent](architecture/dispatch-agent.md), [Worker Conformance](architecture/worker-conformance.md), [Worker Hardware Profile](architecture/worker-hardware-profile.md), [HTTPS Ingress](architecture/ingress.md).

Yang dikerjakan (issue #33 sampai #38, #66 sampai #68):

- Keputusan yang ditunda ke M5 kami putuskan bersama: worker long-poll ke agent, agent hanya memberi sinyal, satu antrean dan satu akun Redis per node, token per worker disimpan sebagai hash ([MVP Worker Transport, Dispatch Queues, and Worker Credentials](decisions/mvp-worker-transport-and-credentials.md)).
- Worker Gateway: autentikasi token per worker, registrasi dan kapabilitas (`advertised`, `validated`, `failed`), heartbeat worker terpisah dari heartbeat attempt, claim dengan input artefak, start, progres, handoff artefak yang idempoten, hasil, kegagalan, dan konfirmasi batal. Semuanya di atas operasi attempt yang sudah memakai fencing dari M4.
- Dispatch agent per node: satu-satunya konsumen Dramatiq, tanpa kredensial PostgreSQL dan tanpa otoritas atas task. Pesan dispatch membawa `worker_id` sebagai petunjuk routing (opsional di kontrak v1).
- SDK worker (`ve_worker`) tanpa klien database atau broker, worker echo untuk pengembangan, dan suite konformansi yang menjalankan klaster hidup.
- `make secrets` dan loader `VE_SECRETS_DIR`; akun Redis per node dengan ACL; Compose memasang tiap secret hanya di layanan yang perlu.
- Profil hardware worker (CPU, memori dengan batas cgroup, perangkat, storage) dan probe iGPU nyata (`vainfo` dan encode FFmpeg), image media, dan override Compose yang hanya meneruskan satu render node.
- Ingress HTTPS dengan Caddy dan CA internal, skrip ekspor sertifikat root, konektor Cloudflare Tunnel (profil `remote`), dan `/metrics` yang tidak pernah diteruskan.
- Migrasi `0004` (`worker_credential`, `dispatch_outbox.queue`).

Temuan selama pengerjaan: tanpa `default_sni`, handshake ke alamat IP polos gagal karena klien tidak mengirim nama server dan pemetaan port Docker menyembunyikan alamat tujuan; dan `respond` di Caddy berjalan setelah `handle_path`, jadi `/api/metrics` lolos sampai urutan blok `handle` diperbaiki. Keduanya tertangkap oleh pengujian dan sekarang punya tes.

Bukti CI: [run 46579500538](https://github.com/udienz/video-engines/actions/runs/46579500538) pada commit `6cb49da`, semua job sukses. Job `build images and boot dev topology` gagal sekali dengan galat buildkit sesaat (`error reading from server: EOF`, sebelum langkah pertama kami berjalan) dan lolos pada rerun tanpa perubahan. `lint, types, tests`: ruff, mypy, `docs-check`, migrasi `0001` sampai `0004` dari database kosong, dan tes integrasi, termasuk tes Docker untuk secret mode strict dan ingress Caddy. `build images and boot dev topology`: kedelapan layanan sehat, `make smoke` menghasilkan `SUCCEEDED`, worker tanpa secret database atau Redis, image media melaporkan `probe.no_device` dan `ffmpeg.software`, ingress menjawab dengan sertifikat root dan menolak tanpanya, dan `/metrics` ditolak di lima penulisan path.

Bukti lokal (2026-12-01, sesi cloud, Docker): 511 tes lolos terhadap PostgreSQL 16 dan Redis 7, uji mutasi pada pemeriksaan keamanan Gateway, agent, SDK, dan Caddyfile, dan Compose dari volume kosong dengan semua layanan sehat.

Belum termasuk: menjalankan probe iGPU di hardware pemilik (`make probe-igpu`); issue #36 tetap terbuka sampai hasilnya tercatat. Probe diuji dengan perangkat palsu dan probe yang gagal, dan jalur CPU dijalankan di dalam image. Jalur tunnel Cloudflare belum dijalankan karena butuh token; konfigurasinya valid dan image-nya terbangun.

**Exit criteria:** worker dapat menjalankan task melalui gateway tanpa akses langsung ke PostgreSQL/Redis; duplicate dan stale execution aman.

### Milestone 6: Artifact Storage Manager and media adapters

Tugas dan kategorinya: [M6 di GitHub](https://github.com/udienz/video-engines/milestone/7).

**Exit criteria:** artefak dapat dibuat, divalidasi, dipromosikan, dibaca lintas-node, dan dipulihkan sesuai prosedur.

Cara kerjanya: [Artifact Storage](architecture/artifact-storage.md), [Editorial Intake](architecture/editorial-intake.md), [adaptor media](../workers/media/README.md).

Yang dikerjakan (issue #40, #41, #71, #83, dan sebagian #39):

- Kami memutuskan membangun penyimpanan di sebuah direktori dulu: NAS, protokolnya, dan tata letaknya belum dipilih. Backup (#42) ditunda. Catatan desain intake dan kodenya masuk dalam satu pull request.
- Paket `ve_artifacts` (adaptor filesystem) dan Artifact Storage Manager: staging per attempt, promosi dengan salinan yang di-hash, penanda store untuk mount yang hilang, pemulihan berkala, dan pemeriksaan readiness.
- Handoff artefak Worker Gateway diganti: worker tidak lagi memilih object key atau menyatakan `durable`. Hasil task hanya boleh menyebut artefak yang diserahkan attempt itu.
- Adaptor transcode FFmpeg (`media.transcode`) dan worker media.
- Intake editorial: kredensial layanan, pendaftaran aset, kontrak `intake-request` dan `intake-result` v1 dengan salinan skema editorial yang dipin, dan penerimaan idempoten. Kontrak `production-request` dihapus.
- Token bot Telegram dipasang ke Orchestrator bila berkasnya ada.
- Migrasi `0005` (`artifact.output_slot`, `submitter_credential`, `intake_record`).

Bukti CI: [run 46614314997](https://github.com/udienz/video-engines/actions/runs/46614314997) pada commit `a916dd5`, semua job sukses. `lint, types, tests`: ruff, mypy, `docs-check`, migrasi `0001` sampai `0005`, 396 tes unit dan kontrak serta 223 tes integrasi lolos tanpa yang dilewati. `build images and boot dev topology`: image dari Dockerfile asli sehat, `make smoke` lewat artifact store `SUCCEEDED`, worker FFmpeg sehat, worker tidak bisa menulis ke `objects`, aset terdaftar lewat API dengan token submitter, dan token Telegram terbaca Orchestrator saat berkasnya ada.

Tinjauan sebelum merge menemukan satu cacat: empat unggahan serentak dengan isi yang sama membuat empat artefak. Tesnya gagal dulu (empat jawaban 201), lalu lolos setelah kunci advisory dipegang sampai promosi selesai.

Bukti lokal (2026-12-01, VM pengembangan): `ruff`, `mypy` (94 file sumber), dan `docs-check` lolos; migrasi `0001` sampai `0005` dari database kosong lalu `migrate check` tanpa selisih; 599 tes lolos terhadap PostgreSQL 16, Redis 7.4, dan FFmpeg 7.1.5. Dua berkas tes yang menarik image Docker (secret mode strict dan ingress) dan topologi Compose tidak dijalankan di mesin ini, hanya di CI. Angka 599 dihitung sebelum perbaikan unggahan serentak; sesudahnya tes intake dan artefak (53) dijalankan ulang dan lolos. Uji mutasi: 15 pemeriksaan keamanan baru (penolakan tautan dan pipa di staging, penanda store, hash promosi, fencing kedua, kepemilikan keluaran, binding keputusan, konflik revisi, integritas aset, hash unggahan, token dicabut, daftar demuxer) masing-masing dihapus sekali dan tesnya gagal.

Belum termasuk: NAS sungguhan (#39), backup dan uji restore (#42), task yang membaca aset paket (#84), pengiriman paket dari `video-editorial`, dan notifikasi Telegram pertama di host (butuh token dan chat ID). Bagian "dipulihkan sesuai prosedur" dari exit criteria belum terpenuhi.

### Milestone 7: Dashboard, QC, approval, and publishing handoff

Tugas dan kategorinya: [M7 di GitHub](https://github.com/udienz/video-engines/milestone/8).

**Exit criteria:** seluruh tindakan UI melewati API dan gerbang approval tidak dapat dilewati oleh worker atau dashboard.

Cara kerjanya: [Owner API](architecture/owner-api.md), [QC and approval](architecture/qc-and-approval.md), [dashboard](../apps/dashboard/README.md), [Owner Access](runbooks/owner-access.md).

Yang dikerjakan:

- Login pemilik lewat authentik dengan sesi BFF dan API workflow pemilik (#44, #62; PR #91 dan #93).
- QC: kontrak `qc-report` v1, task `media.qc`, tabel `qc_result`, gerbang approval per artefak dan tujuan, dan publishing handoff. Trigger database menolak handoff tanpa approval yang berlaku (migrasi `0007`).
- Endpoint operasional pemilik (ringkasan, job, task, worker, artefak, audit, review, pengaturan), heartbeat scheduler (migrasi `0008`), dan dashboard berbahasa Indonesia mengikuti desain referensi. Navigasinya mengikuti lebar layar, dan nama pemilik diambil dari authentik (migrasi `0009`). Tema otomatis, siang, dan malam dipilih lewat tombol di header dan halaman Pengaturan.

Bukti lokal (2026-12-02, VM pengembangan): tes gerbang approval, API pemilik, dan adaptor QC lolos terhadap PostgreSQL 19, Redis 8.4, dan FFmpeg 7.1; `make dashboard-check` lolos dengan 11 tes. Tampilan diperiksa dengan Chromium headless pada 1536x960 dan 390 px memakai API tiruan.

Bukti CI PR #114 pada commit `4c6966c`, semua job sukses. [Run 46705181176](https://github.com/udienz/video-engines/actions/runs/46705181176): ruff, mypy 105 file tanpa masalah, `docs-check`, migrasi `0001` sampai `0008` dari database kosong lalu `migrate check`, 458 tes unit dan kontrak serta 291 tes integrasi lolos (2 dilewati karena milik workflow NFS), dashboard 11 tes dan build, dan topologi Compose sehat. [Run NFS 46705181655](https://github.com/udienz/video-engines/actions/runs/46705181655): gangguan mount NFS dan restore Restic, 2 tes lolos.

Dashboard disajikan Caddy pada origin yang sama dengan API (#115): listener LAN dan tunnel, serta listener HTTP loopback untuk reverse proxy di host yang hanya meneruskan dashboard dan `/api/v1/owner/`. Callback login berakhir di dashboard.

Bukti host (2026-12-01 UTC, VPS sementara tanpa Cloudflare Access, commit `fa0f519`): dua login pemilik berakhir di callback 303, pembacaan dashboard sesudahnya 200, logout 204, dan sesi tanpa cookie ditolak 401. Rinciannya di [komentar #44](https://github.com/udienz/video-engines/issues/44#issuecomment-7320691764). Tampilan operasional (#45) diterima berdasarkan tes dashboard dan tes API pemilik. Tidak ada worker di host itu, dan aksi retry serta cancel belum dijalankan di sana.

Yang dikerjakan sejak PR #114 (2026-12-02):

- **Tujuan publikasi dan konfigurasi dari dashboard.** Tabel `publishing_destination` (satu tujuan per platform dan brand), kredensial terenkripsi AES-GCM dengan kunci `ve_credential_key`, setelan yang diubah dari dashboard dengan database mengalahkan lingkungan (termasuk nilai `VE_EXEC_*` dan batas waktu tiap kelas task), rotasi kunci, dan password restic dengan salinan file (`make restic-password`). Approval ditolak bila tujuan tidak aktif, tanpa kredensial, atau brand-nya tidak cocok dengan paket (#124, #125, #127, #129, #131; PR #126, #128, #130, #132; migrasi `0010` sampai `0011`). Keputusannya: [Publishing Destinations](decisions/mvp-publishing-destinations.md) dan [Managed Configuration](decisions/mvp-managed-configuration.md).
- **Kontrak dengan editorial.** `brand_id`, `target_platforms`, metadata publikasi, dan aset `thumbnail` di handoff (video-editorial #8, PR #9, #11, #12). Produksi yang tujuannya belum siap ditahan lebih awal (HOLD `destination.*`), bukan di akhir.
- **Adaptor YouTube.** Unggah resumable, login Google dari dashboard, status upload dan retry, thumbnail, dan jadwal tayang (#133, #136; PR #134, #137; migrasi `0012` dan `0013`). Field yang dikirim disepakati dengan pemilik pada 2026-12-02 ([tabel](architecture/publishing-adapters.md#fields-agreed-with-the-owner-not-chosen-by-us)), dan aturan itu sekarang ada di `CLAUDE.md` (#135).
- **Tinjauan kode dan UI** (#138). Tinjauan kode atas vault, OAuth, dan publisher menemukan sepuluh masalah, enam penting, semuanya diperbaiki dengan tes yang gagal tanpa perbaikannya. Dua yang paling serius: aset thumbnail yang rusak bisa membatalkan penulisan `PUBLISHED` setelah video terunggah (retry lalu menerbitkannya dua kali), dan satu thumbnail yang gagal memblokir semua thumbnail lain. Layar baru diperiksa dengan Chromium headless pada 1536x960 dan 390 px memakai API tiruan: halaman Pengaturan meluap 337 px ke samping di 390 px, label dan isian form menyatu, dan sebagian teks masih berbahasa Inggris. Semuanya diperbaiki (kartu per tujuan, grid isian, teks Indonesia); setelahnya luapan 0 dan tidak ada sasaran sentuh di bawah 44 px di layar sempit kecuali satu tautan teks lama.

Bukti CI (semua job sukses, "lint, types, tests"): PR #126 [run 46857022072](https://github.com/udienz/video-engines/actions/runs/46857022072), PR #130 [run 46860612421](https://github.com/udienz/video-engines/actions/runs/46860612421), PR #132 [run 46864484035](https://github.com/udienz/video-engines/actions/runs/46864484035), PR #134 [run 46868959561](https://github.com/udienz/video-engines/actions/runs/46868959561), PR #137 [run 46883854516](https://github.com/udienz/video-engines/actions/runs/46883854516).

Bukti lokal (2026-12-02, mesin pengembangan, PostgreSQL 19 dan Redis 8.4 sekali pakai): `ruff`, `mypy` (119 file sumber), dan `docs-check` lolos; migrasi `0001` sampai `0013` lalu `migrate check` tanpa selisih; 558 tes unit dan kontrak serta 385 tes integrasi lolos (2 dilewati karena milik workflow NFS dan Restic); dashboard 37 tes dan build. Adaptor YouTube diuji hanya dengan transport HTTP palsu (32 tes unit untuk permintaan, kode galat, field, jadwal, dan thumbnail; 53 tes integrasi untuk pass publisher, OAuth, jadwal, thumbnail, dan API pemilik).

Bukti host (2026-12-02 UTC, VPS sementara, commit `a3841f9`): stack dibuat ulang dari database kosong dengan migration tunggal `0001` (volume `postgres-data` dan artifact dihapus, `caddy-data` dipertahankan), image api, orchestrator, dan ingress dibangun ulang, `migrate` keluar dengan kode 0, revisi database `0001` dengan 36 tabel dan kedua constraint CHECK yang sebelumnya hilang, `/readyz` api dan orchestrator 200, dan tabel verifikasi [runbook VPS](runbooks/temporary-vps.md#verify) cocok (`/` 200, sesi tanpa cookie 401, login 302, intake, healthz, gateway, dan metrics 404). Kunci `ve_credential_key` terbaca layanan (hanya `key_id` yang dilihat), dan orchestrator tidak bisa menulis ke volume `objects`. Login pemilik di browser setelah redeploy belum dicoba; sesi login lama hilang bersama database.

- **Rancang ulang dashboard** (#150, #152, #153, sebagian #151). Tailwind, komponen shadcn/ui, ikon Lucide, sidebar yang terbuka di desktop, ciut di tablet, dan laci di ponsel, serta halaman Pengaturan bertab. Bukti lokal (2026-12-02): lint, type check, 41 tes dashboard, dan build lolos; Chromium headless dengan API tiruan dan content security policy produksi pada 1536x960, 1050x1250, dan 390x844 di tema siang dan malam: tidak ada luapan ke samping dan tidak ada kontrol di bawah 44 px di layar sentuh. Yang tersisa: dialog dan laci mencatat satu penolakan style inline oleh policy. Belum dipasang di host.

Belum terpenuhi:

- Login di jalur LAN dan Cloudflare Access belum diuji di host (#44). Tombol "Sambungkan" Google hanya jalan dari alamat publik; syaratnya sempat memerlukan tanda dari Cloudflare yang dihapus proxy di VPS sementara, diperbaiki pada 2026-12-02, dan alur sampai Google belum dicoba di host.
- Adaptor YouTube belum pernah dijalankan ke YouTube asli. Yang belum diverifikasi: kode bahasa `id` dan `id-ID`, perilaku `publishAt` untuk Shorts, dan aturan thumbnail. Syaratnya project Google Cloud dan satu upload uji privat dengan akun uji.
- Adaptor Instagram dan TikTok belum ada, dan daftar field mereka belum disepakati dengan pemilik.
- Exit criteria "pemilik dapat mengoperasikan workflow" karena itu belum dibuktikan di host.

### Milestone 8: End-to-end validation and MVP release

Tugas dan kategorinya: [M8 di GitHub](https://github.com/udienz/video-engines/milestone/9).

Yang dikerjakan:

- Task membaca aset paket editorial lewat definisi workflow skema 2 (#84, [Workflow Instance Asset Inputs](architecture/workflow-instance-assets.md)). Sekaligus memperbaiki cacat lama: output predecessor yang tidak dibawa edge ikut menjadi input bila namanya sama.
- Alur end-to-end otomatis (`tests/integration/conformance/test_end_to_end.py`): intake, version pinning, DAG, transcode FFmpeg, promosi artefak, QC, approval, dan handoff di klaster hidup (#47, bagian perangkat lunak).
- [Peta skenario gangguan](testing/fault-scenarios.md): setiap skenario Implementation Guide punya tes, dan tes baru menutup restart API serta disk penuh (#48).
- Runbook deployment, upgrade, rollback, insiden, recovery, worker, dan [release checklist](runbooks/release-checklist.md) (#50).

Bukti CI untuk pekerjaan ini ada di run PR #114 pada [Milestone 7](#milestone-7-dashboard-qc-approval-and-publishing-handoff).

Belum terpenuhi pada catatan awal: run di hardware pemilik (#47), NAS (#89), benchmark (#49), token Telegram (#83), dan persetujuan rilis dari pemilik.

**Pembaruan 15 Desember 2026 — #47 host validation:** workflow Studio produksi `jaka-linglung-bledug-kuwu_en_short_std` revision 1.1 (`f4d0b446-3747-4be0-9bb0-cacb9557e7f0`) completed on Dell production. TTS used Libra `en-US`; render and QC succeeded. Promoted audio (5,824,945 bytes, SHA-256 `1ab2a11c…`), video (81,044,380 bytes, SHA-256 `47fd3c9b…`), and QC report (807 bytes, SHA-256 `419142aa…`) were read back from RustFS and matched database metadata. QC PASS verified readable media, video/audio streams, duration, 1080x1920, H.264/AAC and decode. This is host and production-runtime evidence for #47's hardware run; it does not establish owner content acceptance or authorize publication. Existing artifacts were reused; no new synthesis, render, QC override, or publication was performed. The initial #47 blocker is superseded by this evidence.

**Exit criteria:** acceptance test wajib lulus, prosedur operasi teruji, dan bukti kesiapan rilis disetujui pemilik.

### Milestone 9: Hands-off production

Kami memutuskan pada 2026-12-03 bahwa jalur dari paket editorial yang disetujui sampai video lolos QC harus berjalan otomatis, dan bahwa perenderan (TTS dan Remotion) dikerjakan di Video Engines.

Urutan:

1. Workflow produksi dan konfigurasi intake, dibuktikan dengan video contoh pendek ([#157](https://github.com/udienz/video-engines/issues/157)).
2. Intake untuk paket yang dirender engine ([#158](https://github.com/udienz/video-engines/issues/158)) dan worker render dengan Piper terintegrasi ([#160](https://github.com/udienz/video-engines/issues/160)). Batas worker TTS terpisah masih menunggu konfirmasi atas proposal [MVP TTS and Render Worker Boundary](decisions/mvp-tts-in-render-worker.md) (#159); jangan menambah task/worker sebelum ada bukti kebutuhan dari pengukuran host.
3. Jalur pengiriman otomatis dari `video-editorial` ([#161](https://github.com/udienz/video-engines/issues/161)); pekerjaan di sisi editorial ada di [milestone Serba otomatis](https://github.com/udienz/video-editorial/milestone/1).
4. Satu run end-to-end tanpa langkah manual ([#163](https://github.com/udienz/video-engines/issues/163)).

Kami memutuskan pada 2026-12-04 bahwa engine boleh mengunggah tanpa persetujuan per video hanya sebagai private ([Automatic Private Publishing](decisions/mvp-automatic-private-publishing.md), [#162](https://github.com/udienz/video-engines/issues/162)); publik, unlisted, dan terjadwal tetap memerlukan persetujuan. Implementasinya [#169](https://github.com/udienz/video-engines/issues/169) sudah dibangun dan belum dicoba pada channel YouTube sungguhan; fitur ini mati sampai pemilik menyalakan `auto_private` pada sebuah destinasi. Menyambungkan channel YouTube tetap login Google sekali oleh kami.

Dikerjakan pada 2026-12-03:

- Workflow produksi [`production-master`](../config/workflows/production-master.json) dan [`production-render`](../config/workflows/production-render.json), perintah penerbitnya, dan [runbook](runbooks/production-intake.md) (#157).
- Worker render sebagai task `media.render` dengan image dan lockfile ([worker render](../workers/render/README.md), #160). Workflow render tidak memakai transcode: perender sudah menulis H.264/AAC pada ukuran kirim.
- Intake dan unggah aset bisa diteruskan nginx dari luar ([keputusan](decisions/mvp-public-intake.md), #161).
- Kontrak [Render Bundle](architecture/render-bundle.md) versi 1 (satu aset `render.bundle` berisi naskah, rencana adegan, dan gambar) dicatat dan batasnya dipin tes (#158). Kami memilih satu bundel, bukan beberapa aset terpisah per paket.

Dikerjakan pada 2026-12-05:

- Kontrak [Render Bundle](architecture/render-bundle.md) versi 2: shot terikat ke kata narasi, transisi `cut`, `crossfade`, `dip`, dan gerak `slow_push`, diterima berdampingan dengan versi 1 (#178, #179, #180, pelacak #177).
- Remotion untuk versi 2 lolos `tsc --strict` dan dirender dari command line: satu bundel versi 1 dan satu bundel versi 2 (33 shot) dari `PH-FRACTAL-004-001`, masing-masing sekitar 110 detik pada 1080x1920, lolos pemeriksaan QC `production-render` (#181). Transisi, gerak, dan crop foto diperiksa pada frame. Waktu dan memori ada di [worker render](../workers/render/README.md#resources); host-nya WSL2 8 inti, bukan host target.

Bukti: `tests/integration/conformance/test_production_pipeline.py` menjalankan kedua workflow dari intake sampai QC lolos di klaster hidup dengan FFmpeg sungguhan; pada workflow render, Remotion dan Piper digantikan tiruan. Aturan nginx diuji terhadap upstream tiruan. CI merender bundel pendek 1080x1920 di image tanpa jaringan. Di VM pengembangan, image merender satu adegan bundel asli pada 1080x1920 tanpa jaringan.

Belum terpenuhi: token pengirim dan konfigurasi intake di host target, satu paket contoh dari `video-editorial` ke host itu, snippet nginx di host publik, penyimpanan token di scheduler editorial, pengukuran di host target (di VM pengembangan baru satu adegan 8 detik yang selesai pada 1080x1920, 161 detik dengan batas 1500 MiB; video utuh sekitar 110 detik baru dirender di host WSL2 8 inti, 226 sampai 232 detik), konfirmasi proposal batas TTS #159, dan #163.

Dikerjakan pada 2026-12-06:

- HyperFrames sebagai perender kedua yang opt-in (#175, PR #204): gambar lewat `hyperframes render`, narasi dari WAV per adegan di-mux dengan FFmpeg, menolak bundel versi 3 dengan klip, aktif lewat `VE_RENDER_RENDERERS` dan build `WITH_HYPERFRAMES=1`. Waktu: bundel 21 detik 53,9 detik dengan HyperFrames dan 50,4 detik dengan Remotion di host WSL2, bukan host target. Build image dengan argumen itu belum pernah dijalankan.
- Unggah privat otomatis setelah QC (#169) dan pelacakan status intake sudah ada; keduanya belum dicoba pada channel YouTube asli.
- Narasi diucapkan sekali oleh task `media.tts` sendiri (F5), hasilnya artefak yang dipakai render: [keputusan](decisions/mvp-narration-spoken-once.md) menggantikan rekaman lama (#159 tetap terbuka untuk waktu kata dan pengukuran di host target).
- [Paket kesiapan deploy](../INSTALL.md): `scripts/preflight.py`, [test matrix](testing/test-matrix.md), [owner actions](runbooks/owner-actions.md), dan [keputusan penyimpanan dan retensi](decisions/mvp-storage-evolution-and-retention.md).

Exit criteria: satu paket berjalan dari `video-editorial` sampai render lolos QC tanpa langkah manual, dengan bukti dan waktu tercatat di dokumen ini.

### Milestone 10: Footage service for editorial

Tugas dan kategorinya: [M10 di GitHub](https://github.com/udienz/video-engines/milestone/11). Keputusan: [MVP Footage Service](decisions/mvp-footage-service.md). Kontrak: [Footage Service Contract](architecture/footage-service-contract.md).

Dikerjakan pada 2026-12-06 (issue #183 sampai #185, #191, #192):

- Layanan footage dengan proses sendiri (`footage`): kunci Pexels dan Pixabay di vault dashboard, permintaan dan hasil lewat API, pencarian, unduhan hanya dari host penyedia lewat HTTPS tanpa redirect, cache 24 jam, pembatas laju, dan penyimpanan kandidat sebagai artefak dengan provenance. Proses sendiri dipilih karena orchestrator memasang store hanya-baca dengan sengaja (#192).
- Klip video: kontrak `render.bundle` versi 3 (shot `clip` MP4 dengan `clip_start_ms`), batas 20 klip, 40 MiB per klip, persiapan 600 detik, satu aliran video, daftar codec, dan penjaga input FFmpeg; sisi editorial membangun bundel itu dan memilih kandidat lewat `judge_footage.py` (tiga frame pratinjau per klip).
- Kredit: blok "Video by" dan "Photo by" di halaman approval dan di deskripsi YouTube, dihitung dari isi bundel yang dicocokkan lewat SHA-256 dengan kandidat footage submitter yang sama (#191).

Bukti: CI hijau untuk semua PR yang menyentuhnya; run `ci` terakhir di `main` pada commit `261daf1` berhasil ([run 47637098927](https://github.com/udienz/video-engines/actions/runs/47637098927)). Penyedia ditiru di tes (`tests/unit/test_footage_providers.py`, `tests/integration/test_footage.py`).

Belum terpenuhi, dan karena itu milestone tetap `IN_PROGRESS`: tidak ada permintaan ke Pexels atau Pixabay yang asli, tidak ada klip asli yang melewati seluruh rantai, pemulihan di VPS setelah #192 belum diulang, dan waktu serta memori render dengan klip belum diukur di Dell 5070 (#185). Kunci Pixabay milik pemilik diperlukan ([owner actions](runbooks/owner-actions.md)).

### Milestone 11: Editorial follows production status

Tugas dan kategorinya: [M11 di GitHub](https://github.com/udienz/video-engines/milestone/12).

Dikerjakan pada 2026-12-06 (#187, #188): rute status paket `GET /v1/intake/{package_id}/{revision}` untuk pengirim, dengan alasan HOLD, dan keputusannya ([MVP Intake Status](decisions/mvp-intake-status.md)). Kedua issue engine ditutup. Sisi editorial (penjadwal mencatat status) ada di milestone `Serba otomatis` di `video-editorial` (issue #18 masih terbuka). Milestone ini baru bisa ditutup setelah penjadwal editorial terbukti memakai rute itu pada run nyata (#163).

## E-AUTH: tiga mode masuk (2026-12-19, [#471](https://github.com/udienz/video-engines/issues/471))

Kami memisahkan cara masuk dari kepemilikan tunggal tanpa mengganti mesin sesi yang ada. Server
menurunkan mode dari dua sumber saja: flag `auth.password_enabled` di `app_setting` dan
konfigurasi OIDC di lingkungan. Tidak ada mode yang aktif diam-diam, tidak ada password yang
dibuat otomatis, dan deployment OIDC lama tetap berjalan karena pemilik yang dikonfigurasi
disediakan otomatis saat API mulai.

Yang dibangun: `app_user` dan `app_invitation` beserta migrasi `0029`, kolom `method` dan
`auth_at` pada `owner_session`, Argon2id dan kebijakan frasa sandi, login password dengan batas
laju per akun dan per sumber, peran `owner`/`operator`/`viewer`/`test` dengan `test` hanya di
PREPROD dan selalu berakhir, undangan sekali pakai yang terikat issuer dan email terverifikasi,
serta perintah host `python -m ve_api.bootstrap init|recover`. Mematikan password mensyaratkan
login OIDC yang masih segar, mengakhiri semua sesi password, dan ditolak server pada setiap
permintaan sesudahnya. Dashboard menampilkan form password, tombol OIDC, atau keduanya sesuai
yang dilaporkan server; Pengaturan mendapat tab **Keamanan** dan **Pengguna**. Rincian dan
prosedurnya di [Authentication and accounts](runbooks/authentication.md).

Bukti lokal: `ruff`, `mypy`, `pytest` unit dan integrasi untuk login, peran, penjaga pemilik
terakhir, undangan, dan bootstrap; `migrate check` tanpa selisih setelah `0029`; dashboard
lolos typecheck, lint, i18n, dan 166 tes. Belum diuji: host PREPROD dengan akun uji sungguhan
dan satu login OIDC pengganti peran; keduanya butuh akses host dan klien OIDC, bukan perubahan
kode.

## Penyatuan migration (2026-12-02)

Sebelum rilis pertama dan atas persetujuan pemilik, ketiga belas migration (`0001` sampai `0013`) disatukan menjadi satu `0001_initial_schema` (#140). Nomor lama tetap muncul di bukti milestone di atas dan di issue serta PR lama, sebagai riwayat. Buktinya: dua database kosong, satu lewat ketiga belas migration lama dan satu lewat migration baru, dibandingkan lewat katalog PostgreSQL (kolom, constraint, indeks, trigger, fungsi, komentar, urutan). Hasilnya sama, kecuali dua constraint `CHECK` (`thumbnail_state_valid` dan `defaults_object`) yang ada di `schema.py` tetapi tidak pernah masuk database lewat `0013` lama, karena Alembic tidak melihat constraint CHECK pada tabel yang sudah ada; migration baru memilikinya. Database yang berada di revisi lama tidak bisa naik ke migration baru dan harus dibuat ulang (dev stack, VM pengembangan, VPS sementara). Setelah rilis pertama, migration kembali maju saja dan tidak ada yang diubah setelah di-merge.

## Nilai default yang belum dikonfirmasi

Sesuai keputusan D8 di [MVP Implementation Stack](decisions/mvp-implementation-stack.md). Semua nilai lewat konfigurasi.

| Nilai | Default | Dipakai sejak |
|---|---|---|
| Batas waktu tiap pemeriksaan readiness (`VE_DEPENDENCY_TIMEOUT_SECONDS`) | 2 detik | Milestone 1 |
| Port layanan | API 8000, Worker Gateway 8100, Orchestrator 8200 | Milestone 1 |
| Draft setelah publish | Dihapus; perubahan berikutnya memulai draft baru | Milestone 3 |
| Angka eksekusi (heartbeat, lease, retry, aging, timeout, bobot) | Lihat [MVP Execution Defaults](decisions/mvp-execution-defaults.md); diterima sebagai nilai awal | Milestone 4 |
| Pilihan gerbang approval (tanpa override QC, satu keputusan per artefak dan tujuan) | Lihat [QC and approval](architecture/qc-and-approval.md#choices-not-confirmed-yet) | Milestone 7 |
| `role` aset paket sebagai ekstensi opsional engine | Lihat [Workflow Instance Asset Inputs](architecture/workflow-instance-assets.md#choices-not-confirmed-yet) | Milestone 8 |
| Nama pemilik di dashboard (`VE_OWNER_DISPLAY_NAME`) | `Pemilik` | Milestone 7 |
| Jadwal tayang paling cepat dari sekarang | 15 menit; belum dikonfirmasi ke YouTube | Milestone 7 |
| Percobaan ulang upload (menunggu 1 menit, berlipat sampai 1 jam, 5 kali) dan upload yang tidak melapor 6 jam dianggap hilang | Lihat [Publishing Adapters](architecture/publishing-adapters.md#what-is-built-for-youtube) | Milestone 7 |
| Percobaan ulang thumbnail (2 menit, berlipat, 5 kali) | Lihat [Publishing Adapters](architecture/publishing-adapters.md#what-is-built-for-youtube) | Milestone 7 |
| Privasi video YouTube setelah diunggah dan kategorinya | `private` dan 27 (Education); diubah dari dashboard | Milestone 7 |
| Interval publisher | 10 detik | Milestone 7 |

## Keputusan yang sudah dijawab

Semua keputusan `decision-needed` dari Milestone 0 sampai 3 dijawab pada 2026-12-01 dengan prinsip automation-first: pilihan yang paling sedikit meminta pemilik menyalin atau mengisi sesuatu secara manual.

| Issue | Keputusan | Implementasi |
|---|---|---|
| #51 | [Secret berbasis file, dibuat otomatis](decisions/mvp-secret-handling.md) | #66 |
| #52 | [Caddy dengan CA internal untuk HTTPS di LAN](decisions/mvp-lan-ingress.md) | #67 |
| #53 | [`/metrics` Prometheus sekarang, stack ditunda setelah M4](decisions/mvp-observability.md) | #70 |
| #54 | [Tabel notifikasi, pengirim pluggable, Telegram dulu](decisions/mvp-hold-notifications.md) | #69 |
| #55 | [Worker memprofil diri dan menguji akselerasi sendiri](decisions/mvp-hardware-discovery.md) | #68 |
| #56 | [Batas editorial diterima, intake otomatis dari video-editorial](decisions/mvp-editorial-intake.md) | #71 |
| #57 | [Default angka eksekusi diterima sebagai nilai awal](decisions/mvp-execution-defaults.md) | #32 |
| #58 | Batas pull Docker Hub: tunggu sampai CI benar-benar gagal, lalu tambahkan login di CI | tidak ada |
| #75 | [Belum ada stack pengumpul metrik, hanya `/metrics`](decisions/mvp-observability.md#update-after-milestone-4-2026-12-01) | tidak ada |

Keputusan yang masih terbuka dilacak sebagai [issue berlabel `decision-needed`](https://github.com/udienz/video-engines/issues?q=is%3Aissue+is%3Aopen+label%3Adecision-needed).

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
