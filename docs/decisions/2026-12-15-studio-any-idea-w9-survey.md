# Studio untuk ide apa pun: survei dan rancangan W9

- Status (16 Desember 2026): implemented, not yet accepted.
  - Survei read-only selesai.
  - Rancangan dijalankan sebagai `compose@1`: engines #413 (merge 11888487), editorial #209 (merge 921cf62), perbaikan Webpack cache #414 (merge 356ea15), endpoint held-tasks dan UI #415 (merge 1a576a0), dokumen #416 (merge c8d486b), perbaikan serializer editorial #210 (merge 09:05 UTC).
  - Kapabilitas compose@1 online di produksi Dell, diperiksa Codex 1:2.0 (16 Desember 2026).
  - Develop `61a362b0-e07e-4c1a-8f41-2ea10f0d8e66` terbukti memakai compose@1: attempt `a8381260-b427-4700-840e-691407f92e29`, `scenes.json` v1, 23 dari 29 shot memakai compose@1.
  - Belum diterima: render `61a362b0` gagal karena worker menolak field pada shot compose@1; perbaikannya di engines #417 (draft, belum merge). QC belum berjalan. Kriteria penerimaan di bagian bawah dokumen belum terpenuhi.
  - Keputusan bagian 6 (satu kompositor per bundle atau template per adegan) masih terbuka; compose@1 dipakai sebagai satu kompositor per bundle.
- Basis kode: Video Engines `e272d173` dan Video Editorial `13cde927`; rencana dibaca dari `claude-project` `origin/main` `f52222da` pada 2026-12-15.
- Tidak ada kode aplikasi, data produksi, atau artefak video yang diubah. Kondisi produksi tidak diperiksa ulang karena lock deployment 2D masih `IN_PROGRESS`; hasil historis di bawah berasal dari laporan 14 Desember.

## Temuan survei

### Batas aktor, lingkungan, dan template

| Lokasi | Kondisi pada basis survei | Dampak |
|---|---|---|
| Editorial `scripts/build_bundle.py` | `STORY_ENVIRONMENTS` berisi 11 lingkungan; `STORY_ACTIONS` mendefinisikan aksi bagi enam aktor. Pasangan Timun Mas/Buto Ijo hanya sah di `forest` atau `rice-fields`. | Cerita yang memakai aktor, aksi, atau lingkungan lain gagal saat bundling, walaupun isinya layak secara editorial. |
| Engines `workers/render/src/ve_worker_render/bundle.py` | Mengulang allowlist aktor/aksi; `TOBA_ENVIRONMENTS` menambah sembilan lingkungan tetap. `story-run-2.5d@1` hanya menerima Timun Mas/Buto Ijo, dua lingkungan, dan aksi per kalimat. | Kontrak producer dan worker diduplikasi dan dapat berbeda; template 2.5D masih khusus Timun Mas. |
| Engines `services/api/src/ve_api/studio/animation.py` | `scene-deck@1` memvalidasi satu template yang sama untuk seluruh bundle animasi. | Bundle campuran ditolak. Ini sesuai batas v5 saat ini, tetapi menghalangi komposisi per adegan bila W9 membutuhkannya. |
| Engines `services/api/src/ve_api/studio/handoff.py` dan Editorial `scripts/build_bundle.py` | Handoff memilih `production-render-animation` untuk `cartoon-2d` dan `production-render-3d` untuk `full-3d`; tidak ada pemetaan `cartoon-2.5d` pada dispatch itu. Builder Editorial pada main belum mengeluarkan `story-run-2.5d@1`. | Kapabilitas 2.5D saja belum membuktikan alur end-to-end. W9 perlu merekonsiliasi batas W7 dan membuktikan dispatch/paket 2.5D sebelum menyatakan format itu didukung. |
| Engines `bundle.py` dan `SceneDeck.tsx` | Scene deck 2D menerima delapan primitif tetap, 1–40 elemen pada kanvas 360×640, warna dan gerak yang dibatasi; markup, URL dan aset eksternal bebas tidak diterima. | Scene deck dapat menggambar diagram 2D generik, tetapi bukan ruang 2.5D atau adegan Full 3D. Batas ini melindungi worker dari input eksekutabel. |
| Engines `docs/architecture/render-bundle.md` dan worker | Full 3D menggunakan schema v6 dan tujuh template terdaftar: `phone_mockup@1`, `city_blocks@1`, `wave_field@1`, `orbit_object@1`, `exploded_assembly@1`, `phyllotaxis@1`, dan `solar_system@1`. GLB harus terdaftar, hash cocok, dan geometri valid; paling banyak 12 model berbeda per bundle. | Katalog saat ini berisi komposisi tertentu, bukan representasi umum untuk setiap cerita. |

