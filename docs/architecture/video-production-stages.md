# Alur Produksi Video per Tahap

Dokumen ini adalah panduan implementasi lintas domain. Setiap tahap memakai kontrak dan artefak teridentifikasi, serta menyerahkan hasil durable ke tahap berikutnya. Rincian state aktual harus cocok dengan kode dan decision records; urutan di bawah adalah model konseptual yang merangkum jalur produksi, bukan workflow universal yang wajib identik untuk setiap deliverable.

Peta arsitektur: [Alur dan modul](video-production-overview.md). Ringkasan pembaca: [Ringkasan Eksekutif](video-production-executive.md).

## 1. Permintaan, definisi editorial, dan preflight

**Tujuan:** mengubah ide/brief yang disetujui menjadi request produksi dengan scope dan parameter jelas.

**Modul:** Studio/dashboard, API, resolver profil/preset, PostgreSQL; intake menerima paket dari Video Editorial/Git bila jalur itu dipakai.

**Masukan:** konsep dan deliverable; naskah/storyboard atau dokumen sumber; bahasa, audiens, format/durasi/rasio/resolusi/codec; kebutuhan aset; tujuan distribusi; profil konfigurasi yang dipilih.

**Keluaran:** request yang tervalidasi, snapshot konfigurasi efektif, identitas Video/Family/versi yang sesuai, dokumen editorial, dan workflow instance atau state terstruktur yang meminta tindakan.

**Prinsip kode:**
- Untuk `owner = studio`, materi editorial disimpan di Studio. Jangan membuat salinan katalog Git untuk Video yang sama; Video dengan `owner = git` tetap mengikuti sumber katalog Git-nya.
- API memvalidasi identitas/revisi, field wajib, referensi, scope owner dan idempotensi sebelum menerima pekerjaan.
- Parameter operasional ditetapkan sebelum implementasi: tipe, default aman, required/nullable, range/format, allowed values, validasi lintas-field/capability, UI edit/reset dan recovery.
- Server adalah otoritas untuk nilai, default, enum dinamis, kapabilitas dan validasi. UI menampilkan error spesifik beserta nilai yang sah dan tindakan berikutnya.
- Snapshot konfigurasi melindungi request lama dari perubahan preset/profil berikutnya; jangan diam-diam mengubah pekerjaan historis.
- Handoff editorial bukan approval publikasi.

## 2. Kebutuhan visual dan pengelolaan aset

**Tujuan:** menyiapkan aset yang tepat untuk tiap kebutuhan scene dan menyerahkan referensi tervalidasi ke produksi/render.

**Modul:** Asset Engine / Visual Asset Studio (domain), Asset Resolver, Asset Factory, katalog/registry aset dan template yang tersedia, worker kapabilitas terkait, Artifact Storage, Studio scene/asset records.

**Alur:**

```text
Scene intent / kebutuhan visual
       ↓
Asset Resolver ── cek aset reusable dan aturan kecocokan
       ├── aset cocok → pilih/ikat sebagai input
       └── aset kurang → Asset Factory (acquire / generate / transform sesuai kapabilitas)
                                   ↓
                         kandidat + provenance
                                   ↓
                     validasi, review/pilihan yang dibutuhkan
                                   ↓
                 Artifact Storage + metadata/version/ref
                                   ↓
                  Resolver mengikat asset ref ke scene
```

**Masukan:** scene dan intent visual, tipe/parameter aset, referensi katalog, batas format/ukuran, provenance/lisensi, kapabilitas yang diperlukan.

**Keluaran:** asset reference durable beserta metadata, digest, relasi pemakaian, dan status validasi/pilihan. Kandidat yang gagal tetap memiliki reason/status yang dapat diperiksa.

**Prinsip kode:**
- Asset Engine adalah modul native Video Engines, bukan service/deployment/database terpisah secara default. Gunakan service layer, API dan persistence yang ada.
- Bedakan *Asset Engine* (domain), *Asset Factory* (mekanisme perolehan/pemrosesan kandidat), *Asset Resolver* (penghubung requirement dan aset), dan *Artifact Storage* (byte/reference). Jangan campur fungsi-fungsi ini dalam satu abstraksi kabur.
- Resolver memakai kontrak deklaratif dan capability aktual, bukan allowlist ide/topik. Missing asset menjadi demand/reason yang dapat ditindaklanjuti, bukan alasan menolak ide video yang sah.
- Reuse hanya versi approved yang cocok terhadap seluruh kriteria kompatibilitas. Jangan memakai aset tak cocok atau primitive lebih rendah sebagai silent fallback. Versi yang di-quarantine/deprecate harus berhenti dipakai dan demand terkait dibuka kembali.
- Asset Studio gate menyimpan waiting reason untuk requirement wajib; pemenuhan demand dapat melanjutkan produksi secara idempoten. Jangan menandai package siap sebelum semua binding yang diperlukan ada.
- Periksa isi berkas; jangan mengandalkan label MIME dari client. Simpan checksum/digest, source/provenance dan lisensi; aturan lisensi ikut menjadi faktor kompatibilitas.
- Byte disimpan melalui Artifact Storage. DB menyimpan requirement, demand, asset version, binding dan state. Binding mematok versi/artefak/hash yang dipakai package; render tidak mengambil ulang dari sumber asal.
- Pemilihan/revisi aset yang mengubah binding render input harus mengubah fingerprint input terkait; edit metadata yang tidak memengaruhi render tidak boleh memicu render ulang.
- Catat asal-usul dan keputusan pemenuhan demand supaya hasil video dapat direproduksi dan diaudit.

