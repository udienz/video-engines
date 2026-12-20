# Gambar lokal di iGPU Intel (OpenVINO) — runbook

Provider gambar lokal opsional untuk Studio, berjalan di GPU terintegrasi host (Dell 5070,
UHD Graphics 630, Gen9.5). Layanan ini menggantikan router gambar berbayar hanya bila owner
mengarahkan pengaturan Studio ke alamatnya; tanpa itu tidak ada yang berubah.

Layanan: `services/image-local/` (server OpenAI-compatible + Dockerfile).
Profil Compose: `image-local`. Bukti benchmark: bagian [Hasil ukur](#hasil-ukur).

## 1. Prasyarat host

- `/dev/dri/renderD128` ada dan grup `render` host diketahui:
  `getent group render | cut -d: -f3` (Dell: `992`). Container masuk ke grup itu lewat
  `VE_RENDER_GID`, tidak memakai container privileged dan tidak memakai PCI passthrough.
- Model OpenVINO GenAI di direktori persisten di luar repo, contoh
  `/srv/ve-image-models/models/sd15-fp16-ov` (Stable Diffusion 1.5 fp16, lisensi CreativeML
  OpenRAIL-M; pemakaian komersial diizinkan dengan pembatasan penggunaan OpenRAIL).
- Tidak perlu driver Vulkan atau OpenCL di host: runtime Intel lama (compute-runtime
  `22.43.24595.30` + IGC `1.0.12504.5`) dipasang **di dalam image** karena rilis Intel terbaru
  tidak lagi mendukung Gen9 dan arsip Debian 13 tidak memuat ICD Intel sama sekali.
  Jangan mengganti driver GPU host untuk layanan ini.

## 2. Menjalankan

```bash
cd infrastructure/compose
VE_IMAGE_MODEL_DIR=/srv/ve-image-models/models/sd15-fp16-ov \
VE_LOCAL_IMAGE_TOKEN="$(cat /srv/ve-image-models/token)" \
VE_LOCAL_IMAGE_PORT=20129 \
docker compose -f compose.dev.yaml --profile image-local up -d image-local
```

Di production, overlay-nya sama:

```bash
docker compose -f compose.dev.yaml -f compose.production.yaml \
  --env-file .env.production --profile image-local up -d image-local
```

Default mati: tanpa `--profile image-local` layanan tidak dibuat, sehingga rilis lain tidak
terpengaruh. Port hanya diikat ke `127.0.0.1`, tidak pernah terbuka ke internet.

### Alamat yang benar untuk API dan runner host

Satu alamat harus terjangkau dari dua tempat: container API (jaringan Compose `control`) dan
runner di host. Alamat loopback host (`127.0.0.1`) adalah container API itu sendiri, jadi tidak
pernah benar. Yang dipakai:

| Tempat | Bagaimana `image-local:20129` dijawab |
|---|---|
| Container API / orchestrator | DNS Docker pada jaringan `control` → container `image-local`, port 20129 (server mendengarkan di port yang sama di dalam container) |
| Runner di host | satu baris `/etc/hosts`: `127.0.0.1 image-local` → port loopback yang dipublikasikan `127.0.0.1:20129:20129` |

Jadi `studio.image.base_url` = `http://image-local:20129/v1` untuk keduanya.
Baris host (sekali, tetap setelah reboot):

```bash
echo '127.0.0.1 image-local' | sudo tee -a /etc/hosts && getent hosts image-local
```

Tanpa baris itu runner host jatuh dengan `Name or service not known`; uji koneksi di dashboard
tetap berhasil karena dijalankan dari container API, jadi keduanya harus dibuktikan terpisah.

## 3. Verifikasi

```bash
curl -s http://127.0.0.1:20129/healthz
curl -s -H "Authorization: Bearer $VE_LOCAL_IMAGE_TOKEN" http://127.0.0.1:20129/v1/models
curl -s -o /tmp/local.png -w '%{http_code} %{time_total}s\n' \
  -H "Authorization: Bearer $VE_LOCAL_IMAGE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"editorial illustration of a mountain lake at dawn","steps":10,"size":"512x512"}' \
  http://127.0.0.1:20129/v1/images/generations
```

Bukti akselerasi GPU diambil dari host, bukan dari deteksi perangkat:

```bash
sudo intel_gpu_top -J -s 1000 > /tmp/gpu.json   # selama satu permintaan
# Render/3D busy ≈ 95% selama generasi (lihat bagian Hasil ukur)
```

`/readyz` hanya melaporkan model sudah dimuat; keduanya tidak pernah membuat gambar.

## 4. Pengaturan Studio

| Pengaturan | Nilai |
|---|---|
| `studio.image.base_url` (`Studio: Produksi`) | `http://image-local:20129/v1` |
| `studio.image.model` | `sd15-local` (atau isi yang dilaporkan `/v1/models`) |
| credential `studio.image_api_key` | isi `VE_LOCAL_IMAGE_TOKEN` |
| `studio.image.price_usd` | `0` (listrik dan perangkat sendiri, tidak ada tagihan per gambar) |
| `studio.image.strategy` | `ai_first` atau `stock_first`, sesuai kebijakan |

"Uji koneksi" di tab itu memanggil `GET /v1/models` lewat API, jadi alamat harus terjangkau
dari container API **dan** host runner (lihat bagian alamat di atas).

### Penyedia kedua (cadangan lokal ↔ awan)

Owner bisa mengisi penyedia kedua supaya satu kegagalan tidak langsung berubah menjadi gambar
kode:

| Pengaturan | Nilai |
|---|---|
| `studio.image.fallback_base_url` | alamat penyedia kedua (mis. `https://9router.udienz.web.id/v1` bila yang utama lokal), atau kosong |
| `studio.image.fallback_model` | model penyedia kedua; diisi dari daftar setelah uji koneksi berhasil |
| credential `studio.image_fallback_api_key` | kunci penyedia kedua |

Cadangan aktif hanya bila ketiganya terisi. Runner mencoba penyedia utama untuk satu adegan,
dan bila gagal (galat HTTP, kunci ditolak, atau 5xx) mencoba penyedia kedua untuk adegan itu
saja; adegan yang tetap gagal memakai gambar kode dan dicatat di QA, bukan menggagalkan task.
Tombol "Uji koneksi penyedia gambar cadangan" menjalankan `POST
/v1/owner/image-router/test?source=fallback`, jadi kedua penyedia dibuktikan terpisah.

## 5. Perilaku dan kegagalan

- Sinkron, satu gambar sekaligus (GPU dipakai bersama render dan TTS). Permintaan kedua saat
  satu generasi berjalan menerima `503 busy` dengan `Retry-After`; `generate_image.py`
  menganggap 503 dan 429 sementara: ia menunggu sesuai `Retry-After` (dibatasi 120 detik) lalu
  mengulang sampai tiga kali, jadi generasi yang sedang antre bukan HOLD permanen.
- Tidak ada fallback otomatis ke CPU. Fallback ke penyedia kedua hanya bila owner mengisinya
  (bagian di atas); selain itu kegagalan tetap menjadi gambar kode untuk adegan itu.
- Tidak ada pelaporan progres: `sdapi`-style progress tidak disediakan, permintaan selesai saat
  gambar siap (≈ 60-130 detik).
- Aspek gambar: `GET /v1/models` mengumumkan `capabilities.sizes` (portrait dan landscape,
  kelipatan 8, 64..1024). `generate_image.py` memilih ukuran berasio terdekat dengan ukuran
  adegan, jadi adegan 1080×1920 meminta ukuran portrait lebih dulu, bukan persegi. Penyedia yang
  menolak `size` (HTTP 400, mis. sebagian model awan) dicoba ulang sekali tanpa `size`.
- Kode galat stabil: `unauthorized`, `invalid_prompt`, `invalid_size`, `invalid_parameter`,
  `unsupported_n`, `unsupported_response_format`, `busy`, `not_ready`, `generation_failed`,
  `out_of_memory`.
- Pemulihan: setelah dua kegagalan berturut-turut pipeline OpenVINO dibuang dan dibuat baru pada
  permintaan berikutnya. Satu generasi yang berjalan lebih lama dari `VE_LOCAL_IMAGE_STUCK_SECONDS`
  (default 900 s) membuat `/readyz` menjawab 503 dan proses keluar sendiri; `restart:
  unless-stopped` menyalakan ulang container dengan konteks GPU yang bersih.
- `/healthz` menjawab selama proses hidup; `/readyz` menjawab 503 saat model belum dimuat atau
  macet. Keduanya tidak pernah membuat gambar.

## 5a. Pemantauan (Gatus)

Gatus di VPS memantau lewat WireGuard; layanan ini hanya loopback, jadi pemeriksaan berjalan
lewat kunci SSH yang sudah dibatasi ke `/usr/local/bin/ve-monitor-stats` di Dell (perintah
`image`, mengembalikan JSON dari `/readyz` dan `docker ps`; tidak membuat gambar):

```json
{"enabled": true, "ready": true, "busy": false, "loaded": true}
```

Endpoint `dell-image-local` di `docs/vps-monitoring/config/config.yaml` lulus selama
`[BODY].ok == true` (layanan mati karena profil tidak diaktifkan tidak menghasilkan alert;
layanan aktif tetapi tidak siap menghasilkan alert).

## 6. Rollback

```bash
docker compose -f compose.dev.yaml --profile image-local stop image-local
```

Lalu kembalikan `studio.image.base_url`, `studio.image.model`, dan kredensial ke router
berbayar semula (nilai sebelumnya ada di audit `studio.image_router.tested`). Gambar yang sudah
masuk inventaris tetap sah dan tidak dihapus; provenance-nya mencatat model dan prompt.

## 7. Penerimaan di stack PREPROD

Penerimaan lokal dikerjakan di stack PREPROD yang terisolasi, bukan di DEV, karena stack ini
punya worker media, TTS, render, dan QC sendiri:

```bash
make preprod-secrets
make preprod-up PREPROD_LOCAL_IMAGE=1          # menambah --profile image-local
make preprod-isolate
make preprod-bootstrap
```

Sesudah stack hidup, satu kali per database: sinkronkan preset dari checkout editorial, lalu
daftarkan submitter bernama `studio` (nama ini yang dicari `handoff.send`; nama lain membuat
pengiriman berhenti dengan `studio.credential_missing`).

```bash
SHA=$(git -C ../video-editorial rev-parse HEAD)
VE_DEV_SECRETS_DIR=$PWD/secrets-preprod docker compose --env-file .env.preprod \
  -p video-engines-preprod -f infrastructure/compose/compose.dev.yaml \
  -f infrastructure/compose/compose.preprod.yaml run --rm --no-deps -T \
  -v $PWD/../video-editorial/config/presets:/presets:ro --entrypoint python api \
  -m ve_api.studio.presets sync --from /presets --sha "$SHA"

VE_DEV_SECRETS_DIR=$PWD/secrets-preprod docker compose --env-file .env.preprod \
  -p video-engines-preprod -f infrastructure/compose/compose.dev.yaml \
  -f infrastructure/compose/compose.preprod.yaml run --rm --no-deps -T --user 0:0 \
  -v $PWD/secrets-preprod:/out api python -m ve_api.submitters enroll \
  --name studio --token-file /out/ve_studio_submit_token --owner-uid $(id -u)
```

Pemilik masuk lewat `POST /v1/owner/login/password` (PREPROD berjalan tanpa OIDC, jadi akun lokal
dibuat dengan `python -m ve_api.bootstrap recover --login owner --secret-file ...` di container
`api`). Setelah itu `PUT /v1/owner/managed-settings/studio.image.base_url` (nilai
`http://image-local:20129/v1`), `.../studio.image.model`, `.../studio.image.price_usd`,
`.../studio.image.strategy`, kredensial `studio.image_api_key`, lalu
`POST /v1/owner/image-router/test` (`?source=fallback` untuk penyedia kedua).

### Jebakan yang memakan waktu

- Berkas adegan yang ditulis sesi editorial harus sudah memuat `asset_manifest`, `deliverable_id`,
  `handoff_id`, dan blok `publish`; Deliverable butuh `topic_id` di front matter dan Topic butuh
  blok `taxonomy`. Tanpa itu gate `completeness` menahan paket, lalu `send_handoff.require_complete`
  menolak pengiriman dengan daftar field yang kurang.
- `brand_id` di handoff harus sama dengan `brand_id` preset (mis. `storytelling-short` memakai
  `storytelling`); kalau tidak, gate `pre_handoff` menolak dengan `studio.brand_mismatch`.
- Task `package` hanya boleh menulis `videos/<id>/package/`; perubahan Topic atau Deliverable
  membuatnya ditahan dengan "may not write to topic ...". Perbaiki di tahap develop.
- Lease claim runner (default beberapa menit) bisa habis selama satu gambar 512×768 (~3,5 menit
  untuk dua adegan), dan unggahan berikutnya gagal `attempt.stale`. Kirim heartbeat atau ambil
  claim baru sebelum `collect`.
- `503 busy` dari layanan gambar adalah transien: runner menunggu `Retry-After` (dibatasi 120 s)
  lalu mencoba lagi. Pada pengujian, runner selesai 339 s setelah dua kali menunggu, tanpa HOLD.

## Hasil ukur

Host Dell 5070 (i5-8500T, 6 core, 32 GB, UHD 630, Debian 13), SD 1.5, 512×512, seed 42,
batch 1, 20 langkah kecuali disebut lain, empat prompt (ilustrasi sains, latar, tekstur, cerita).
Angka dari 2026-12-20.

| Backend | Perangkat | Per langkah | 20 langkah | RSS puncak | Catatan |
|---|---|---|---|---|---|
| OpenVINO GenAI 2025.3 | GPU (Gen9 via runtime lama) | 5,5 s | 111 s | 2,4 GB | Render/3D busy 95%; load 17 s |
| OpenVINO GenAI 2025.3 | CPU | 8,3 s | 166 s | 10,0 GB | load 4,6 s |
| stable-diffusion.cpp (Q8_0) | CPU, 6 thread | 21,4 s | ≈ 425 s | — | 10 langkah 212 s |
| stable-diffusion.cpp (fp16) | CPU, 6 thread | 29,8 s | — | — | 10 langkah 298 s |
| stable-diffusion.cpp | Vulkan (Mesa 24.0 & 25.0.7, rilis 820/969/1266) | 20-40 s | gagal | — | GPU hang i915 `ecode 9:1`, `ErrorDeviceLost` di sampling atau VAE decode pada semua percobaan (11 reset) |

Kesimpulan: satu-satunya jalur GPU yang stabil adalah OpenVINO GenAI dengan runtime Intel lama.
Vulkan (ggml) hang di Gen9.5 apa pun versi rilis dan Mesa-nya, jadi tidak dipakai.

Uji ujung-ke-ujung: `generate_image.py` dari runner memanggil layanan ini, 20 langkah,
512×512 dipotong ke 1080×1920, selesai 128 s, GPU busy rata-rata 85,7%, JPEG 54 KB masuk
manifest aset.

### Ukuran non-persegi (orientasi adegan)

Host yang sama, 20 langkah, seed 42, prompt ilustrasi editorial, satu permintaan pada satu
waktu, `memory.peak` cgroup termasuk page cache model (2026-12-20):

| Ukuran | Waktu | Respons | MemUsage puncak | Catatan |
|---|---|---|---|---|
| 512×512 | 128 s | 193 KB | — | dasar |
| 512×640 | 163 s | 540 KB | 8,9 GiB | portrait ringan |
| 512×768 | 210 s | 532 KB | 8,4 GiB | portrait yang dipakai runner untuk adegan 9:16 |
| 512×896 | 284 s | 741 KB | 8,9 GiB | ditolak: OOM saat `mem_limit` 8g |
| 576×1024 | — | — | — | tidak diumumkan: terlalu lambat dan di atas batas memori |

Karena itu `capabilities.sizes` hanya mengumumkan 512×512, 512×640, 640×512, 512×768, 768×512,
dan `mem_limit` default dinaikkan ke 10g (`VE_LOCAL_IMAGE_MEMORY_LIMIT`). Waktu tumbuh lebih
cepat dari jumlah piksel: 1,5× piksel 512×768 menjadi 1,64× waktu 512×512.
