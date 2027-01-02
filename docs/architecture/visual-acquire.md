# Akuisisi aset visual (Wave F, F01–F05)

Acquisition membaca sumber publik untuk satu brief, menemukan kandidat, memilih satu, memetakan gaya ke
parameter `compose@2`, menulis metadata, lalu mengadaptasi pilihan menjadi versi aset atau preset gaya.
Semua langkah berjalan di atas lifecycle `visual_asset_job` yang sudah ada dengan `kind = 'acquire'`;
tidak ada tabel run, tabel langkah, status baru, subprocess, atau router kedua.

## Permukaan pemilik

| Rute | Cara akses | Isi |
| --- | --- | --- |
| `POST /v1/owner/visual-assets/acquisitions` | sesi pemilik + CSRF + `Idempotency-Key` | Antrekan satu akuisisi. `url` harus HTTPS, `brief` 1–4000 karakter, `limits` boleh mengetatkan tetapi tidak melebihi batas server |
| `GET /v1/owner/visual-assets/acquisitions` | sesi pemilik | Halaman akuisisi terbaru |
| `GET /v1/owner/visual-assets/acquisitions/options` | sesi pemilik | Kontrak rencana: batas/default per field, langkah, parameter gaya yang dideklarasikan, daftar lisensi dan verdict pakai-ulang |
| `GET /v1/owner/visual-assets/acquisitions/{job_id}` | sesi pemilik | Status, langkah, sisa budget, kandidat, temuan, proposal, galat |
| `GET /v1/owner/visual-assets/acquisitions/{job_id}/events` | sesi pemilik | Jejak audit: langkah mulai, selesai, gagal, dan hasil akhir |
| `POST .../{job_id}/pause\|resume\|cancel\|retry` | sesi pemilik + CSRF | Aksi job yang sama dengan antrean kerja |

`Idempotency-Key` terikat ke pemilik dan hash kanonis permintaan (setelah batas server diterapkan).
Key yang sama dengan permintaan berbeda ditolak `409 visual.acquire.idempotency_conflict`. Query string
URL tidak pernah disimpan; hanya origin dan path.

## Pipeline dan batas

Lima langkah berurutan: `discover_source` dan `import_candidate` deterministik (tanpa model),
`pick_resource`, `map_style`, `write_metadata` adalah tiga panggilan router utama, masing-masing (9router, OpenAI-compatible, `response_format` JSON schema ketat), diulang
paling banyak sekali untuk jawaban rusak atau transient. Hasil tiap langkah, budget, dan checkpoint
disimpan di kolom `result` job, jadi proses yang mati melanjutkan dari langkah berikutnya tanpa mengulang
langkah yang sudah selesai. Klaim job memakai lease dan generation yang sudah ada; tulis fenced dan
langkah yang sudah lewat generation tidak pernah memanggil model.

Batas F-A7 (default server, dapat diketatkan per permintaan):

| Batas | Default | Maksimum |
| --- | --- | --- |
| `max_turns` | 12 | 12 |
| `max_tool_calls` | 30 | 30 |
| `max_corrections` | 2 | 2 |
| `max_documents` | 20 | 20 |
| `max_download_bytes` | 100 MiB | 100 MiB |
| `max_tokens` | 60.000 | 60.000 |
| `max_active_seconds` | 900 | 900 |

Token direservasi sebelum panggilan. Router yang tidak melaporkan `usage` ditagih sebesar reservasi dan
ditandai `tokens_estimated = true`, bukan nol. Budget atau tenggat yang habis menghasilkan
`needs_action` dengan kode dan `next_action` eksplisit, bukan eksekusi lanjut.

Default `VE_VISUAL_ACQUIRE_ENABLED=true`; `0` mematikannya, dan job yang diklaim saat fitur mati
berakhir `needs_action` dengan `acquire.disabled`. Tanpa router, job yang butuh langkah model berakhir
`needs_action` dengan `acquire.router_unconfigured`: tidak diulang otomatis dan tidak menahan Video.
Job dari pencarian katalog otomatis tidak memakai router dan tetap berjalan. URL router, model, dan API key (kredensial terenkripsi
`visual.acquire_router_api_key`) diatur lewat setting terkelola (`visual.acquire.enabled`,
`visual.acquire.router_base_url`, `visual.acquire.router_model`); nilai lingkungan hanya menjadi
nilai awal sampai owner menyimpan nilainya. Key tidak pernah ditulis ke log, audit, atau pesan galat.

## Registry tool dan skill (F02)

`visual_assets/tools.py` mendefinisikan registry tool bercode: sembilan tool dengan versi kontrak,
skema input Pydantic (`extra = "forbid"`), izin per tool, dan handler server. Kapabilitas `shell`, `sql`,
`approval`, `publication`, `credentials`, `install`, dan sejenisnya ditolak oleh registry. Tool tidak
pernah dimuat dari luar dan tidak menjalankan kode milik skill.

`visual_assets/skills.py` hanya membaca metadata `SKILL.md` (frontmatter) yang digest-nya tercatat di
`runner/provenance.json`. Saat satu skill dipilih, digest diverifikasi, field `hooks` ditolak,
`allowed-tools` hanya boleh menyebut tool yang ada di registry, referensi relatif dibaca terbatas
(jumlah dan ukuran), symlink dan path di luar folder skill ditolak, dan penanda injeksi instruksi di
body ditolak. Semua teks skill diperlakukan sebagai data, tidak pernah masuk system prompt. Folder skill
diatur lewat `VE_VISUAL_ACQUIRE_SKILLS_DIR` dan `VE_VISUAL_ACQUIRE_PROVENANCE_PATH` (default kosong =
indeks nonaktif; nilai tidak valid dicatat di `result.skill`, tidak menghentikan job).

