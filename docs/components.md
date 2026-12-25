# Komponen Repositori

Dokumen ini menjelaskan fungsi setiap bagian berdasarkan struktur branch `main`, README folder, dan dokumen arsitektur. Nama folder adalah batas tanggung jawab yang direncanakan; folder yang hanya berisi README belum berarti implementasi komponen tersedia.

## Peta tingkat atas

| Lokasi | Peran | Status yang dapat dipastikan |
|---|---|---|
| `apps/` | Antarmuka pengguna | Dashboard pemilik, disajikan Caddy |
| `services/` | Layanan Control Plane | Batas layanan dan tanggung jawab terdokumentasi |
| `workers/` | Eksekusi pekerjaan | Kebijakan worker terdokumentasi; implementasi belum dapat diasumsikan |
| `packages/` | Kontrak dan pustaka bersama | Batas package direncanakan |
| `infrastructure/` | Deployment dan operasi | Rancangan operasi terdokumentasi |
| `config/` | Contoh konfigurasi aman | Kerangka dokumentasi |
| `docs/` | Dokumen teknis | Berisi arsitektur dan decision records |
| `tests/` | Pengujian | Struktur pengujian direncanakan |
| `scripts/` | Utilitas pengembangan/operasi | Kerangka dokumentasi |

## 1. Aplikasi pengguna: `apps/`

### `apps/dashboard/`

Dashboard web yang direncanakan menjadi tempat pemilik melihat dan mengelola operasi produksi.

Cakupan yang direncanakan:
- Visibilitas editorial intake.
- Monitoring job, task, dan progres produksi.
- Pemeriksaan aset dan hasil QC.
- Persetujuan produksi.
- Kesehatan node dan worker.
- Status publikasi.

Dashboard menggunakan API. Dashboard bukan sumber kebenaran kedua untuk status operasional.

## 2. Layanan: `services/`

Layanan berada pada Control Plane. Setiap layanan harus memiliki tanggung jawab, batas API, health check, dan mode kegagalan yang dapat diamati.

### `services/api/`

Pintu masuk permintaan aplikasi.

Tanggung jawab:
- Validasi request.
- Integrasi autentikasi dan otorisasi.
- Versioning API.
- Memanggil operasi domain/orchestrator.
- Menyajikan status kepada dashboard.

API tidak boleh menjalankan render, TTS, atau pemrosesan media berdurasi panjang di dalam request handler.

API juga memuat modul Studio (`ve_api.studio`): permintaan, jadwal, profil, naskah dan gerbang Video, antrean task editorial untuk runner, serta kalender. Lihat [Studio](architecture/studio.md).

### `runner/`

Bundel runner Studio yang dipasang di host, di luar container. Ia mengambil task editorial (riset, naskah, revisi, terjemahan, paket) dari API dan menjalankan satu sesi agen per task. Lihat [runner](../runner/README.md).

### `services/orchestrator/`

Pengatur utama siklus job, workflow, dan task.

Tanggung jawab:
- Membuat dan mengubah status task melalui transisi yang sah.
- Memeriksa dependensi workflow.
- Menentukan task yang siap dijalankan.
- Memilih worker yang memenuhi persyaratan.
- Mengatur lease, retry, timeout, cancellation, dan prioritas.
- Menangani rekonsiliasi ketika antrean atau worker bermasalah.
- Menjalankan gerbang approval yang diwajibkan.

PostgreSQL tetap menjadi sumber kebenaran. Dramatiq/Redis hanya mengirim sinyal dispatch.

### `services/node-manager/`

Pengelola inventaris node komputasi.

Peran yang direncanakan:
- Registrasi node.
- Informasi kesehatan dan kesiapan.
- Kapabilitas serta versi runtime yang telah divalidasi.
- Kapasitas dan telemetri sumber daya.

Informasi ini menjadi masukan bagi Orchestrator untuk menentukan worker yang layak menerima task.

### `services/worker-gateway/`

Batas komunikasi antara Control Plane dan worker.

Peran:
- Autentikasi komunikasi worker.
- Claim/validasi assignment.
- Heartbeat dan pelaporan progres.
- Pelaporan hasil, kegagalan, serta pembatalan.
- Menolak update dari attempt/generation yang sudah tidak berlaku.

Worker tidak mengakses PostgreSQL atau Redis secara langsung.

## 3. Worker: `workers/`

Worker adalah pelaksana pekerjaan. Satu worker sebaiknya memiliki kemampuan, kebutuhan sumber daya, kontrak input/output, timeout, dan health reporting yang jelas.

### `workers/ai/`

Kelompok worker untuk pekerjaan berbasis AI. Jenis model, provider, dan operasi spesifik harus ditentukan oleh kontrak task; jangan menganggap semua integrasi AI sudah tersedia.

### `workers/media/`

Kelompok worker pemrosesan media, termasuk pekerjaan yang berhubungan dengan rendering, audio, video, dan transformasi aset. Remotion, FFmpeg, atau adaptor lain harus diperlakukan sebagai kapabilitas terpisah jika kebutuhan runtime-nya berbeda.

### `workers/render/`

Worker render (`ve_worker_render`): dari satu bundel render dan artefak narasi menjadi video vertikal, tanpa suara sendiri. Narasi diucapkan sekali oleh task `media.tts` (Libra) di worker yang sama imejnya; lihat [Narration Lifecycle](architecture/narration-lifecycle.md). Rinciannya di [README-nya](../workers/render/README.md).

### `workers/quality/`

Kelompok worker pemeriksaan kualitas. Hasil QC harus dapat ditelusuri ke artefak, aturan pemeriksaan, versi pemeriksa, dan hasilnya. QC otomatis tidak menggantikan persetujuan manusia yang diwajibkan.

