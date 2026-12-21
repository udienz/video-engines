# Peta Arsitektur Produksi Video

Dokumen ini adalah peta lintas tahap bagi pengembang Video Engines. Gunakan [dokumen tahap](video-production-stages.md) untuk detail input/output dan prinsip implementasi. Rincian operasional dan status implementasi tetap mengikuti kode, kontrak, decision records, serta [alur kerja](../workflow.md). Diagram di sini menunjukkan hubungan logis, bukan jumlah proses/container.

## Ruang lingkup dan otoritas

```text
Katalog sesuai pemilik Video              Video Engines
(Studio atau Video Editorial/Git;           (request, workflow, aset operasional,
 materi/handoff bila diperlukan) ─────────→ worker, QC, approval, publikasi)
                                               │
                    PostgreSQL: state operasional dan referensi
                    Artifact Storage: byte aset dan media tahan lama
                    Redis: sinyal dispatch, bukan status otoritatif
```

Video Engines dapat menjalankan Video yang dikelola langsung di Studio maupun menerima paket dari katalog Git Video Editorial. Untuk `owner = studio`, Studio menyimpan definisi editorial; untuk `owner = git`, repo Video Editorial menjadi sumber katalog dan dapat mengirim handoff melalui intake. Satu Video hanya dimiliki satu katalog. Bila handoff editorial digunakan, AUTO_ACCEPT tidak menggantikan validasi intake atau approval produksi.

## Alur end-to-end

```mermaid
flowchart TD
    E[Studio atau katalog Git: materi editorial / handoff bila ada] --> S[Studio / API: request dan validasi]
    S --> DB[(PostgreSQL: request, workflow, task, audit)]
    S --> W[Orchestrator: workflow dan dependensi]
    W --> AR[Asset Resolver: petakan kebutuhan visual scene]
    AR --> AF[Asset Factory: cari, hasilkan, olah kandidat]
    AF --> AS[Asset Storage: aset valid dan referensi]
    AS --> AR
    AR -->|asset refs + scene plan| W
    W --> D[Scheduling dan dispatch]
    D --> R[Redis / Dramatiq: sinyal task]
    R --> G[Worker Gateway: claim dan validasi attempt]
    G --> X[Worker: footage, TTS, render, media, QC]
    X --> AST[Artifact Storage: validasi dan promosi output]
    AST --> G
    G --> W
    W --> Q[QC findings terkait artefak]
    Q --> H[Pemilik: tinjau dan keputusan approval]
    H --> P[Publication handoff record]
    P -. adapter belum tersedia .-> T[Platform tujuan]
    P --> DB
    X -. heartbeat, status, error .-> G
    W -. audit, retry, recovery .-> DB
```

