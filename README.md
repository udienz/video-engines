# Video Engines

Tulis sebuah ide, lalu Video Engines menulis naskahnya, menyiapkan gambar dan suara, merender videonya, dan memeriksa hasilnya. Anda menonton hasilnya dan memutuskan apakah diterbitkan. Sistemnya berjalan di komputer Anda sendiri; hanya AI untuk naskah dan gambar yang memakai penyedia luar.

Bisa untuk video pendek tegak maupun video panjang mendatar, dalam bahasa Indonesia atau Inggris.

## Yang dibutuhkan

| Kebutuhan | Keterangan |
|---|---|
| Komputer | Linux 64-bit (x86-64) dengan RAM minimal 8 GB, nyaman di 16 GB, dan ruang kosong minimal 20 GB. [Windows, Mac, dan ARM](docs/install-windows-mac.md) sudah disiapkan tetapi belum dicoba orang |
| Program | Docker Engine 24 ke atas dengan Compose, dan `git`. Tidak perlu `make` atau Python |
| Akun AI | Kunci dari penyedia AI untuk menulis naskah. Pemakaiannya dibayar ke penyedia itu. Kunci untuk gambar AI tidak wajib |
| Kanal | Akun YouTube, Instagram, atau TikTok, hanya bila ingin menerbitkan dari sini |

## Mulai

1. Pasang dengan satu perintah, runner pembuat video ikut terpasang ([langkah lengkap](docs/panduan/pasang.md)):

   ```bash
   git clone https://github.com/udienz/video-engines.git && cd video-engines && ./install.sh
   ```

   Untuk server produksi dengan disk khusus, lihat [panduan produksi](INSTALL.md) (berbahasa Inggris).
2. [Buat video pertama](docs/panduan/video-pertama.md).
3. [Terbitkan video](docs/panduan/terbitkan.md).

Ada yang macet? Buka [Bila ada masalah](docs/panduan/bila-ada-masalah.md). Bila Anda dibantu agen AI, beri ia [panduan untuk agen](docs/agents/README.md).

## Untuk pengembang

Mulai dari [Lingkungan Developer](docs/development.md) dan [prinsip arsitektur](docs/architecture/principles.md). Semua dokumen lain ada di [daftar dokumentasi](docs/README.md).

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

- [Decision records](docs/decisions/README.md) adalah sumber keputusan arsitektur, dan [Implementation Guide](IMPLEMENTATION_GUIDE.md) mengatur urutan pengerjaan. Bila dokumen bertentangan, ikuti hierarki di Implementation Guide dan laporkan konfliknya.
- [Implementation Roadmap](docs/implementation-roadmap.md) memuat status dan buktinya; [milestones](https://github.com/udienz/video-engines/milestones) dan [issues](https://github.com/udienz/video-engines/issues) memuat daftar pekerjaan.
- [AGENTS.md](AGENTS.md) berisi aturan untuk agen coding, dan [UI Design Guardrails](UI-DESIGN-RULES.md) aturan tampilan.
- [udienz/auth](https://github.com/udienz/auth) adalah layanan login OIDC yang bisa dipakai bersama sistem ini.

## Lisensi

Kode di sini berlisensi MIT. Komponen pihak ketiga tetap memakai lisensinya masing-masing; lihat [Third-Party Notices](THIRD_PARTY_NOTICES.md) dan [hasil auditnya](docs/decisions/public-licence.md).