### `workers/publishing/`

Kelompok worker integrasi distribusi/publikasi. Eksekusi publikasi hanya boleh dilakukan setelah gerbang persetujuan produksi terpenuhi, kecuali unggahan otomatis sebagai private ([Automatic Private Publishing](decisions/mvp-automatic-private-publishing.md), sudah diimplementasikan, mati sampai `auto_private` dinyalakan).

### Kontrak eksekusi worker

- Worker menerima dispatch melalui Dramatiq/Redis, lalu tetap harus claim dan memvalidasi assignment melalui Worker Gateway/API.
- Worker harus idempoten dan tahan terhadap pesan duplikat, retry, restart, serta hasil terlambat.
- Worker menulis output ke lokasi sementara per attempt.
- Hanya output lengkap, tervalidasi, dan sudah dipromosikan ke penyimpanan tahan lama yang boleh menjadi artefak final.
- Worker iGPU tetap di container dengan akses perangkat yang dibatasi; visibilitas perangkat saja tidak membuktikan akselerasi benar-benar digunakan.
- CPU fallback hanya boleh dilakukan bila kontrak task mengizinkannya.

## 4. Package bersama: `packages/`

### `packages/contracts/`

Rumah bagi kontrak teknis berversi: API, event, task, artifact, dan intake. Kontrak menentukan bentuk data yang boleh dikirim antarkomponen dan membantu menjaga kompatibilitas. Saat ini berisi definisi workflow, pesan dispatch, dan referensi artefak versi 1 (JSON Schema 2020-12 dan model Pydantic).

### `packages/persistence/`

Skema PostgreSQL, migrasi Alembic, dan pemeriksaan readiness skema. Dipakai API, Orchestrator, dan Worker Gateway; worker tidak memakainya. Rincian tabel ada di [Data Model](architecture/data-model.md).

### `packages/artifact-storage/`

Artifact Storage Manager dan adaptor penyimpanan. Tujuannya menyediakan identitas dan operasi artefak yang netral terhadap provider, sehingga worker tidak perlu bergantung pada path mesin atau detail backend penyimpanan.

### `packages/shared/`

Utilitas bersama yang benar-benar dibutuhkan lebih dari satu domain. Jangan menjadikannya tempat menaruh kode hanya karena belum tahu harus diletakkan di mana.

## 5. Infrastruktur: `infrastructure/`

### `infrastructure/compose/`

Rancangan deployment lokal menggunakan Docker Compose. Ini adalah pilihan runtime default MVP, tetapi keberadaan README folder belum membuktikan file Compose siap dijalankan.

### `infrastructure/networking/`

Dokumentasi dan konfigurasi jaringan, pembatasan akses, serta jalur LAN/remote. Desain MVP tidak membuka port WAN langsung ke dashboard/API.

### `infrastructure/monitoring/`

Komponen observabilitas dan pemantauan layanan, node, worker, serta infrastruktur.

### `infrastructure/backup/`

Prosedur dan konfigurasi backup/restore. NAS bukan backup dari dirinya sendiri; salinan off-site harus dapat dipulihkan dan diuji.

## 6. Konfigurasi: `config/`

Hanya untuk contoh konfigurasi, nilai default yang aman, dan skema. Jangan pernah menyimpan token, password, private key, kredensial produksi, atau file environment rahasia ke Git.

## 7. Dokumentasi: `docs/`

| Folder | Isi |
|---|---|
| `docs/architecture/` | Arsitektur sistem dan batas domain |
| `docs/decisions/` | Keputusan yang diterima, proposal, atau keputusan yang digantikan |
| `docs/workflows/` | Alur intake, produksi, QC, approval, publikasi, backup, dan recovery |
| `docs/runbooks/` | Prosedur operasi, pemeliharaan, insiden, backup, dan restore |

Decision records harus dibaca sebelum mengubah perilaku yang sudah diputuskan.

## 8. Tes: `tests/`

Jenis tes yang direncanakan:
- `unit/`: logika domain secara terisolasi.
- `integration/`: interaksi layanan dan adaptor.
- `e2e/`: alur pengguna kritis.

Pengujian kontrak, recovery, dan kompatibilitas juga diperlukan sesuai komponen yang diimplementasikan.

## 9. Skrip: `scripts/`

Tempat utilitas pengembangan, validasi, migrasi, dan pemeliharaan yang dapat diulang. Setiap skrip harus menjelaskan cara pakai dan menandai perilaku destruktif secara eksplisit.

## 10. File penting di root

| File | Fungsi |
|---|---|
| `README.md` | Pintu masuk proyek dan prinsip arsitektur |
| `AGENTS.md` | Instruksi untuk agen coding |
| `CLAUDE.md` | Panduan khusus Claude Code |
| `IMPLEMENTATION_GUIDE.md` | Urutan implementasi, batas keputusan, dan definisi selesai |
| `Makefile` | Perintah developer: setup, lint, tes, pemeriksaan dokumentasi, Compose |

## 11. Hubungan antarkomponen

- Dashboard berbicara ke API, bukan langsung ke database atau worker.
- API memanggil operasi domain/Orchestrator.
- Orchestrator menyimpan status di PostgreSQL dan mengirim sinyal dispatch melalui Dramatiq/Redis.
- Worker melakukan claim dan melaporkan hasil melalui Worker Gateway/API.
- Worker memakai Artifact Storage Manager untuk membaca dan mempromosikan artefak.
- Node Manager menyediakan data kesehatan, kapabilitas, dan kapasitas worker.
- QC dan approval menjadi gerbang sebelum publishing worker dijalankan.

Untuk alur lengkap, baca [Alur kerja produksi](workflow.md).