## Discovery dan bukti asal (F03)

`visual_assets/discovery.py` mengubah satu URL pemilik menjadi daftar kandidat terbatas, tanpa
menjalankan apa pun. Satu dokumen saja yang dibaca: halaman HTML (tautan `href`/`src`), berkas
langsung, arsip `zip`/`tar.gz`, atau repositori GitHub (metadata API + pohon `git/trees` rekursif,
ref dipin ke commit; setiap blob yang lolos filter tipe/ukuran menjadi kandidat ber-URL
`raw.githubusercontent.com`, jadi satu berkas bisa diambil tanpa mengunduh seluruh arsip). Arsip
ditelusuri entri demi entri dengan batas ukuran total, jumlah entri, traversal, symlink dan entri
khusus; entri yang melanggar dicatat di `refusals`, bukan diimpor. Pohon yang terpotong
(`truncated`) dicatat `visual.repo_tree_truncated`. Tidak ada crawler, tidak ada eksekusi JS, tidak
ada `npm install`.

Bukti yang disimpan di `result.discovery` dan `result.provenance`: URL final tanpa query, jenis
sumber, `retrieved_at`, `sha256` badan, ukuran, `Content-Type`, `ETag`, ref/commit, daftar lisensi
dengan alamat bukti, dependensi yang dideklarasikan manifest (`package.json`, `pack.json`, lisensi
halaman), serta hash berkas relatif yang disebut satu entri gaya (`reference_hashes`), sehingga
dependensi dipin, bukan dipercaya.

Saat kandidat dipilih, `_materialize` mengambil ulang sumbernya dan menolak bila `sha256` sumber atau
berkas berbeda sejak discovery (`visual.source_changed`). Dengan begitu digest yang dicatat adalah
digest yang diimpor; sumber yang berubah tidak menjadi versi baru diam-diam.

## Adaptasi menjadi aset atau gaya (F04)

`visual_assets/adaptation.py` memutuskan dua hasil deterministik:

* kandidat media (raster, SVG, model, audio) masuk pipeline impor yang sama dengan unggahan: versi
  immutable, validasi teknis, baris sumber, dan manifes `acquired` berisi bukti asal;
* kandidat gaya menjadi preset berversi: manifes `visual.style-preset` menyimpan parameter bertipe
  beserta batasnya (`STYLE_PARAMETERS`, divalidasi lewat `compose@2`), nilai hasil peta model,
  kapabilitas dan fitur renderer yang dibutuhkan (`2d`, `compose@2`, `parameters`, `motion`), lisensi,
  sumber dan hash dependensi. Preset didaftarkan sebagai versi format `style` sehingga persetujuan,
  pratinjau, dan resolver permintaan tidak berubah. Pratinjau preset digambar dari parameternya
  sendiri (`swatch`), deterministik, dan bundle memakai `renderer: auto` sehingga worker memilih
  Remotion atau HyperFrames menurut kapabilitas yang diiklankan.

Resource yang pemakaiannya berarti menjalankan kodenya (skrip build, hook, program animasi) tidak
pernah diadaptasi: ia menjadi `development_proposal` dengan kode dan `next_action`, dan job berhenti
di `needs_action`. Lisensi yang tidak jelas, non-komersial, tanpa turunan, atau tidak boleh
diredistribusi juga menolak adaptasi dengan kode yang bisa ditindaklanjuti. Nama merek/font berbayar
yang tercantum ditolak sebagai `visual.style.reserved_mark`. Akuisisi yang dimulai orang tetap menunggu
persetujuan manusia; hanya model untuk permintaan video yang disetujui otomatis (bagian berikut).

## Pencarian otomatis untuk permintaan

