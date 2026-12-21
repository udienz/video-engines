# Arsitektur Video Engines

## 1. Gambaran umum

Video Engines menggunakan pola modular monolith dengan batas domain yang tegas. Tujuannya menjaga sistem tetap mudah dikembangkan dan dioperasikan pada MVP tanpa memecahnya menjadi banyak microservices sebelum ada kebutuhan yang terbukti.

Secara logis, sistem dibagi menjadi Control Plane dan Execution Plane.

## 2. Control Plane

Control Plane mengelola permintaan, data operasional, dan keputusan eksekusi.

Komponen:
- Dashboard sebagai antarmuka pemilik.
- API sebagai batas request, autentikasi, dan operasi domain.
- Orchestrator sebagai pemilik siklus workflow/task.
- Node Manager sebagai sumber inventaris, kesehatan, kapabilitas, dan kapasitas node.
- PostgreSQL sebagai sumber kebenaran operasional.

Control Plane menentukan apa yang harus dikerjakan, kapan task siap, worker mana yang memenuhi syarat, serta bagaimana status dan kegagalan ditangani.

## 3. Execution Plane

Execution Plane menjalankan pekerjaan komputasi.

Komponen:
- Worker Gateway sebagai batas komunikasi dan validasi claim.
- Worker AI, media, quality, dan publishing.
- Runtime worker berbasis Docker/Compose pada MVP, termasuk container iGPU dengan device passthrough terbatas.

Worker dapat diganti selama tetap mematuhi kontrak task, gateway, health, dan artifact. Worker tidak memiliki akses langsung ke PostgreSQL atau Redis.

## 4. Database dan antrean

### PostgreSQL

PostgreSQL adalah sumber kebenaran untuk:
- Definisi workflow dan versi.
- Workflow instance dan task.
- Attempt, lease, generation, dan status.
- Registrasi/metadata worker.
- Approval dan audit.
- Metadata serta referensi artefak.

### Dramatiq dan Redis

Dramatiq menggunakan Redis untuk dispatch asinkron. Pesan antrean adalah sinyal untuk membangunkan worker, bukan sumber status atau assignment otoritatif.

Orchestrator harus memiliki mekanisme dispatch-intent/outbox atau mekanisme setara yang terbukti agar commit database tidak membuat dispatch hilang. Rekonsiliasi berbasis PostgreSQL harus dapat menemukan dan mengirim ulang pekerjaan yang memenuhi syarat.

## 5. Workflow dan DAG

Definisi workflow disimpan sebagai JSONB kanonis dengan versi skema. Tabel node/edge adalah proyeksi turunan untuk query dan scheduling; proyeksi dapat dibangun ulang dari definisi kanonis.

- Definisi yang dipublikasikan immutable.
- Validasi memeriksa acyclicity, ID, referensi, edge, parameter, dan kontrak artefak.
- Versi yang lolos validasi dipublikasikan serta diaktifkan secara atomik untuk instance baru.
- Workflow instance dipatok ke versi saat dibuat.
- MVP mendukung DAG statis, dependensi all-of/AND, maksimum 100 node, 500 edge, dan kedalaman 20.
- Versi definisi yang sudah dipublikasikan dipertahankan tanpa batas waktu pada MVP.
- Dukungan skema saat ini dan dua versi sebelumnya (N-2) menggunakan migrasi deterministik dan berurutan tanpa mengubah payload sumber immutable.

## 6. Penjadwalan worker

Orchestrator menerapkan pemeriksaan keras terlebih dahulu:
1. Kapabilitas wajib dan kompatibilitas versi.
2. Kesehatan dan kesiapan worker.
3. Lease serta generation.
4. Batas konkurensi.
5. Telemetri dan admission sumber daya.
6. Ketersediaan storage dan input artefak.

Setelah lolos, kandidat dapat diberi peringkat berdasarkan ruang sumber daya, beban, lokasi data/cache, kesesuaian perangkat, dan overhead staging/transfer yang terukur.

