# Berkas Adegan (`videos/<video_id>/scenes.json`)

Berkas adegan menyatakan adegan sebuah Deliverable dalam bentuk yang bisa dibaca mesin. `scripts/build_bundle.py` memakainya untuk menyusun bundel render, dan `scripts/evaluate_gates.py` memakainya untuk menilai gerbang.

Setiap handoff punya tepat satu berkas, dikenali dari `handoff_id`.

## Kolom wajib

| Kolom | Isi |
|---|---|
| `deliverable_id` | ID Deliverable. Brief `deliverables/<ID>-*.md` harus ada. |
| `handoff_id` | ID Production Handoff (`PH-...`). |
| `title` | Judul video. |
| `language` | Mis. `id-ID`. |
| `width`, `height`, `fps` | Ukuran dan laju frame. |
| `asset_manifest` | Jalur manifest aset, mis. `topics/assets/<TOPIK>/ASSET-MANIFEST.md`. |
| `scenes` | Daftar adegan, berurutan. |

Tiap adegan:

| Kolom | Isi |
|---|---|
| `id` | ID adegan, mis. `S1`. |
| `assets` | Daftar ID aset yang dipakai. Tiap ID harus ada di manifest, dan berkasnya harus cocok dengan ukuran dan checksum manifest. |
| `screen_text` | Teks di layar. |
| `narration` | Narasi. Harus sama persis dengan kutipan `“...”` di Deliverable Brief; selisih satu karakter menghentikan penyusunan bundel. |

## Kunci `publish` (wajib untuk dikirim)

Metadata publikasi yang dikirim `send_handoff.py` ke intake dan tampil di form QC dan Approval Video Engines sebagai "Dari editorial". `send_handoff.py` menolak handoff tanpa blok ini (semua enam kunci terisi) dan tanpa `taxonomy.themes` pada Topic; `send_handoff.py --audit` menampilkan field yang kosong.

```json
"publish": {
  "description": "Teks deskripsi untuk platform.",
  "tags": ["kata kunci", "lain"]
}
```

Kunci yang diteruskan: `description`, `tags`, `license`, `embeddable`, `public_stats_viewable`, `contains_synthetic_media` (nama dan bentuk sama dengan `schemas/production-handoff.schema.json`). Kunci lain diabaikan. Hanya isi yang memang ditentukan editorial: kalau sebuah pernyataan belum diputuskan (misalnya `contains_synthetic_media`), jangan ditulis, supaya engine memakai default tujuan publikasinya. Deskripsi tidak boleh memuat klaim di luar naskah. Mengubah blok ini mengubah paket, jadi revisi handoff dinaikkan.

## Ukuran dan laju frame

Deliverable baru memakai 30 fps.

| Jenis | Ukuran | Catatan |
|---|---|---|
| Short | 1080x1920 | Default. Sampai 3 menit. |
| Video biasa | 1920x1080 | Hanya bila diminta. Bukan Short, panjang berapa pun. |

## Batas bundel Video Engines

Berlaku hanya bila handoff dikirim sebagai bundel render. Keadaan pada commit `94996a3` milik Video Engines; periksa kontrak terbarunya sebelum bergantung pada angka ini.