### Arti batas bundle v4

Render bundle v4 adalah v3 ditambah objek `music` opsional di tingkat bundle. File musik dibatasi 20 MiB dan 1–600 detik, wajib berlisensi, dengan `gain_db` -40 sampai -6 dan `duck` opsional. v4 bukan format scene animasi. Animasi memakai schema v5; template 3D memakai schema v6. Worker animasi menerima v5, sementara jalur 3D memakai v6. Batas umum saat ini mencakup 40 adegan, 400 shot, 200 gambar berbeda, 20 klip, dan 12 model.

Kesimpulan: W9 harus mempertahankan makna dan kompatibilitas bundle v4. Perubahan payload yang tidak sesuai v4 harus memakai kontrak/template berversi yang tepat; jangan menyisipkan data 2.5D/3D ke objek musik atau mengubah arti bundle lama.

### Hold, reject, dan kegagalan yang relevan

| Tahap | Kode/perilaku yang ditemukan | Relevansi W9 |
|---|---|---|
| Permintaan/preflight | `studio.visual_conflict` menolak request sebelum dibuat ketika gaya yang dipilih tidak tersedia menurut capability worker. | Ini adalah kondisi layanan/worker. Tetap perlu alasan dan retry yang jelas; jangan menyamarkannya sebagai kurangnya kosakata visual. |
| Develop/editorial | Task dapat berakhir `needs_human` jika hasil yang diminta belum dibuat. Contoh 14 Desember ada di bawah. | Kekurangan template/aktor/aksi harus diatasi pipeline, bukan dijadikan dead end bagi request. |
| Gate paket | `gate.pre_handoff_failed` menahan Video jika laporan editorial atau pemeriksaan server tidak lolos. | Gate QC dan integritas tetap berlaku setelah W9. |
| Handoff animasi | `studio.animation_2d_disabled`, `studio.animation_bundle_incompatible`, `studio.animation_template_unavailable`, dan `studio.animation_workflow_unavailable`; alur yang sama juga dapat menahan karena `studio.credential_missing`, blocker destinasi, `intake.rejected`, atau `UnexpectedAssetsError.code`. | W9 menargetkan ketidakcocokan isi/teknik. Worker offline, workflow tidak terpasang, kredensial, destinasi, dan penolakan intake tetap blocker operasional yang harus terlihat dan dapat dipulihkan. |
| Render | Parser memetakan bundle/parameter tidak valid ke `render.bundle_invalid`; worker animasi memberi `render.animation_story_required` untuk template yang tidak didukung. Worker 3D dan worker biasa memiliki guard `render.three_d_required` / `render.three_d_worker_required`; renderer yang tidak tersedia dan durasi berlebih juga ditolak. | Kompiler editorial perlu menghasilkan kontrak yang valid sebelum handoff. Guard keamanan, pemilihan worker, durasi, dan QC tidak boleh dilewati. |

Di luar kode stabil tersebut, nilai reason dari worker/editorial disimpan pada task dan dapat beragam. Pencarian ini mencakup jalur visual Studio dari preflight sampai render, bukan semua HOLD generik scheduler yang tidak terkait gaya visual.

### Permintaan yang tercatat pada 14 Desember

Sumber: `project/video-studio/LAPORAN-KARTUN-3D-2026-12-14.md`, yang menyatakan pemeriksaan PostgreSQL produksi bersifat read-only pada tanggal tersebut.