`visual_assets/demand_search.py` berjalan di koordinator kalau `VE_VISUAL_ASSET_DEMANDS_ENABLED`
menyala bersama `visual.acquire.enabled` atau `visual.model3d.generate`, tanpa klik siapa pun.
Urutannya: pustaka yang sudah disetujui, katalog gratis bawaan (`sources.py`), lalu model buatan
([Aset buatan](#aset-buatan-enam-engine)). `waiting_reason` permintaan selalu menyebut posisinya:

| `waiting_reason` | Arti |
|---|---|
| `no_compatible_asset` | Belum dicari |
| `catalog_model_importing` | Entri katalog sedang diimpor |
| `model_optimizing` | Model katalog di atas batas segitiga dan sedang disusutkan; tidak ada Video yang menunggunya |
| `model_checking` | Model dirender satu putaran dan dilihat |
| `model_generating` | Resep ditulis, dibangun, dan diperiksa |
| `not_a_single_object`, `no_catalog_model`, `catalog_search_failed` | Selesai tanpa model; scene memakai gambarnya |
| `needs_documentary_source` | Kebutuhan dokumenter; model skematis tidak dipakai |
| `movement_not_possible` | Tanaman atau batu yang harus bergerak; RootCause hanya membuat model diam, jadi scene memakai gambarnya. Putaran kaku seluruh benda tidak termasuk: model diam boleh dipakai. Bentang alam yang harus bergerak (air naik) tidak termasuk: Sculta membuat balok skematik dengan bagian air bernama, dan BoneDry menggerakkannya |
| `model_generation_failed`, `generation_router_unconfigured`, `generation_engine_unavailable` | Pembuatan berhenti; diulang sehari kemudian bila diminta lagi, atau lewat tombol "Cari atau buat lagi" |
| `candidate_waits_for_review` | Router yang membaca gambar tidak menjawab tiga kali; pemilik meninjau kandidatnya |

Dalam scene `model` dengan beberapa objek (bumi dan bulan), tiap beat koreografi diberikan ke objek yang namanya disebut di `moves` (kata sama dengan konsep, kunci, atau ciri kebutuhan). Beat yang tidak menyebut satu objek pun, atau menyebut dua sama kuat, tidak ditambahkan ke objek mana pun. Sebelumnya scene seperti itu tidak memberi gerak ke objek mana pun, jadi model diam dari pustaka dipakai.

**Sketchfab** adalah katalog terakhir. Hanya model downloadable berlisensi CC0, CC BY, atau Free Standard (`free-st`; boleh komersial dan diubah, berkasnya tidak
diteruskan ke orang lain, tag NoAI dilewati), dalam batas
segitiga render, yang ditawarkan. Cari bersifat publik; unduh memakai token pemilik
(`visual.sketchfab_api_token`, Settings, dari sketchfab.com/settings/password) yang hanya dikirim ke
`api.sketchfab.com/v3/models/<uid>/download`. Tanpa token, pencarian otomatis melewati Sketchfab, dan
impor manual berhenti dengan `source.sketchfab_token_missing` (token ditolak:
`source.sketchfab_token_rejected`). Model CC BY dan Free Standard dikreditkan otomatis di deskripsi YouTube dari catatan
sumber di registry (`footage_credits.py`).

Siapa pun bisa mengunggah ke Sketchfab, jadi pencarian melewati point cloud dan model beranimasi, dan
URL yang ditempel diunduh serta diperiksa renderer saat discovery. Model yang tidak bisa digambar
berhenti di `needs_action` dengan alasannya, sebelum ada panggilan model AI.

GLB Sketchfab yang tidak bisa digambar utuh tetapi berisi beberapa objek bernama diperlakukan sebagai
pack (`glb.members`): tiap objek menjadi kandidat (varian bernomor diwakili satu, paling banyak 400),
dan hanya objek terpilih, dengan datanya sendiri, yang diimpor.

Impor GLB (`visual_assets/glb.py`) hanya melepas bagian yang dapat diabaikan renderer: ekstensi
petunjuk, varian tekstur, dan penyempurnaan shading (`KHR_materials_specular`,
`KHR_materials_emissive_strength`) dibuang tanpa mengubah geometri, piksel gambar, maupun faktor PBR
dasarnya; ekstensi lain dan kompresi Draco tetap ditolak (`glb.extension`, `glb.compressed`).
Impor manual sebuah GLB yang memuat klip animasi mencatat nama klipnya sebagai `actions` di manifest versi,
sehingga demand yang meminta gerakan itu dapat memakainya (`validation.inspect` → `imports._record`).
Gambar JPEG diubah ke PNG dengan sisi terpanjang paling banyak 4096 piksel; lebih dari 8 gambar
ditolak dengan `glb.images` beserta jumlah dan batasnya. Model dengan lebih dari 256 node diratakan
menjadi satu node per material, dengan transformasi tiap node diterapkan ke posisi dan normalnya;
model sampai 256 node dibiarkan apa adanya.

**Model katalog di atas batas render.** Job `acquire` yang sama dipindah ke jalur `optimize`
(`result.lane`) dan dijalankan loop kedua di proses API (`jobs.run_optimizer`), satu per satu, di luar
pass koordinator, dengan `nice` 10. Impor, pratinjau, dan pencarian lain tetap jalan. Permintaannya
pindah ke `model_optimizing`, yang tidak ditunggu Video mana pun: scene memakai gambarnya, dan model
yang jadi dipakai Video yang belum dipaket serta Video berikutnya.

- Hullyeah menjalankan `decimate` ke 90% batas render (`visual.model3d.max_render_triangles`, bawaan
  50.000 sehingga sasarannya 45.000), `uv_pack`, `bake_maps` dalam satu evaluasi berurutan:
  `decimate` lebih dulu, jadi `uv_pack` memadatkan UV mesh hasil decimate, dan `bake_maps` tetap
  satu proses dengan mesh penuh supaya albedo aslinya menjadi sumber bake. Hasilnya ditolak bila
  teksturnya hilang atau warnanya berubah lebih dari batas (sama seperti model buatan), lalu
  diperiksa `ve_contracts.model` dan dilihat pemeriksa visual. Diukur pada GLB Sketchfab 240.216
  segitiga dengan 2 CPU dan `--network none`: `decimate(tris=45000)` selesai 2–3 detik.
- **Batas yang diketahui: model bertekstur dengan banyak chart UV di atas batas render tidak selesai
  disusutkan.** `uv_pack` adalah tahap paling lambat: mesh 45.000 segitiga hasil decimate belum
  selesai setelah lebih dari 900 detik (uji dihentikan di batas 900 detik), dan uji 2.000 segitiga
  dengan 1.321 chart UV butuh 553 detik pada 2 CPU. Untuk model seperti itu, naikkan batas render
  (`visual.model3d.max_render_triangles`, Settings, 50.000 sampai 500.000) atau batas waktu susut
  (`visual.model3d.shrink_minutes`). Bawaan batas render tetap 50.000.
- Manifest versi mencatat `acquired.optimization`: segitiga sebelum dan sesudah, SHA-256 sebelum
  disusutkan, versi Hullyeah, selisih warna, dan lamanya. Berkas sumber dan lisensinya tetap tercatat.
- Batas waktunya `visual.model3d.shrink_minutes` (Settings, bawaan 45, 5 sampai 1440). Batas rendernya `visual.model3d.max_render_triangles` (Settings, bawaan 50.000, 50.000 sampai 500.000): model katalog di atasnya disusutkan ke 90% batas itu, diperiksa `ve_contracts.model` dengan batas yang sama, dan runner menuliskannya ke `bundle.json` (`model_triangles`) hanya bila di atas bawaan, supaya worker render memvalidasi model diam dengan batas yang sama (model berig tetap 60.000). Model katalog yang boleh dipilih paling banyak `visual.model3d.max_source_triangles` face (Settings, bawaan 50.000, sampai 500.000; pencarian Sketchfab memakainya sebagai `max_face_count`). Angka 500.000 belum diukur: memori Hullyeah naik dengan jumlah face (scan 194.080 hampir memenuhi 512 MiB di lab PREPROD, yang punya batas itu; container API produksi tidak punya `mem_limit`, host dell punya 15 GiB), jadi naikkan `VE_VISUAL_LAB_SERVICE_MEMORY` di lab sebelum mencoba model besar. Scan 194.080
  segitiga butuh 1.295 detik (sekitar 22 menit) di container API 512 MiB, yang hampir penuh selama
  itu (bukti PREPROD). Lease job ini batas itu ditambah
  10 menit; batas waktu lain tidak berubah.
- Yang gagal (`hullyeah.timeout`, `hullyeah.texture_lost`, `hullyeah.appearance_changed`) menyimpan
  alasannya pada job (bisa dicoba lagi dari halaman job) dan pencarian lanjut ke entri berikutnya.
  Job yang tiga kali terputus bersama prosesnya berhenti dengan `visual.optimize_interrupted`.
- Membatalkan job saat engine berjalan membuat hasilnya dibuang.

**Gerakan.** Kebutuhan dengan `actions` (gerakan antarbagian yang dijelaskan narasi) hanya dipenuhi
model yang klipnya dibuat untuk gerakan bagian itu (`manifest.actions`). Putaran kaku seluruh benda
(kata `rotate`, `spin`, `berputar`) bukan gerakan antarbagian: model diam boleh memenuhinya, dan
runner menulis motion `spin` pada sumbu tertipis kotak batas model dengan laju `rpm` beat atau
`visual.model3d.spin_rpm` (bawaan 5,6). Katalog gratis hanya berisi model diam, jadi pencariannya
dilewati dan model bergerak langsung dibuat hanya bila ada gerakan bagian yang tersisa.

**Penarikan.** Versi yang dikarantina atau dihentikan (`visuals.withdraw`, dari halaman aset maupun
dari keputusan kandidat) membuka lagi semua permintaan yang dipenuhinya, sekali putaran pencarian baru
per penarikan, tanpa mengulang entri katalog yang sudah dicoba. Video yang belum dipaketkan
menyelesaikan ulang kebutuhannya; paket yang masih antre dibatalkan dan dibuat lagi; paket yang sedang
dikerjakan runner diganti saat kembali (`studio.visual.package_replaced`), tidak ditahan. Berkas versi
yang ditarik tidak lagi dikirim ke runner. Video yang sudah diserahkan tetap menyimpan catatannya.

**Kecocokan nama.** Router teks memberi sinonim serta nama Inggris dan Indonesia objek itu, dan
`names.py` membandingkan nama utuh, bukan satu kata yang sama: "jam dinding" tidak menerima "jam saku".
Tanpa router, hanya kata di `concept` yang dipakai.

**Pemeriksaan.** Setiap kandidat dirender satu putaran (enam bingkai) dan dinilai model yang bisa membaca
gambar (`looks.py`, rute visi khusus bila tersimpan, atau setelan `visual.model3d.judge_model` pada rute
warisan): objeknya benar, utuh, bertekstur, dan `detail`
(`detailed`, `low_poly`, `primitive`). Yang lolos lisensi, `ve_contracts.model.validate`, dan pemeriksaan ini
disetujui otomatis. Objek yang salah, rusak, atau primitif dikesampingkan. Low-poly boleh dipakai, tetapi
kalah dari model detail untuk objek yang sama. Pustaka lama dinilai dengan cara yang sama, satu model per
putaran saat antrean sepi; hasilnya validasi `visual` dan tidak pernah mengubah status versinya.

**Model kasar diganti resep yang sudah ditinjau.** Bila satu-satunya model pustaka untuk sebuah objek bernilai
`low_poly` dan objek itu punya resep di `visual_assets/recipes/` (daftar `REVIEWED` di `generation.py`, saat ini
termasuk telur), kebutuhan tidak memakai model kasar itu: katalog dilewati dan resepnya dibangun tanpa
panggilan model. Model hasilnya menang atas yang kasar lewat nilai `detail`. Model dari resep yang sudah
ditinjau tidak pernah meminta resep lain. Tanpa resep, model low-poly tetap dipakai seperti biasa.

**Detail yang diminta.** `features` sebuah kebutuhan adalah bagian atau ciri yang harus terlihat. Nama
model hanya mengatakan objeknya apa, jadi model pustaka yang katanya (tag dan manifest) tidak memuat
ciri itu tidak dipasang langsung: untuk kebutuhan wajib ia dilihat dulu, seperti kandidat katalog.
Pemeriksaannya melaporkan ciri yang tidak terlihat, dan kandidat seperti itu dikesampingkan
(`model.detail_missing`), juga untuk model katalog dan model buatan. Alur lalu berlanjut ke kandidat
berikutnya, model buatan, atau gambar scene; tidak ada Video yang tertahan. Sebelum ini "Red rock"
mulus pernah dipasang untuk "fractured rock with open cracks".

Setelannya ada di grup "Visual: Model 3D": model pemeriksa, waktu tunggu paket (45 menit), pembuatan
model (menyala), dan tambahan waktu tunggunya (20 menit).

## Koneksi visi khusus

Pertanyaan tentang gambar (pemeriksaan kandidat, pratinjau, gerakan, gambar) memakai rute visi
(`looks.vision_router`). Ada dua mode:

- **Warisi** (bawaan): tanpa kredensial `visual.model3d.vision_route`, visi memakai jalur lama
  persis seperti sebelumnya: rute chat bersama (`chat_routes`) dengan override
  `visual.model3d.judge_model` pada rute pertama (override juga mengosongkan cadangan; kosong berarti
  rute utama beserta cadangannya dipakai), atau rute akuisisi lama (`visual.acquire.*`) bila rute
  chat belum ada. Ini perilaku sebelum fitur ini.
- **Khusus**: satu kredensial terenkripsi `visual.model3d.vision_route` berisi JSON
  `{"version": 1, "base_url", "model", "api_key"}` tanpa field lain. Kredensial ini hanya ditulis
  lewat rute pemilik di atas; ia tidak pernah muncul di `GET /v1/owner/credentials`, tidak bisa
  diubah lewat `/v1/owner/managed-settings`, tidak pernah dikembalikan API, log, audit, atau
  dashboard, dan tidak pernah dibaca bersama kunci chat/gambar. Kunci tersimpan hanya dipakai ulang
  untuk alamat kanonik yang sama (skema, host, port, dan path tanpa garis miring akhir); alamat
  berbeda selalu butuh kunci baru (`vision.key_missing`). Kunci kosong yang dikirim ditolak. Bila
  kredensial khusus tidak bisa dibuka atau isinya rusak, visi gagal tertutup (`vision.key_unreadable`
  / `vision.unconfigured`) dan tidak pindah ke rute bersama.

Hanya `looks.ask` dengan gambar yang memakai rute visi khusus. Pertanyaan teks murni (mis. penamaan
objek di `demand_search`) dan penulisan resep (`generation._author`) tetap memakai jalur lama
`looks.legacy_router`: rute chat bersama dengan override `visual.model3d.judge_model`. Override itu
berlabel "Model override for recipe authoring / inherited vision". Routing OpenCode, pembuatan
gambar, akuisisi, katalog, dan publikasi tidak berubah.

Pemeriksaan memakai rute khusus dengan model dan kuncinya saja, tanpa rute cadangan. Kegagalan
(kunci ditolak, model tidak ada, batas laju, waktu habis, galat HTTP, jawaban tidak sesuai skema,
jawaban terlalu besar, atau gambar salah dibaca) gagal tertutup dan tidak pernah mengirim gambar
atau kunci ke rute lain. Pemeriksaan yang gagal tidak pernah dicatat lulus, dan perilaku mundur
`check_library` (`_blind_until`) tetap sama. Percakapan visi biasa memakai coba ulang normal dan
batas waktu 90 detik (`looks.TIMEOUT_SECONDS`).

### API pemilik

Rute ada di `/v1/owner` (`managed.py`, `vision_routes.py`), semuanya khusus pemilik; rute tulis
memakai sesi pemilik dan CSRF yang sama dengan rute lain.

| Rute | Isi |
| --- | --- |
| `GET /v1/owner/model3d-vision-route` | `{mode, dedicated, effective, status, error_code, url_limit, model_pattern, key_limit}`. `mode`: `inherit`/`dedicated`. `effective`: `{source, base_url, model, key_present, fallback_count}` dengan `source` `dedicated`/`chat_primary`/`legacy_acquire`/`unconfigured`. `status`: `ready`/`missing`/`invalid`/`credential_unreadable`. Kredensial khusus yang tidak terbaca tetap `mode: dedicated` dengan `dedicated` dan `effective` `null` (tanpa alamat warisan). `key_limit` 3724, panjang kunci terbesar yang menjamin amplop JSON muat dalam batas 8000 byte |
| `PUT /v1/owner/model3d-vision-route` | Simpan `{base_url, model, api_key?}` dalam satu transaksi (204). Tanpa `api_key`, kunci lama dipakai hanya bila alamat kanonik sama; alamat baru tanpa kunci ditolak `vision.key_missing`. Baris dikunci (`SELECT ... FOR UPDATE`) agar balapan ganti alamat tidak memakai kunci lama. Kegagalan simpan membiarkan setelan lama utuh. `base_url` harus HTTP(S) berakhir `/v1` tanpa kredensial atau query; `model` mengikuti `model_pattern` |
| `DELETE /v1/owner/model3d-vision-route` | Hapus kredensial visi khusus dan kembali ke warisan (204, idempoten). Kunci dan setelan lain tidak disentuh |
| `POST /v1/owner/model3d-vision-route/models` | Daftar model lewat `GET {base_url}/models` dengan kunci bearer. Badan `{base_url, api_key?}` untuk alamat draf (tanpa model); tanpa badan memakai rute efektif tersimpan. Kunci khusus tersimpan hanya dipakai untuk alamat kanonik yang sama dan tidak pernah meminjam kunci warisan. Hanya membaca: tidak menulis basis data dan tidak menjalankan inferensi berbayar. Jawaban `{outcome, error_code, models}` |
| `POST /v1/owner/model3d-vision-route/test` | Satu uji gambar nyata. Badan `{base_url, model, api_key?}` untuk isian yang belum disimpan, atau tanpa badan untuk rute efektif tersimpan; pada mode warisi hanya router utama yang diuji dan `fallback_count` cadangan dilaporkan tetapi tidak diuji. Hanya membaca: isian draf tidak mengubah basis data. Jawaban `{outcome, error_code, model, source, latency_ms, vision_verified}` |

### Uji gambar nyata dan biayanya

`POST .../test` menggambar JPEG 384x256 RGB berisi tiga bentuk geometris berwarna kontras pada
latar putih tulang, dipilih acak di server dari 16 pasangan bentuk/warna (4 bentuk × 4 warna, tiga
berbeda) dalam urutan kiri ke kanan. Model diminta menjawab JSON ketat
`{"shapes": [{"shape", "color"} × 3]}` dengan enum tetap; jawaban yang diharapkan tidak pernah ada di
permintaan. Jawaban dibandingkan persis. Panggilan memakai `router_client.complete_json` dengan
`max_attempts=1` ke rute itu saja, tanpa cadangan atau coba ulang, batas waktu 30 detik,
`max_output_tokens` 1024, kunci bearer, dan gambar sebagai data URI JPEG. Uji tidak berjalan otomatis
saat halaman dimuat, mengetik, menyimpan, atau memuat daftar model; hanya saat tombol tes ditekan.
Biaya: satu panggilan inferensi berbayar per tekanan tes, dan satu `GET /models` tanpa inferensi
untuk tombol Muat model.

Panduan operasi: **Pengaturan → Produksi → Visual: Model 3D → Koneksi visi → Pakai router visi
khusus → isi URL, kunci, model → Muat model / Tes model visi → Simpan koneksi**. Kembali ke warisan
lewat radio "Warisi router teks bersama" (konfirmasi bila rute khusus tersimpan) atau tombol hapus.
Kunci hanya bisa ditulis: setelah tersimpan ia tidak ditampilkan lagi, dan mengganti URL
mengosongkan isian kunci serta saran model.

### Kode galat aman

Jawaban memakai kode aman `vision.*`; teks atau badan router tidak pernah diteruskan.

| Kode | Arti |
| --- | --- |
| `vision.key_missing` | Alamat baru atau draf tanpa kunci |
| `vision.key_unreadable` | Kredensial khusus (atau kunci warisan) tidak bisa dibuka; vault tidak ada atau kunci salah |
| `vision.unconfigured` | Tidak ada rute yang bisa dipakai, alamat/model tidak valid, atau isi kredensial khusus rusak |
| `vision.key_rejected` | Router menolak kunci (401/403) |
| `vision.model_unavailable` | Model tidak ditemukan (404) |
| `vision.rate_limited` | Router membatasi laju (429) |
| `vision.timeout` | Waktu habis (termasuk 408/425) |
| `vision.unreachable` | Router tidak bisa dihubungi |
| `vision.http_error` | Galat HTTP lain dari router |
| `vision.invalid_response` | Jawaban bukan JSON ketat sesuai skema, atau daftar model tidak terbaca |
| `vision.image_check_failed` | Model menjawab, tetapi tidak membaca gambar dengan benar |
| `vision.output_too_large` | Jawaban melebihi batas ukuran dan tidak diperiksa |

Kode `image.*` dari daftar model dipetakan ke `vision.*`; HTTP 400 tidak otomatis dianggap model
tidak mendukung gambar.

### Rollback dan reset

Untuk kembali ke perilaku warisan tanpa rollback kode, hapus koneksi visi khusus dari dashboard
atau `DELETE /v1/owner/model3d-vision-route`. Versi sebelum fitur ini mengabaikan kredensial
terenkripsi `visual.model3d.vision_route`: kredensial itu tidak mengganggu dan tidak perlu dihapus,
dan kunci lain (chat, gambar, akuisisi) tidak boleh ikut dihapus. Bila kode di-rollback lebih dulu,
hapus koneksi khusus sebelum rollback agar perilaku warisan langsung kembali.

## Aset buatan: enam engine

Yang tidak ada di pustaka dan katalog dibuat sebagai resep (`generation.py`, job `generate`). Tidak
ada penyedia 3D berbayar dan tidak perlu GPU. Engine dipilih dari kebutuhannya:

| Kebutuhan | Engine |
|---|---|
| Satu objek (`object`) | Sculta menulis model; BoneDry menggerakkan bagiannya bila resep menyebut gerak |
| Tanaman, batu, bentang alam umum (`plant`, `rock`, `terrain`) | RootCause |
| Ilustrasi vektor, 2D atau 2.5D (kategori `vector-portrait`/`vector-landscape`) | Clipen |
| Model di atas batas segitiga | Hullyeah; permukaan bertekstur mendapat UV baru dan teksturnya dipanggang ulang (`uv_pack`, `bake_maps`). Daun kartu dijarangkan karena edge collapse menghapusnya |
| Pratinjau dan still `render` | Jolteon |

`form` (object/plant/rock/terrain) datang dari langkah penamaan. Sculta 0.5.1 (GPL-3.0-or-later)
dipin di `studio/sculta.py`; lima engine lain (MIT) di stage `engines`
`python-service.Dockerfile` (rilis dipin SHA-256, RootCause dan Jolteon dibangun dari commit yang
dipin) dan dibungkus `visual_assets/engines.py` (`prlimit`, batas waktu, env kosong).

1. Resep Sculta yang sudah diperiksa (`recipes/*.sculta`) dipakai bila namanya persis objek itu.
   Selain itu router chat (model teks akuisisi, atau `visual.model3d.judge_model`, selalu jalur
   `looks.legacy_router` meskipun ada koneksi visi khusus) menulis resep dari
   referensi bahasa engine yang terpasang (`spec`).
2. Engine membangun asetnya. `ve_contracts.model` memeriksa GLB (klip yang menggerakkan node boleh,
   skin tidak), lalu pratinjau dilihat router. Bagian bantu Sculta yang sudah termuat dalam sebuah
   union dihapus lebih dulu, supaya geometri yang sama tidak diekspor dua kali.
3. Gagal di salah satu langkah berarti resep ditulis ulang dengan alasannya (pesan engine, atau
   masalah yang dilihat di pratinjau), paling banyak tiga kali per permintaan. Model yang diperkecil
   Hullyeah ditolak bila teksturnya hilang (`hullyeah.texture_lost`) atau warnanya berubah lebih dari
   batas dibanding render sebelum diperkecil (`hullyeah.appearance_changed`). Model di bawah batas
   tidak disentuh.
   Bagian klip BoneDry yang saling menembus ditolak (`motion.collision`). Pemeriksaannya sama dengan
   mode ketat BoneDry, tetapi hanya untuk pasangan yang bergerak satu terhadap yang lain dan hanya
   menembus di sebagian klip: `--strict` juga menolak kaki yang menempel pada alasnya dan poros di
   dalam bantalannya. Kontak yang datang dan pergi (alu di lesung) disebut skrip dengan
   `contact_exclude("a", "b")` sesudah semua joint. Pada percobaan gerak terakhir, tumpang tindih yang
   terukur diserahkan ke pemeriksaan gambar: benturan yang terlihat ditolak, gesekan tipis diterima.
   Klipnya lalu dilihat pada delapan gambar, empat momen dari dua sisi: bagiannya harus tampak bergerak, bergerak
   dengan benar, dan tetap tersambung. Bila kebutuhan menyebut `actions`, gerak yang gagal menolak
   percobaan itu; bila tidak, model disimpan diam. Model yang sudah lolos dilihat tidak dibuat ulang:
   hanya geraknya yang ditulis ulang, paling banyak tiga kali, dihitung terpisah dari modelnya. Penulis resep menerima narasi scene, supaya model
   menunjukkan mekanisme yang sama.
4. Yang lolos didaftarkan di Visual Asset Studio dengan lisensi `LicenseRef-VideoEngines-Generated`,
   resepnya sebagai berkas `source`, dan asalnya di manifest (`procedural`). Model yang bergerak
   didaftarkan dengan geraknya di GLB yang sama, naskah geraknya di `source/motion.bd`. Ilustrasi dipakai ulang hanya untuk deskripsi yang
   sama persis; model dipakai ulang menurut namanya.

### Still untuk scene `render`

Jolteon membuat still model yang dipakai scene `render` (`stills.py`), satu berkas per bentuk bingkai:
`render/hero.png` (1080x1920) dan `render/hero-landscape.png` (1920x1080), menurut ukuran di
`scenes.json`. Paket Video itu menunggu still scene-nya sendiri paling lama 15 menit sejak modelnya
ada; Video dan scene lain tidak ikut menunggu. Bila gagal, alasannya dicatat sebagai validasi versi
(`visual.still@1`, `reason_code`), paket langsung jalan, dan scene memutar modelnya. Dicoba lagi
sejam kemudian, paling banyak tiga kali. Still juga dibuat saat mesin sibuk, karena hanya beberapa
detik.

Job `generate` juga jalan saat produksi sibuk (satu panggilan model dan build beberapa detik), tetapi
tidak saat memori atau disk kurang. Hak pakai hanya diberikan untuk model teks yang ketentuan
keluarannya sudah dibaca ([sculta.md](../decisions/sculta.md#rights-of-generated-models)).

Scene dari paket tanpa `visual-requirements.json` memperoleh kebutuhannya dari `visual.picture`
(`model` dan `render`); scene `vector` selalu begitu. Bila aset tidak bisa dibuat, scene menunjukkan
gambarnya: scene `vector` menjadi `ai_image`, scene `render` memutar modelnya. Halaman video
menampilkan per scene apakah modelnya tampil dan alasannya.

## Halaman Acquire (F05)

Tab `#/visual-assets/acquire` (`AcquireResources.tsx`) memakai komponen dashboard yang sudah ada:
form URL + ringkasan + permintaan opsional + rencana, panel progres job terpilih, dan riwayat.
Seluruh pilihan, default, batas dan validasi dibaca dari `GET .../acquisitions/options`; halaman
tidak menyimpan angka batas sendiri. Aksi yang tampil berasal dari `allowed_actions` server, dan
tautan membuka halaman aset untuk pratinjau serta persetujuan. Tidak ada polling; halaman memakai
`useOnce` dan tombol Segarkan seperti halaman visual lain. Semua teks ada di katalog EN dan sumber ID.

## Migrasi runtime lama (JC06)

`python -m ve_api.visual_assets.legacy inventory|migrate --root <runtime> --skill NAME=DIR` membaca
direktori runtime lama tanpa mengubahnya, menentukan per model apakah sebuah skill menyebut namanya
di teks skill, lalu mengimpor hanya model itu melalui registry, validasi, dedup dan provenance yang
sama. Aturannya:

`migrate --approve` memverifikasi sumber dan menyetujui versi untuk model yang grant CC0-nya dibaca
dari runtime, sehingga langsung bisa dipakai produksi. Tanpa flag itu versinya tetap draft.
Sumber impor manual diverifikasi di halaman aset (`POST .../versions/{id}/verify-source`): hak pakai diambil
dari lisensi yang dicatat, dan lisensi yang tidak boleh dipakai komersial atau diubah ditolak.

- lisensi hanya diambil dari berkas lisensi yang **memberikan** CC0 atau public domain di dekat
  model; lisensi kode repo (MIT/Apache) tidak pernah dipakai sebagai lisensi aset, dan nama folder
  tidak pernah dianggap bukti;
- model yang tidak dapat digambar apa adanya (animasi, skin, mesh terkompresi) ditolak dengan kode
  dan langkah pemulihan, bukan diperbaiki menjadi aset lain;
- byte identik diimpor sekali; `verify_unmodified()` membaca ulang runtime setelah migrasi dan
  memastikan digest-nya sama, sehingga direktori lama tetap sahih untuk rollback;
- direktori runtime tidak dihapus, tidak dipindahkan dan tidak ditulis: `inventory` hanya membaca,
  dan `migrate` menolak berjalan bila pohon berubah.

Model yang tidak dilisensikan di runtime tetapi berasal dari katalog bawaan (Poly Haven per
direktori aset) diberi langkah pemulihan berupa akuisisi ulang lewat adapter sumber, yang memeriksa
lisensi terhadap katalog. Stills dokumentasi, video showcase dan `node_modules` tidak diimpor.

## Migrasi dan uji

Migrasi `0030_visual_acquire.py` hanya memperlebar constraint `kind_valid` dengan `acquire`
(`down_revision = 0029`); F03–F05 tidak menambah tabel atau status baru. Tes unit:
`tests/unit/test_visual_acquire_{skills,tools,router,discovery}.py` (discovery dan adaptasi berjalan
offline dengan fetcher palsu). Tes integrasi PostgreSQL: `tests/integration/test_visual_acquire.py`
(fake router dan fetcher, tanpa biaya). Tes dashboard: `VisualAssets.test.tsx`.

## Reviewed moving recipes

Two moving objects come from a recipe and a BoneDry script that a person wrote and tried with the real engines: the Earth–Moon system (the Moon orbits, the ocean layer turns with it) and the funnel-shaped bay (the water rises). When a requirement names one of them and has actions, generation takes the files from `visual_assets/recipes/` (`earth_moon`, `funnel_bay`) without a model call. The clip loops through the whole movement, so every required movement is a moment that repeats. A need whose name holds every word of a known name plus at most two more also takes the recipe; "Earth" or "Moon" alone does not. Sessions ask for the Earth and Moon as one requirement, so that one model can move both (`runner/templates/studio-files.md`). The Earth has continents built from Natural Earth 110m land (public domain), sampled once into about 350 small spheres that sit in the recipe text, under a see-through ocean shell (turned so Southeast Asia and Australia face the camera at the start) that stretches toward the Moon, and the Moon is grey with craters. A material written with an alpha below 1 gets `alphaMode` `BLEND` (`engines.blend_translucent`, applied after the contract check and after the motion is added), because a glTF viewer ignores the alpha otherwise and the shell would hide the land.

Still objects with a reviewed recipe (`REVIEWED` in `generation.py`: egg, thermometer, candle, rock and others) replace a low-poly library model of the same name, so a model of a few dozen triangles never fills the screen. Where no recipe exists, an approved low-poly model is reused only by a need that allows no image (Full 3D); a scene that may also be an image (`auto`) keeps its picture. The look at an animated drawing is told which layers move and how often (`played`): a shake or a pulse goes there and back, and a still sheet can show only its farthest point, so the look judges that point instead of asking to see the oscillation.

## Crowded labels are caught before the AI look

For a still Clipen drawing, `engines.label_problems` asks Clipen where each `name = text(...)` label lies. Two labels whose boxes cross, or a label less than 40 px from a side, refuse the attempt as `model.damaged` with the exact labels named, so the next attempt is told what to move and no look call is spent. A drawing that cannot be inspected has no findings and goes to the AI look as before.

## Recipes that do not parse

A model recipe that the engine cannot read (`*.invalid_recipe`, not a motion) costs one author call and no look. Up to two of them per job do not use up an attempt (`generation.FREE_UNREAD`); the third and later count like any refusal, so the number of calls stays bounded.

## AI pictures are looked at once, in the package

`studio_client.py photo-looks` asks Studio once per photo and once per AI picture (`ai-*.jpg`) of a package, through the same picture reader as the drawings (`vision_routes.py`). A photo is asked about words laid over it and about its object; an AI picture about words it invented (AI pictures garble letters) and about a plainly malformed subject. A refused picture is set aside and its scene takes another picture; with no other picture it keeps this one and the package says so. Without a picture reader nothing is asked and nothing is refused. A video of 14 AI pictures and 4 photos makes 18 such calls. The develop session is told not to open pictures itself.

When the three generation attempts for a moving model are refused, the demand is searched once more in the catalogs for a model that stands still (`search.still_ok`); a scene shows such a model without the movement, and only if none is found does it keep its picture (`model_generation_failed`). Reopening a demand that ended this way ("Search or generate again") marks it `search.released`: the search runs again, but the Video's package no longer waits for it.