**Status:** kapabilitas Asset Studio berkembang menurut gelombang di dokumen Visual Asset Studio. Periksa [plan](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-PLAN.md) dan [execution](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-EXECUTION.md) sebelum menyatakan capability tertentu tersedia atau diterima produksi.

## 3. Penyusunan paket produksi dan render

**Tujuan:** menyatukan materi editorial, scene, aset, suara dan konfigurasi menjadi output video yang sesuai deliverable.

**Modul:** Studio/Orchestrator, render bundle/contracts, Worker Gateway, node-manager/scheduler, worker footage/TTS/render/media, Artifact Storage, renderer yang diumumkan sebagai capability.

**Masukan:** versi workflow, script/scene plan, asset refs, audio/narration refs, musik berlisensi bila dipakai, parameter efektif, batas platform/deliverable.

**Keluaran:** artefak video dan audio terkait yang lengkap dan tervalidasi, manifest/input fingerprint, laporan attempt dan referensi output durable.

**Prinsip kode:**
- API menerima request lalu mengembalikan status; jangan melakukan render/TTS berdurasi panjang dalam request handler.
- Workflow berversi dan instance dipatok pada versi definisi saat dibuat. Validasi DAG dan input/output contracts sebelum scheduling.
- Task mendeklarasikan capability wajib dan kebutuhan resource. Syarat keras mengalahkan ranking worker; jangan menyamakan kemampuan renderer, GPU atau suara dari nama image saja.
- Worker claim melalui Worker Gateway. Dispatch Redis adalah sinyal; worker tetap memvalidasi assignment, attempt, generation dan input.
- Stage input dari Artifact Storage ke scratch node. Jalankan output sementara per attempt, validasi hasil, kemudian promosikan durable. Hanya hasil lengkap yang memenuhi dependensi.
- TTS memakai Libra sesuai kebijakan wajib proyek; narasi tidak dibuat ulang untuk setiap scene bila lifecycle reuse menyatakan suara yang sama dapat digunakan.
- Renderer/template harus berversi dan terverifikasi. Asset declarative tidak boleh menjalankan JavaScript/TypeScript bebas yang tersimpan sebagai data.
- Hanya rerender bila input yang memengaruhi render berubah atau artefak terdahulu tidak valid. Jangan menghapus/menimpa output sukses yang tidak terkait.
- Untuk Studio, Libra adalah kebijakan TTS yang berlaku; cache narasi per-scene hanya aktif bila persistent cache directory dikonfigurasi dan didukung Libra. Ikuti [narration lifecycle](narration-lifecycle.md) untuk perilaku reuse.

## 4. QC dan pemeriksaan teknis

**Tujuan:** memberi temuan yang terhubung ke media tepat dan memudahkan koreksi/peninjauan.

**Modul:** worker media/quality, QC adapter/kontrak, Artifact Storage, API/dashboard, audit.

**Masukan:** artifact reference/digest, profile/check configuration, versi checker dan kebutuhan deliverable.

**Keluaran:** hasil pass/warning/failure dengan daftar pemeriksaan, finding, alasan/reason code, versi checker, waktu dan artefak yang diuji.

**Prinsip kode:**
- QC tidak sama dengan keputusan editorial, approval produksi, atau keberhasilan publikasi.
- Ikuti implementasi repair/quarantine yang ada: kegagalan QC dapat memicu pengulangan produser artefak sesuai repair limit; bila limit habis, artefak dikarantina dan task ditahan. Ini jalur pemulihan yang tercatat, bukan keputusan publikasi.
- Simpan hasil pemeriksaan terhadap identitas artefak, versi checker dan aturan yang tepat. Hasil QC baru tidak menghapus kegagalan sebelumnya karena checker yang sama dapat memakai aturan berbeda.
- Approval normal memerlukan semua hasil QC PASS. Owner dapat memberi QC override secara eksplisit dengan alasan; approval mencatat ID hasil QC tepat yang ditinjau. Hasil QC baru membuat override lama stale dan perlu ditinjau kembali.
- Override tidak mengubah atau menghapus temuan QC. QC dan keputusan approval disimpan terpisah.
- Ikuti [QC, approval, dan publishing handoff](qc-and-approval.md) untuk transisi, reason code, karantina, serta bukti implementasi saat ini.

