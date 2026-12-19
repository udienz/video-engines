# Akuisisi aset visual (Wave F, F01–F02)

Acquisition membaca sumber publik untuk satu brief, memilih satu kandidat, memetakan gaya ke parameter
`compose@2`, lalu menulis metadata kandidat untuk ditinjau pemilik. Semua langkah berjalan di atas
lifecycle `visual_asset_job` yang sudah ada dengan `kind = 'acquire'`; tidak ada tabel run, tabel
langkah, status baru, subprocess, atau router kedua.

## Permukaan pemilik

| Rute | Cara akses | Isi |
| --- | --- | --- |
| `POST /v1/owner/visual-assets/acquisitions` | sesi pemilik + CSRF + `Idempotency-Key` | Antrekan satu akuisisi. `url` harus HTTPS, `brief` 1–4000 karakter, `limits` boleh mengetatkan tetapi tidak melebihi batas server |
| `GET /v1/owner/visual-assets/acquisitions` | sesi pemilik | Halaman akuisisi terbaru |
| `GET /v1/owner/visual-assets/acquisitions/{job_id}` | sesi pemilik | Status, langkah, sisa budget, pemakaian per langkah |
| `GET /v1/owner/visual-assets/acquisitions/{job_id}/events` | sesi pemilik | Jejak audit: langkah mulai, selesai, gagal, dan hasil akhir |
| `POST .../{job_id}/pause\|resume\|cancel\|retry` | sesi pemilik + CSRF | Aksi job yang sama dengan antrean kerja |

`Idempotency-Key` terikat ke pemilik dan hash kanonis permintaan (setelah batas server diterapkan).
Key yang sama dengan permintaan berbeda ditolak `409 visual.acquire.idempotency_conflict`. Query string
URL tidak pernah disimpan; hanya origin dan path.

## Pipeline dan batas

Tiga langkah deterministik berurutan: `pick_resource`, `map_style`, `write_metadata`. Tiap langkah adalah
satu panggilan router utama (9router, OpenAI-compatible, `response_format` JSON schema ketat), diulang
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
| `max_download_bytes` | 50 MiB | 50 MiB |
| `max_tokens` | 60.000 | 60.000 |
| `max_active_seconds` | 900 | 900 |

Token direservasi sebelum panggilan. Router yang tidak melaporkan `usage` ditagih sebesar reservasi dan
ditandai `tokens_estimated = true`, bukan nol. Budget atau tenggat yang habis menghasilkan
`needs_action` dengan kode dan `next_action` eksplisit, bukan eksekusi lanjut.

Default `VE_VISUAL_ACQUIRE_ENABLED=false`: job yang diklaim saat fitur mati berakhir `needs_action`
dengan `acquire.disabled`. URL router, model, dan API key (kredensial terenkripsi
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

## Migrasi dan uji

Migrasi `0030_visual_acquire.py` hanya memperlebar constraint `kind_valid` dengan `acquire`
(`down_revision = 0029`). Tes unit: `tests/unit/test_visual_acquire_{skills,tools,router}.py`.
Tes integrasi PostgreSQL: `tests/integration/test_visual_acquire.py` (fake router, tanpa biaya).
