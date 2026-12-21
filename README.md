# Video Engines

Video Engines adalah platform operasional untuk mengelola siklus produksi video: menerima permintaan produksi, menyusun dan menjalankan workflow, menjadwalkan worker, memproses media, menyimpan artefak, melakukan pemeriksaan kualitas, meminta persetujuan manusia, dan meneruskan hasil ke proses publikasi.

Repositori ini **bukan renderer khusus YouTube Shorts**. Platform dirancang agar dapat menangani berbagai durasi, rasio aspek, format konten, mesin render, dan kanal distribusi. Durasi, resolusi, codec, rasio aspek, bahasa, dan tujuan distribusi ditentukan pada tingkat deliverable/job.

Kode milik repositori ini berlisensi MIT; komponen pihak ketiga tetap memakai lisensinya
masing-masing. Rincian dan hasil audit ada di [Licence of This Repository](docs/decisions/public-licence.md).

> **Status repositori:** Milestone 0 sampai 5 selesai; M6, M7, dan M8 sudah dikerjakan di sisi perangkat lunak tetapi menunggu bukti di host. Keberadaan dokumen atau folder belum berarti seluruh fitur sudah tersedia sebagai kode yang dapat dijalankan. Lihat [Implementation Roadmap](docs/implementation-roadmap.md).

## Mulai membaca

Jika baru mengenal proyek ini, ikuti urutan berikut:

0. [Production Installation Guide](INSTALL.md): from a fresh Linux host to the production stack, with the MVP acceptance checklist.
1. [Getting Started](docs/getting-started.md): tujuan platform, prasyarat, status saat ini, dan cara memahami proyek ini.
   Untuk menjalankan kode: [Lingkungan Developer](docs/development.md).
2. [Visualisasi sistem](docs/visualizations/README.md): topologi, komponen, pipeline, DAG, lifecycle, dan deployment dalam diagram.
3. [Komponen repositori](docs/components.md): fungsi folder dan tanggung jawab setiap komponen.
4. [Alur kerja produksi](docs/workflow.md): perjalanan satu permintaan produksi dari intake sampai publikasi.
5. [Input dan output](docs/inputs-and-outputs.md): data yang diterima, hasil setiap tahap, dan batas tanggung jawab.
6. [Arsitektur](docs/architecture.md): Control Plane, Execution Plane, penyimpanan, antrean, dan keamanan.
7. [Deployment Readiness Package](docs/runbooks/deployment-readiness-package.md): prasyarat host, Compose, secrets, storage, backup/restore, rollback, dan checklist MVP.

## Tanggung jawab platform

Video Engines mengelola:

- Dashboard dan API.
- Orkestrasi job, workflow, task, dan status operasional.
- Registrasi node, gateway worker, penjadwalan, serta eksekusi.
- Integrasi pemrosesan media dan rendering.
- Artifact Storage Manager dan adaptor penyedia penyimpanan.
- Quality control (QC), integrasi persetujuan, dan adaptor publikasi.
- Deployment, observabilitas, backup, pemulihan, dan runbook operasional.