## 5. Tinjauan, persetujuan, dan publishing handoff

**Tujuan:** memastikan deliverable yang benar dikirim ke destinasi yang benar hanya setelah gerbang yang berlaku dipenuhi.

**Modul:** dashboard/API owner, approval/handoff orchestration, managed destinations/credentials, audit dan rekonsiliasi. Adapter platform belum tersedia; handoff saat ini adalah record. Lihat [status adapter](publishing-adapters.md).

**Masukan:** artefak hasil produksi, metadata untuk destinasi, hasil QC, keputusan owner, destinasi dan status credential.

**Keluaran:** publication record yang terikat artifact dan destination, atau error terstruktur; pengiriman nyata memerlukan adapter yang tersedia.

**Prinsip kode:**
- Approval produksi terpisah dari persetujuan/handoff editorial dan temuan QC. Keputusan append-only mematok satu artifact/SHA-256 dan destination; handoff hanya setelah approval governing yang masih berlaku.
- Untuk publikasi normal, owner menyetujui. Pengecualian `auto_private` hanya untuk destination aktif dengan credential, platform private-capable (saat ini YouTube), QC PASS, brand cocok, tanpa keputusan sebelumnya; sistem memaksa private tanpa jadwal. Jalur ini tidak berlaku pada Video Studio.
- Adapter publikasi belum ada. Jangan menulis seolah record handoff telah mengunggah ke platform atau menyimpan platform identifier.
- Sebelum membuat adapter, inventarisir seluruh field platform dan sepakati apakah/sumber nilai untuk tiap field. Jangan menambah payload diam-diam.
- Credential dikelola sebagai secret, tidak dicetak atau dikembalikan. Kegagalan upload tidak boleh mengubah artefak render valid menjadi seolah hilang atau sukses.

## 6. Retry, pemulihan, dan audit lintas tahap

**Tujuan:** menangani gangguan terdistribusi tanpa hasil stale, duplikasi yang tidak terkendali, atau kehilangan artefak valid.

**Modul:** PostgreSQL, Orchestrator, dispatch/outbox, Worker Gateway, worker adapter, Artifact Storage, notification dan audit.

**Kondisi yang perlu ditangani:** pesan duplikat/terlambat, worker mati, heartbeat/lease lewat, generation lama, storage tidak tersedia, provider limit, task dibatalkan, input berubah, QC baru, upload ambigu.

**Prinsip kode:**
- PostgreSQL menjadi otoritas atas status, attempt, lease, fencing/generation dan keputusan; broker bukan state store.
- Operasi mutasi idempoten dan punya correlation ID/reason code. Duplicate delivery tidak boleh membuat efek samping ganda.
- Lease kedaluwarsa atau reassignment mem-fence worker lama; hasil/progres/heartbeat lama ditolak.
- Retry hanya untuk kegagalan sementara yang dinilai aman, dengan cap/backoff. Jangan retry kegagalan deterministik tanpa memperbaiki sebab.
- Checkpoint/resume hanya bila benar-benar durable dan tervalidasi. Jika tidak, mulai ulang dari input tahan lama dan pertahankan artefak independen yang valid.
- HOLD menjelaskan sebab, konteks, langkah perbaikan, aksi UI yang tersedia dan cara melanjutkan; jangan menjadikan status sebagai dead end.
- Audit perubahan state dan keputusan dalam transaksi yang konsisten; event historis append-only. Log tidak memuat secret.
- Cakup duplicate, late result, worker loss, recovery, invalid contract, capability mismatch, dan state yang sudah punya output dalam tes relevan, selain happy path.

## Peta input-output ringkas

| Tahap | Menerima | Menghasilkan | Penerus |
|---|---|---|---|
| Request | brief dan konfigurasi efektif | request/version tervalidasi | workflow / resolver |
| Aset | kebutuhan scene + capability | asset refs durable, provenance, status | package/render |
| Render | scene, asset refs, script/audio, profile | video/audio + fingerprint + manifest | QC |
| QC | output ref + aturan pemeriksaan | findings yang terikat artefak | owner review |
| Approval | render, QC, metadata, destination | keputusan terotorisasi dan snapshot | publishing |
| Publikasi | approval + payload adapter + credential | publication outcome/reconciliation ref | owner dan inventory |
| Recovery | state, attempt, evidence dan reason | retry/HOLD/reassignment tanpa stale write | tahap yang terdampak |

## Referensi normatif

- [Peta Arsitektur Produksi Video](video-production-overview.md)
- [Alur kerja produksi](../workflow.md)
- [Input dan output](../inputs-and-outputs.md)
- [Komponen repositori](../components.md)
- [Studio architecture](studio.md)
- [Narration lifecycle](narration-lifecycle.md)
- [Publishing adapters](publishing-adapters.md)
- [Visual Asset Studio plan](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-PLAN.md)
- [Visual Asset Studio execution](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-EXECUTION.md)