Preferensi tidak boleh mengalahkan syarat wajib. CPU fallback hanya diperbolehkan jika kontrak task menyatakannya.

## 7. Lease, heartbeat, fencing, dan recovery

Setiap claim/attempt memiliki lease dan generation yang meningkat. Ketika lease kedaluwarsa atau task dipindahkan, generation lama dipagari. Hasil, progres, heartbeat, dan promosi artefak dari generation lama ditolak.

Heartbeat menunjukkan liveness dan membantu lease; heartbeat bukan progres. Progres menunjukkan fase/status dan, bila tersedia secara andal, persentase. Keduanya dilaporkan terpisah.

Retry hanya untuk kegagalan transient yang diklasifikasikan aman dan masih berada dalam batas. Checkpoint/resume hanya dilakukan jika adaptor mendukung checkpoint durable, tervalidasi, dan kompatibel. Selain itu, task dimulai ulang dari input durable.

Kegagalan fatal, tidak aman, berulang, atau kehabisan retry masuk HOLD untuk tindakan manusia.

## 8. Penyimpanan artefak

- NAS: penyimpanan bersama yang tahan lama.
- SSD lokal: workspace, cache, scratch, dan staging per node.
- Google Drive: backup/arsip off-site.
- PostgreSQL: metadata dan referensi, bukan byte media.

Worker melakukan staging input secara lokal, mengeksekusi pekerjaan, memvalidasi output, lalu mempromosikan hasil ke NAS. Render langsung ke mounted cloud drive dilarang.

## 9. Identitas dan akses

MVP adalah single-user/single-owner. Aplikasi memakai authentik OIDC dari `udienz/auth` dengan OIDC client dan session aplikasi tersendiri.

- Jalur LAN dibatasi firewall tetapi tetap memerlukan autentikasi aplikasi.
- Jalur remote menggunakan Cloudflare Tunnel dan Cloudflare Access Free sebagai gerbang tambahan.
- Cloudflare Access dan aplikasi menggunakan OIDC client terpisah.
- Tidak ada port forwarding WAN publik ke origin dashboard/API.
- Jangan mempercayai identity header dari client yang tidak tervalidasi oleh proxy tepercaya.
- RBAC, undangan, administrasi user, kepemilikan kanal, delegasi, dan approval hierarchy ditunda.

## 10. Editorial boundary

Video Engines menyediakan Studio sebagai katalog editorial dan jalur produksi untuk Video dengan `owner = studio`. Video dengan `owner = git` memakai katalog Git Video Editorial dan dapat masuk melalui intake. Satu Video tidak dimiliki kedua katalog sekaligus. Keduanya memakai operasi Video Engines untuk workflow, scheduling, worker, artifact metadata, QC produksi, approval publikasi, dan integrasi publishing.

Pada jalur intake Git, editorial handoff AUTO_ACCEPT tidak sama dengan izin publikasi. Video Engines tetap memvalidasi paket dan menjalankan gerbang approval produksi sendiri.

## 11. Referensi keputusan

- [MVP Job Queue](decisions/mvp-job-queue.md)
- [MVP Storage Model](decisions/mvp-storage-model.md)
- [MVP Worker Runtime](decisions/mvp-worker-runtime.md)
- [MVP Worker Scheduling](decisions/mvp-worker-scheduling.md)
- [MVP Resource Management](decisions/mvp-resource-management.md)
- [MVP Worker Failure and Recovery](decisions/mvp-worker-failure-recovery.md)
- [MVP Task Dependency and Workflow](decisions/mvp-task-dependency-workflow.md)
- [MVP Workflow Lifecycle and Operations](decisions/mvp-workflow-lifecycle-and-operations.md)
- [MVP Identity and Access Model](decisions/mvp-identity-access-model.md)

Dokumen keputusan yang diterima tetap menjadi rujukan normatif ketika detail implementasi dibangun.