Visual Asset Studio merupakan modul native di Video Engines. Implementasi aktual yang terdokumentasi mencakup visual requirements, resolver dengan urutan reuse approved version → pending demand → new demand, gate paket yang menunggu requirement wajib, dan frozen binding yang mematok versi/artefak/hash. Resolver tidak memakai aset inkompatibel atau primitive berkualitas lebih rendah sebagai pengganti diam-diam. Asset Factory adalah mekanisme untuk memperoleh atau membuat kandidat, bukan komponen layanan terpisah. Capability Factory/provider tertentu harus diperiksa pada plan dan execution map; diagram tidak menyiratkan semuanya tersedia. Lihat [rencana induk](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-PLAN.md), [execution map](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-EXECUTION.md), dan [kontrak Studio yang diterapkan](studio.md#built-in-s13-visual-requirements-demands-and-frozen-bindings).

## Lapisan dan relasi modul

### Control Plane

- **Dashboard**: antarmuka pemilik untuk membuat request, melihat state, memperbaiki kondisi, meninjau artefak/QC dan mengambil keputusan. Bukan sumber state kedua.
- **Studio/API**: autentikasi, otorisasi, kontrak request, operasi domain Studio dan akses baca/tulis yang sah. Request handler tidak melakukan pekerjaan media panjang.
- **Orchestrator**: pemilik siklus workflow/task. Memeriksa dependensi, readiness, assignment, lease, retry, timeout, pembatalan, approval gate dan rekonsiliasi.
- **Node Manager**: inventaris node, kesehatan, versi, kapabilitas dan kapasitas tervalidasi; menjadi input eligibility bagi scheduler.
- **Asset Engine**: kemampuan Studio yang mengelola alur aset visual. Ia mengikuti batas modul yang sama: API/service layer, kontrak, persistence dan worker yang sudah ada; bukan sistem terpisah secara default.
- **PostgreSQL**: sumber kebenaran operasional untuk request, definisi/version workflow, instance/task/attempt, approval, audit, metadata dan referensi artefak.

### Execution Plane

- **Worker Gateway**: batas autentikasi, claim assignment, heartbeat/progres, hasil/kegagalan dan penolakan hasil generation lama.
- **Worker**: pelaksana task terisolasi, misalnya footage, TTS, render, media QC atau publishing. Worker tidak mengakses PostgreSQL maupun Redis langsung.
- **Dramatiq + Redis**: pengiriman sinyal asynchronous. Pesan bisa terduplikasi atau terlambat; claim dan state otoritatif tetap diperiksa lewat gateway dan PostgreSQL.
- **Artifact Storage Manager**: abstraksi provider-neutral untuk upload, staging, validasi, promosi dan referensi artefak. Storage menampung byte; database menampung metadata/referensi.

### Visual Asset Studio di dalam workflow

Asset Engine bukan pengganti Artifact Storage dan bukan generator tunggal. Relasi tanggung jawabnya:

1. Scene/brief menyatakan **kebutuhan visual** melalui kontrak deklaratif.
2. **Asset Resolver** menyelesaikan kebutuhan terhadap aset terkurasi, kandidat yang ditemukan, atau pekerjaan pemrosesan/generasi yang dibutuhkan.
3. **Asset Factory** menjalankan mekanisme pencarian/pembuatan/transformasi yang tersedia sebagai task/kapabilitas yang tercatat. Hasil kandidat belum otomatis menjadi aset yang diterima.
4. Versi aset hanya bisa dipakai ulang bila lolos kompatibilitas kebutuhan (kategori, features/actions, projection, factuality, format, style, license dan validasi). Candidate baru harus melewati keputusan yang diperlukan sebelum menjadi approved version.
5. Byte disimpan lewat Artifact Storage; requirement, demand, asset version dan relasi scene/Video/Family disimpan sebagai metadata dengan batas kepemilikan yang jelas.
6. Saat gate paket lolos, Studio membekukan `visual_binding` yang mematok versi, artefak, digest dan file. Materialize menyalin byte terikat ke input runner; render tidak mengambil ulang dari sumber eksternal.
7. Demand terpenuhi dapat melanjutkan Video yang menunggu secara idempoten. Versi yang dikarantina/dideprekasi membuka kembali kebutuhan terkait; perubahan pada versi terikat menjadi bagian dari input package/render.

Prinsip Asset Studio yang telah dirumuskan mencakup *Any Video Idea*, *Quality First* dan *Reuse First*: ketiadaan aset katalog tidak boleh menjadi penolakan konten yang sah; jangan diam-diam mengganti intent visual dengan primitive yang lebih rendah kualitasnya. Fitur lanjutan tetap dibatasi kemampuan yang nyata pada renderer dan worker. Lihat plan/execution docs untuk status aktual, bukan menganggap seluruh roadmap tersedia.

## Jalur data dan kontrak

```text
Request / handoff
  → workflow instance (versi terkunci)
  → task input refs + parameter efektif
  → assignment (attempt + generation + lease)
  → staged input di workspace lokal
  → output sementara per attempt
  → validasi dan promosi durable
  → artifact reference + metadata
  → hasil QC dan approval
  → publication record (platform adapter belum tersedia)
```

- Kontrak API, event, task dan artifact harus berversi serta menjaga kompatibilitas producer/consumer.
- Pesan antrean berisi identitas dan instruksi minimum; bukan byte media, secret atau path absolut host.
- Artefak yang digunakan task berikutnya harus lengkap, tervalidasi dan durable.
- Worker dapat ditempatkan di node berbeda. Input remote di-stage ke scratch worker; jangan render ke mount Google Drive.
- Antrean tidak menyimpan satu-satunya salinan status; dispatch yang hilang/duplikat dipulihkan lewat rekonsiliasi sumber kebenaran.

## Invariant untuk perubahan kode

| Invariant | Dampak desain implementasi |
|---|---|
| Otoritas server | UI menampilkan dan memvalidasi nilai dari kontrak/config/capability server. Jangan menyalin enum, limit atau default bisnis secara independen. |
| Batas domain | Studio memiliki definisi editorial untuk `owner = studio`; Video Editorial memiliki katalog Git untuk `owner = git`. Video Engines menangani operasi produksi untuk keduanya tanpa membuat dua katalog bagi satu Video. |
| Batas worker | Worker hanya lewat Gateway/contracts; tidak membuat query database/broker sendiri. |
| State vs delivery | DB menentukan status dan lease; Redis hanya delivery. Rancang outbox/rekonsiliasi agar dispatch dapat diulang. |
| Durable artifacts | Pakai artifact ID/ref/digest; promosi atomik setelah validasi, bukan path lokal yang dianggap hasil final. |
| Distributed execution | Claim, heartbeat, expiry, fencing/generation, idempotensi, stale-result rejection dan batas retry harus konsisten. |
| Recoverability | Setiap HOLD/penolakan punya reason code, konteks, langkah pemulihan dan resume yang mempertahankan artefak valid. |
| Auditability | State transition dan keputusan append-only, beralasan, berkorelasi, serta terkait versi dan artefak. Jangan log rahasia. |
| QC tidak sama dengan approval | Failure severity dapat memicu repair atau quarantine. Approval normal memerlukan semua QC PASS; override owner mencatat reason dan exact QC IDs, lalu stale bila ada QC baru. |
| Publikasi terotorisasi | Saat ini approval/handoff dicatat, tetapi publishing adapter belum ada. `auto_private` yang diimplementasikan hanya untuk destinasi tertentu, hanya YouTube private tanpa jadwal, dan bukan untuk Video Studio. Jangan menyatakan upload platform sudah tersedia. |
| Status jujur | Pisahkan rancangan, implemented, tested, host-validated dan production-accepted. Jangan menyimpulkan dari folder/dokumen saja. |

## Batas kegagalan dan pemulihan

| Kegagalan | Respons arsitektural |
|---|---|
| Request/kontrak tidak valid | Tolak secara terstruktur sebelum membuat pekerjaan; tunjuk field dan cara koreksi. |
| Tidak ada aset yang cocok | Resolver mengembalikan kebutuhan/kandidat/aksi lanjut yang nyata; jangan diam-diam mengganti intent atau menolak ide sah hanya karena katalog kosong. |
| Factory/tool/provider gagal | Catat task, attempt, provider/tool version, reason code dan status; retry hanya bila aman dan terbatas. |
| Worker hilang/lease kedaluwarsa | Pagari generation lama; scheduler boleh meng-assign ulang sesuai kebijakan. Hasil lama tidak boleh menimpa hasil baru. |
| Storage gagal | Jangan menandai output durable; simpan status pemulihan dan jangan lepaskan dependensi downstream. |
| QC gagal | Repair produser sesuai limit; setelah limit habis, karantina dan HOLD. Approval normal memerlukan PASS; owner dapat memberi override beralasan pada ID QC tepat, yang menjadi stale bila ada hasil baru. Lihat [kebijakan dan implementasi QC](qc-and-approval.md). |
| Approval tidak ada | Jangan handoff publikasi; tampilkan tindakan owner yang sah. |
| Upload ambigu/gagal | Simpan outcome dan correlation; rekonsiliasi platform bila dukungan ada. Jangan mengklaim sukses atau menghapus output render tervalidasi. |

## Peta referensi

- [Ringkasan eksekutif](video-production-executive.md)
- [Alur dan prinsip per tahap](video-production-stages.md)
- [Alur kerja produksi](../workflow.md)
- [Komponen repositori](../components.md)
- [Arsitektur sistem](../architecture.md)
- [Visualisasi sistem](../visualizations/README.md)
- [Studio architecture](studio.md)
- [Data model](data-model.md)
- [Narration lifecycle](narration-lifecycle.md)
- [Keputusan publishing auto-private](../decisions/mvp-automatic-private-publishing.md)
- [Visual Asset Studio plan](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-PLAN.md)
- [Visual Asset Studio execution](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-EXECUTION.md)
