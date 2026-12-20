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
| `studio.image.base_url` (`Studio: Produksi`) | `http://127.0.0.1:20129/v1` |
| `studio.image.model` | `sd15-local` (atau isi yang dilaporkan `/v1/models`) |
| credential `studio.image_api_key` | isi `VE_LOCAL_IMAGE_TOKEN` |
| `studio.image.price_usd` | `0` (listrik dan perangkat sendiri, tidak ada tagihan per gambar) |
| `studio.image.strategy` | `ai_first` atau `stock_first`, sesuai kebijakan |

"Uji koneksi" di tab itu memanggil `GET /v1/models` lewat API, jadi alamat harus terjangkau
dari container API **dan** host runner. Alamat loopback hanya terjangkau dari host; bila API
berjalan di container jaringan Compose, pakai nama layanan `http://image-local:8080/v1` untuk
pengujian dari sisi API, sementara runner host tetap memakai alamat loopback. Pilih satu
alamat yang bisa dijangkau keduanya sebelum mengganti pengaturan production.

## 5. Perilaku dan kegagalan

- Sinkron, satu gambar sekaligus (GPU dipakai bersama render dan TTS). Permintaan kedua saat
  satu generasi berjalan menerima `503 busy` dengan `Retry-After`; `generate_image.py`
  memperlakukannya sebagai galat per adegan, bukan kegagalan task.
- Tidak ada fallback otomatis ke CPU atau ke penyedia berbayar. Yang menentukan adalah
  `studio.image.strategy` dan perilaku runner yang sudah ada.
- Tidak ada pelaporan progres: `sdapi`-style progress tidak disediakan, permintaan selesai saat
  gambar siap (≈ 60-130 detik).
- Aspek gambar: server menerima `size` `WxH` (64..1024, kelipatan 8). Runner saat ini tidak
  mengirim `size`, jadi gambar dibuat 512×512 lalu dipotong ke ukuran adegan oleh
  `to_jpeg()`. Untuk komposisi portrait penuh, kirim `size` sendiri (mis. `512x896`).
- Kode galat stabil: `unauthorized`, `invalid_prompt`, `invalid_size`, `invalid_parameter`,
  `unsupported_n`, `unsupported_response_format`, `busy`, `not_ready`, `generation_failed`,
  `out_of_memory`.

## 6. Rollback

```bash
docker compose -f compose.dev.yaml --profile image-local stop image-local
```

Lalu kembalikan `studio.image.base_url`, `studio.image.model`, dan kredensial ke router
berbayar semula (nilai sebelumnya ada di audit `studio.image_router.tested`). Gambar yang sudah
masuk inventaris tetap sah dan tidak dihapus; provenance-nya mencatat model dan prompt.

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