- 1080x1920 saja, fps 24, 25, atau 30.
- Paling banyak 40 adegan, 1 sampai 12 gambar per adegan, tiap berkas paling besar 8 MiB.
- Gambar statis tetap didukung pada semua ukuran yang diterima Engines. Handoff Studio dengan shot template 3D memakai bundle versi 6; 3D hanya dirender oleh Remotion. Setiap shot 3D harus memakai template yang terdaftar dan transisi cut berdurasi nol. Lihat [Render Bundle versi 6](https://github.com/udienz/video-engines/blob/main/docs/architecture/render-bundle.md#version-6-deterministic-3d-template-shots). Video yang tidak cocok dengan kontrak bundel tetap dapat dikirim sebagai master MP4 (`send_handoff.py --master`).

## Kunci opsional `video`

Satu kunci opsional tingkat atas bernama `video` (objek) menyimpan keterangan tambahan. Kolom lain tidak berubah arti. Isi yang sudah ditentukan:

| Kunci | Isi |
|---|---|
| `visual_plan` | Rencana visual (`visual-plan.v1`): scene, shot, jenis visual, timing, asset. Skema: `schemas/visual-plan.v1.schema.json`. |

Kunci lain di bawah `video` (mis. `renderer`, `format`) bebas dan tidak dinilai.

Aturannya:
- `build_bundle.py` membaca `video.visual_plan` hanya bila rencana itu sah dan setiap shot-nya punya `asset.ref` yang ada di manifest dan berupa gambar (`.svg`, `.png`, `.jpg`). Dalam kasus itu bundel berformat versi 2 (shot terikat ke kata narasi; hanya gambar yang dipakai shot ikut di zip). Dalam kasus lain, termasuk berkas tanpa `video` atau dengan `video` tanpa rencana, bundel tetap versi 1 dengan bytes yang sama seperti sebelumnya, dan `video` tidak masuk ke `bundle.json`. Rencana yang memenuhi syarat itu tetapi melanggar aturan, tidak menutupi seluruh narasi, atau masih punya aset yang belum `resolved` menghentikan penyusunan bundel.
- `evaluate_gates.py` menilai `video.visual_plan` hanya bila ada, lewat gerbang `visual_plan`. Tanpa rencana, daftar gerbang tidak berubah. Dengan rencana, gerbang ini `HOLD` bila struktur salah, aturan dilanggar (durasi, ritme, pengulangan asset, integritas bukti), narasi tidak tertutup seluruhnya oleh shot, asset belum `resolved`, atau `claim_ref` masih `UNASSIGNED`.
- Footage foto (`.png`, `.jpg`) bisa ikut bundel v1 bila ID asetnya ada di `assets` scene, atau bundel v2 lewat rencana. Bundel v2 baru diterima Video Engines setelah [#179](https://github.com/udienz/video-engines/pull/179) di-merge dan dipasang, dan renderernya belum pernah dijalankan pada bundel v2. Klip video dan animasi dikirim sebagai master MP4 (video-engines [#177](https://github.com/udienz/video-engines/issues/177)).

Perintah (dari akar workspace):

```bash
python3 scripts/plan_visuals.py videos/<video_id>/scenes.json --profile science --write            # perkiraan dari jumlah kata
python3 scripts/plan_visuals.py videos/<video_id>/scenes.json --profile science --voice-dir <audio> --write   # dikunci ke suara
python3 scripts/discover_footage.py videos/<video_id>/scenes.json --all-providers --media-dir <folder video di luar Git> --write   # --all-providers = --provider all --engine (Openverse, Wikimedia, NASA, Pexels, Pixabay lewat engines); atau --provider-dir <folder stok>
python3 scripts/judge_footage.py candidates videos/<video_id>/scenes.json --work <folder kerja di luar Git> --round 0   # foto stok dari engines, dinilai dulu (lihat di bawah)
python3 scripts/judge_footage.py apply videos/<video_id>/scenes.json --work <folder kerja> --round 0 --write
python3 scripts/visual_plan.py videos/<video_id>/scenes.json                                         # aturan dan metrik
```

## Menilai foto stok dari engines

Keputusan: video-engines#183 dan [layanan footage](https://github.com/udienz/video-engines/blob/main/docs/architecture/footage-service-contract.md). Engines mencari dan menyimpan kandidat Pexels dan Pixabay; sesi menilai apakah gambarnya cocok sebelum handoff, tanpa manusia (dikonfirmasi 2026-12-06).

1. `judge_footage.py candidates` meminta foto untuk shot yang belum beres, memeriksa kandidat secara deterministik (lisensi dan provenance seperti `discover_footage.verify`, lebar minimal, rasio, pemakaian ulang) dan mengunduh yang lolos ke folder kerja. Hasilnya `brief-rN.json`.
2. Subagent `video-footage-judge` (konteks terpisah dari yang menulis kueri) melihat gambar dan membandingkannya dengan narasi shot. Ia mengembalikan skor 0 sampai 100, `fits`, dan alasan per kandidat; hasilnya disimpan sebagai `judgments-rN.json`.
3. `judge_footage.py apply` memilih kandidat terbaik dengan `fits` benar dan skor di atas batas (`judging.score_threshold` di `config/visual-planner.json`, awal 80, konservatif), menyimpannya ke manifest, dan menautkannya ke shot. Kandidat tanpa penilaian dihitung tidak cocok.
4. Shot tanpa kandidat lolos diminta ulang dengan kueri lain, paling banyak 2 putaran per paket (`--round 1`, `--round 2`). Setelah putaran terakhir shot itu diganti kartu teks SVG buatan sesi (`still_image`, label konseptual, `fallback_applied` dicatat). Paket tidak ditahan untuk manusia karena footage.
5. Setiap putaran dicatat di `production-handoffs/footage-audit/<handoff_id>-footage-rN.json`: kandidat yang dilihat, skor, alasan, kandidat yang ditolak pemeriksaan deterministik, pilihan akhir, dan penilainya. Pemilik memeriksanya sesudahnya; itu bukan gerbang.

Penilaian selesai sebelum gerbang handoff dinilai, karena keputusan handoff terikat pada revisi paket yang persis. Aturan untuk konten keagamaan substantif tidak berubah: manusia meninjau sebelum handoff. Bukti dan shot dengan `claim_ref` tidak pernah diminta dari stok.

Belum teruji: kemampuan agen menilai gambar belum dijalankan pada rencana nyata, jadi tingkat kesalahannya belum diketahui. Batas skor 80 adalah nilai awal yang konservatif, bukan hasil pengukuran.