| Request | Bukti historis | Makna untuk W9 |
|---|---|---|
| `025fe47a-d715-4b4d-8739-90466007af4d` (Jaka Linglung/Bledug Kuwu) | Request diterima dan develop `Succeeded`; workflow Indonesia Shorts `CANCELLED`, Inggris Shorts dan Indonesia Long `SUCCEEDED`. Storyboard Indonesia Shorts menyebut gambar diam dengan slow push, tanpa animasi karakter. | Ini bukan status HOLD/reject pada bukti tersebut, tetapi penyelesaian yang tidak memenuhi maksud animasi. Jangan menghitung `SUCCEEDED` sebagai bukti visual yang benar. |
| `28fc048f-ed11-4fbc-9bae-c54129cea0a9` (Timun Mas/Buto Ijo) | Request diterima; develop `HOLD`, satu attempt, `needs_human`. Catatan menyebut animasi wajib belum dibuat, Studio mode tidak merender, dan hanya ada paket 18 gambar diam sekitar 61 detik. Brief vertikal sekitar 60 detik juga bertentangan dengan preset horizontal 600 detik. | Akar masalah mencakup kemampuan animasi dan konflik format/durasi. W9 perlu mempertahankan intent format selain menutup kekurangan template. Jangan render ulang Timun Mas. |

Bukti di atas historis, bukan status runtime sekarang. Catatan `.claude-notes/studio-rejects.md` pada central `origin/main` juga mencatat request sains `7b069ee4` ditahan pada 15 Desember karena `story-run@1` hanya mengenal cast/lingkungan tetap; W8 menambahkan `scene-deck@1`. Acceptance request sains dari record tersimpan tetap tugas setelah deployment dan tidak diuji dalam survei ini.

## Rancangan untuk ditinjau

1. Pertahankan `story-run@1`, `story-run-2.5d@1`, `timun-mas-chase@1`, scene-deck 2D, dan bundle v4 sebagai kontrak kompatibilitas. Jangan memperluas allowlist lama satu nama/aksi setiap kali ada cerita baru.
2. Buat jalur komposisi berversi untuk adegan 2.5D/Full 3D dari deskripsi deklaratif: narasi dan timing, objek/aktor, transformasi/aksi, lingkungan, kamera, serta aset opsional yang dirujuk berdasarkan hash. Gunakan bentuk data terbatas dan tervalidasi; jangan mengeksekusi kode atau prompt di renderer.
3. Biarkan editorial memilih/menyusun komposisi dari intent dan visual plan. Engines memvalidasi kontrak, capability, hash dan geometri, menempatkan worker, merender, lalu menjalankan QC. Fixture kontrak producer-worker perlu dijaga setara lintas repo.
4. Jika library tidak memiliki elemen tertentu, compiler mencoba komposisi dari primitif/template yang telah ditinjau. Sculta yang ada dapat menghasilkan GLB/PNG dari sumber `.sculta` terbatas, tetapi alurnya saat ini eksplisit, memakai proses terpin, satu generasi pada satu waktu, dan kandidat dipilih pengguna. Bukti yang diperiksa tidak menunjukkan layanan text-to-3D umum atau substitusi aset otomatis. Jangan menyebut Sculta sebagai generator umum atau mengaktifkan hasil baru tanpa provenance, validasi, lisensi, dan pemeriksaan QC.
5. Bedakan kegagalan cakupan konten dari blocker sistem. Ketiadaan aksi/lingkungan/template tidak boleh berakhir sebagai `needs_human` jika bisa dikomposisikan atau asetnya dapat dibuat melalui jalur yang terbukti. Worker offline, konfigurasi, limit biaya/sumber daya, input rusak/tidak aman, kebutuhan persetujuan, atau QC gagal tetap menahan pekerjaan dengan kode, log dan recovery yang spesifik.
6. Sebelum implementasi lintas repo, tetapkan apakah bundle 2.5D dan Full 3D dapat memilih template berbeda per adegan atau memakai satu kompositor berversi per bundle. Kontrak v5 saat ini menolak campuran; jangan mengubah aturan itu diam-diam.

## Batas dan kriteria untuk tahap implementasi

- Rujuk kembali request tersimpan yang sama; jangan buat request penerimaan baru untuk menggantikan bukti historis.
- Tidak ada sintesis/render penerimaan atau perubahan produksi pada tahap ini.
- Uji kesesuaian producer/worker, penolakan input tak aman/invalid, format/durasi, capability offline, model hash/geometry, retry, dan QC setelah desain disetujui.
- Tunjukkan bahwa request yang tadinya gagal karena aktor/aksi/lingkungan/teknik yang belum ada bisa dikompilasi ke visualisasi valid tanpa mengubah maksudnya; kesuksesan render saja tidak cukup.