Video dapat dimiliki Studio (`owner = studio`) atau katalog Git Video Editorial (`owner = git`), tidak keduanya sekaligus. Studio menyediakan jalur mandiri untuk membuat dan mengelola Video tanpa checkout atau layanan dari repositori lain. Jalur Git memakai kontrak dan referensi untuk integrasi dengan [udienz/video-editorial](https://github.com/udienz/video-editorial); jangan membuat salinan kedua untuk Video yang sama.

## Peta repositori

| Folder | Tanggung jawab |
|---|---|
| [`apps/`](apps/) | Aplikasi yang digunakan manusia, terutama dashboard |
| [`services/`](services/) | API dan layanan Control Plane |
| [`workers/`](workers/) | Komponen eksekusi yang dapat diganti atau ditambah |
| [`packages/`](packages/) | Kontrak, skema, adaptor, dan pustaka bersama |
| [`infrastructure/`](infrastructure/) | Deployment, jaringan, monitoring, dan backup |
| [`config/`](config/) | Contoh konfigurasi aman dan skema; bukan tempat menyimpan rahasia |
| [`docs/`](docs/) | Arsitektur, keputusan, workflow, panduan, dan runbook |
| [`tests/`](tests/) | Pengujian unit, integrasi, kontrak, pemulihan, dan end-to-end |
| [`scripts/`](scripts/) | Utilitas pengembangan, validasi, migrasi, dan pemeliharaan |

## Prinsip arsitektur

1. **Modular monolith terlebih dahulu.** Batas domain harus jelas sebelum mempertimbangkan pemisahan menjadi microservices.
2. **Control Plane dan Execution Plane dipisahkan.** Pengelolaan workflow dan status tidak dicampur dengan proses render atau pemrosesan media.
3. **PostgreSQL adalah sumber kebenaran operasional.** Status job, task, node, approval, dan metadata artefak disimpan di sana.
4. **Identitas artefak tidak bergantung pada mesin.** Kontrak lintas-node menggunakan artifact ID dan object key, bukan path absolut pada komputer tertentu.
5. **Worker dapat diganti.** Worker berkomunikasi melalui API/kontrak yang terdokumentasi dan tidak mengakses PostgreSQL atau Redis secara langsung.
6. **Dramatiq + Redis untuk pengiriman task.** Redis menjadi perantara dispatch asinkron; PostgreSQL tetap menjadi sumber kebenaran status, lease, retry, dan pemulihan. Lihat [MVP Job Queue](docs/decisions/mvp-job-queue.md).
7. **Eksekusi harus idempoten dan dapat dipulihkan.** Lease, heartbeat, fencing/generation, retry terbatas, checkpoint/resume bila didukung, dan rekonsiliasi melindungi pekerjaan terdistribusi. Kegagalan fatal, tidak aman, berulang, atau kehabisan retry masuk ke HOLD untuk pemeriksaan manusia. Lihat [MVP Worker Failure and Recovery](docs/decisions/mvp-worker-failure-recovery.md).
8. **Publikasi memiliki gerbang persetujuan manusia.** Hasil tidak boleh dipublikasikan sebelum persetujuan yang dikonfigurasi terpenuhi. Satu-satunya pengecualian: unggahan otomatis sebagai private ([Automatic Private Publishing](docs/decisions/mvp-automatic-private-publishing.md), sudah diimplementasikan dan mati sampai pemilik menyalakan `auto_private` pada sebuah destinasi).
9. **Penyimpanan bersifat hibrida.** NAS menjadi penyimpanan artefak bersama yang tahan lama; SSD lokal menjadi workspace/cache/scratch per node; Google Drive menjadi tujuan backup/arsip off-site. PostgreSQL menyimpan metadata, bukan byte media. Jangan render langsung ke filesystem cloud drive. Lihat [MVP Storage Model](docs/decisions/mvp-storage-model.md).
10. **Inti platform netral terhadap platform distribusi.** Durasi, rasio aspek, codec, dan tujuan distribusi adalah parameter job/deliverable, bukan asumsi global.
11. **MVP satu pemilik, siap dikembangkan untuk banyak pengguna.** Satu akun pemilik menggunakan layanan authentik OIDC yang sudah ada di [udienz/auth](https://github.com/udienz/auth). Akses LAN dan remote tetap memerlukan autentikasi aplikasi; akses remote juga melewati Cloudflare Access Free. Administrasi multi-user, RBAC, undangan, kepemilikan per kanal, delegasi, dan hierarki approval ditunda. Lihat [MVP Identity and Access Model](docs/decisions/mvp-identity-access-model.md).
12. **Runtime worker hibrida yang terkendali.** Docker Compose menjadi pilihan default MVP untuk Control Plane dan worker. Worker iGPU tetap berada di container dengan device passthrough terbatas. Worker native host hanya pengecualian jika ada kebutuhan kompatibilitas yang terbukti. Lihat [MVP Worker Runtime](docs/decisions/mvp-worker-runtime.md).
13. **Penjadwalan worker berbasis kapabilitas.** Task menyatakan kapabilitas yang dibutuhkan; worker mengiklankan kapabilitas dan kapasitas yang telah divalidasi. Orchestrator hanya memilih worker yang memenuhi syarat. Lihat [MVP Worker Scheduling](docs/decisions/mvp-worker-scheduling.md).
14. **Pengelolaan sumber daya hibrida.** Batas konkurensi keras digabungkan dengan pemantauan CPU, memori, dan akselerator/perangkat yang relevan. Telemetri dapat membatasi penerimaan task, tetapi tidak boleh melampaui batas keras. Lihat [MVP Resource Management](docs/decisions/mvp-resource-management.md).
15. **Pemilihan worker dengan batas tegas.** Setelah pemeriksaan kapabilitas dan sumber daya, Orchestrator memberi peringkat worker berdasarkan ruang sumber daya, beban, kedekatan data, dan kesesuaian perangkat. Skor tidak boleh mengalahkan syarat wajib. Lihat [MVP Worker Selection Algorithm](docs/decisions/mvp-worker-selection-algorithm.md).
16. **Prioritas dengan pencegahan kelaparan task.** Task yang memenuhi syarat diurutkan berdasarkan prioritas dan aging. Task yang sedang berjalan tidak diputus hanya karena ada task lebih penting. Lihat [MVP Task Priority and Fairness](docs/decisions/mvp-task-priority-fairness.md).
17. **Kontrol task MVP hanya pembatalan.** Pemilik dapat membatalkan task antre maupun berjalan. Pembatalan task berjalan bersifat kooperatif dan tercatat; pause/resume ditunda. Lihat [MVP Task Cancellation](docs/decisions/mvp-task-cancellation.md).
18. **Batas waktu sesuai kelas task.** Durasi eksekusi maksimum diatur terpusat dan ditentukan melalui benchmark. Timeout menggunakan protokol pembatalan yang tahan pemulihan dan tidak otomatis berarti retry. Lihat [MVP Task Timeout Policy](docs/decisions/mvp-task-timeout-policy.md).
19. **Pelaporan progres yang jujur.** Fase/status adalah informasi dasar. Persentase hanya ditampilkan jika adaptor menyediakan sinyal yang dapat dipercaya; heartbeat dilaporkan terpisah. Lihat [MVP Task Progress Reporting](docs/decisions/mvp-task-progress-reporting.md).
20. **Workflow tervalidasi dan berversi.** PostgreSQL menyimpan definisi DAG kanonis sebagai JSONB serta proyeksi node/edge relasional yang dapat dibangun ulang. Versi yang lolos validasi struktural dan kontrak dipublikasikan serta diaktifkan secara atomik untuk instance baru. Instance yang sudah dibuat tetap terpaku pada versi asal. Versi workflow yang telah dipublikasikan dipertahankan tanpa batas waktu pada MVP. Lihat [MVP Task Dependency and Workflow](docs/decisions/mvp-task-dependency-workflow.md) dan [MVP Workflow Lifecycle and Operations](docs/decisions/mvp-workflow-lifecycle-and-operations.md).

## Status implementasi

Lihat [Implementation Roadmap](docs/implementation-roadmap.md) untuk status milestone, hasil reconnaissance, gap yang terverifikasi, dan kriteria penyelesaian. Status hanya dinaikkan berdasarkan bukti kode, tes, konfigurasi, dan dokumentasi.

## Sumber keputusan dan implementasi

- [Decision records](docs/decisions/README.md) adalah sumber keputusan arsitektur MVP.
- [Implementation Guide](IMPLEMENTATION_GUIDE.md) mengatur urutan dan disiplin implementasi.
- [AGENTS.md](AGENTS.md) berisi aturan kerja agen coding.
- [UI Design Guardrails](UI-DESIGN-RULES.md) menetapkan aturan desain UI berdasarkan kontrak backend, nilai valid, dan batasan sistem.
- [GitHub milestones](https://github.com/udienz/video-engines/milestones) dan [issues](https://github.com/udienz/video-engines/issues) adalah roadmap dan daftar pekerjaan. Issue yang tertutup bukan bukti; buktinya ada di [Implementation Roadmap](docs/implementation-roadmap.md).

Jika dokumen bertentangan, ikuti hierarki sumber kebenaran di Implementation Guide dan laporkan konflik yang belum terselesaikan. Jangan mengubah keputusan yang sudah diterima secara diam-diam.

## Repositori terkait

- [Video Editorial](https://github.com/udienz/video-editorial): katalog sumber untuk Video dengan `owner = git`; bukan prasyarat bagi Video yang dimiliki Studio.
- [udienz/auth](https://github.com/udienz/auth): layanan identitas authentik OIDC.

## Status

Milestone 0 sampai 5 selesai. Milestone 6 sampai 8 berjalan: kodenya ada dan diuji di CI, sedangkan uji NAS, backup off-site, login di host, hardware pemilik, dan rilis belum ada. Status implementasi terperinci ada di [Implementation Roadmap](docs/implementation-roadmap.md). Diagram arsitektur dan folder rancangan tidak boleh dianggap sebagai fitur yang sudah berjalan.

Active handover for the current Studio work: [HANDOVER.md](HANDOVER.md).
