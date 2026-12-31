# Memasang di Windows, Mac, dan ARM

> **Windows 11 sudah diuji di satu laptop sungguhan** (Core i3-1215U, RAM 16 GB, WSL2 dan Docker Desktop): `./install.sh` selesai dan dashboard terbuka, dengan memori Docker 10 GB lewat `.wslconfig`. Pemasangan pertama membangun semua bagian dalam sekitar 11 menit. Mac belum diuji; untuknya hanya bagian yang bisa dijalankan otomatis di GitHub yang diperiksa (lihat [Yang sudah diperiksa](#yang-sudah-diperiksa)). Kalau ada langkah yang gagal, laporkan di [Issues](https://github.com/udienz/video-engines/issues) beserta hasil `python3 scripts/preflight.py`.

Video Engines berjalan di dalam Docker. Di Windows dan Mac, Docker memakai komputer Linux kecil di dalam komputer Anda, dan komputer kecil itu hanya mendapat sebagian memori.

## Kebutuhan komputer

| Kebutuhan | Minimal | Disarankan |
|---|---|---|
| Memori komputer | 16 GB | 32 GB |
| Memori untuk Docker | 8 GB | 16 GB |
| Ruang disk kosong | 20 GB | 60 GB |

Bawaannya, WSL2 dan Docker Desktop di Mac hanya memakai separuh memori komputer. Karena itu komputer 8 GB kemungkinan tidak cukup untuk membuat suara dan gambar bergerak.

## Windows 11 (lewat WSL2)

1. Buka **PowerShell** sebagai administrator, jalankan `wsl --install -d Ubuntu-24.04`, lalu nyalakan ulang komputer. Buka **Ubuntu** dari menu Start dan buat nama serta kata sandi.
2. Pasang [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/). Di **Settings > VM resources > WSL integration**, nyalakan **Ubuntu-24.04**.
3. Kalau `preflight.py` di bawah memperingatkan soal memori, buat berkas `C:\Users\<nama Anda>\.wslconfig` berisi:

   ```ini
   [wsl2]
   memory=12GB
   ```

   Jalankan `wsl --shutdown` di PowerShell, lalu buka Ubuntu lagi.
4. Di jendela **Ubuntu**, bukan PowerShell:

   ```bash
   sudo apt-get update && sudo apt-get install -y make git python3
   cd ~
   ```

   Simpan proyek di `~`, bukan di `/mnt/c`: berkas di `/mnt/c` jauh lebih lambat dan izin berkas rahasianya tidak berlaku.
5. Lanjutkan ke [Menjalankan](#menjalankan).

## Mac

1. Pasang [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/) sesuai prosesor Mac Anda (Apple Silicon atau Intel).
2. Di **Settings > VM resources > Advanced**, beri memori minimal 8 GB.
3. Pasang alat baris perintah dengan `xcode-select --install`, dan Python 3.11 atau lebih baru, misalnya dengan `brew install python`.
4. Lanjutkan ke [Menjalankan](#menjalankan) di aplikasi **Terminal**.

## Menjalankan

```bash
git clone https://github.com/udienz/video-engines.git
cd video-engines
./install.sh                    # membangun, membuat semua rahasia, menyalakan semuanya; di akhir muncul tautan akun pertama
```

Buka tautan di akhir layar, lalu isi nama dan passphrase untuk membuat akun pertama. Tautan berlaku satu kali selama satu jam. Setelah itu dashboard ada di `https://127.0.0.1:8443`. Browser memperingatkan soal sertifikat karena sertifikatnya dibuat di komputer Anda sendiri. Langkah lengkapnya ada di [Pasang satu perintah](panduan/pasang.md).

## Yang berbeda di Apple Silicon dan ARM64

Lima alat pembuat gambar dan model 3D tidak ikut dipasang: Sculta, Hullyeah, BoneDry, dan Clipen hanya punya versi x86-64, sedangkan Jolteon gagal dibangun di ARM64. Adegan yang membutuhkannya memakai gambar, dan videonya tetap jadi. HyperFrames, pembuat video kedua, mati di pemasangan ini; Remotion yang dipakai.

## Yang sudah diperiksa

Pemeriksaan otomatis [`platforms.yml`](../.github/workflows/platforms.yml) berjalan saat berkas pemasangan berubah:

| Sistem | Yang dijalankan | Yang tidak diperiksa |
|---|---|---|
| Linux ARM64 | Membangun semua bagian utama dan pembuat video, menyalakannya, menjalankan satu tugas percobaan | Membuat video sungguhan |
| Windows dengan WSL2 | Memasang Docker di Ubuntu, menyalakan semua bagian utama, menjalankan satu tugas percobaan | Docker Desktop, pembuat video |
| Mac Apple Silicon | Menyiapkan pengaturan dan berkas rahasia, membaca berkas Docker | Docker Desktop dan menjalankan apa pun, karena komputer GitHub itu tidak bisa menjalankan Docker |

## Lisensi

Remotion, yang menggambar videonya, gratis untuk perorangan dan perusahaan kecil. Perusahaan di atas batas lisensinya perlu membeli lisensi sendiri. Daftar lengkap: [Third-Party Notices](../THIRD_PARTY_NOTICES.md).
