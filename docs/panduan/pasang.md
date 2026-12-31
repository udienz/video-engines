# Pasang satu perintah

Halaman ini untuk Anda yang ingin menjalankan Video Engines di komputer atau server sendiri, tanpa mengedit berkas. Semuanya, termasuk bagian yang menulis naskah video (runner), terpasang oleh satu perintah.

## Yang Anda butuhkan

- Komputer atau server dengan [Docker](https://docs.docker.com/get-docker/), memori 8 GB untuk Docker, dan ruang kosong 20 GB. Linux x86-64 adalah yang sudah diuji. Windows, Mac, dan ARM: [catatan khusus](../install-windows-mac.md) (belum diuji di komputer sungguhan).
- Akun layanan AI untuk menulis naskah (alamat, nama model, dan kunci). Anda memasukkannya di dashboard setelah pemasangan, bukan di berkas.

## Pasang

```bash
git clone https://github.com/udienz/video-engines.git
cd video-engines
./install.sh
```

Skrip lebih dulu mengunduh image jadi untuk versi yang terpasang dari `ghcr.io/udienz` (diterbitkan tiap rilis oleh `.github/workflows/publish-images.yml`). Kalau versi itu belum punya image jadi, atau paketnya belum publik, semua bagian dibangun dari sumbernya: sekitar 20 sampai 40 menit, tergantung komputer dan jaringan. Setelah itu skrip:

1. memeriksa Docker, memori, dan disk, dan menyebut apa yang kurang;
2. membuat semua kata sandi dan kunci sendiri (folder `secrets/`, tidak pernah ditampilkan);
3. menyalakan semuanya, termasuk runner, pembuat suara, dan pembuat video;
4. mencetak **kode pemulihan** dan tautan untuk membuat akun pertama.

Menjalankan `./install.sh` lagi aman: tidak ada rahasia atau data yang ditimpa.

Buka alamat yang tercetak (biasanya `https://127.0.0.1:8443`). Browser memperingatkan soal sertifikat karena dibuat oleh komputer Anda sendiri; lanjutkan saja. Buat akun lewat tautan sekali pakai itu.

Supaya komputer lain di jaringan rumah bisa membuka dashboard: `./install.sh --address 192.168.1.20` (alamat IP komputer ini).

### Supaya runner bisa menulis video

Ikuti [Sambungkan AI](sambungkan-ai.md) (alamat, kunci, model). Tanpa itu permintaan video menunggu dengan alasan `opencode.route_unconfigured`; tidak ada yang rusak.

## Lisensi komponen: baca sebelum dipakai untuk usaha

Video digambar oleh Remotion, yang bukan perangkat lunak bebas. Gratis untuk perorangan dan perusahaan di bawah ukuran tertentu; perusahaan yang lebih besar perlu lisensi sendiri dari [remotion.dev](https://www.remotion.dev/license). Daftar lengkap komponen dan lisensinya ada di [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md). Ini catatan teknis, bukan nasihat hukum.

## Kode pemulihan: simpan satu kali

Kunci yang melindungi semua API key di dashboard disimpan terenkripsi di `backups/credential-key.enc`. Kode pemulihan yang tercetak di akhir pemasangan adalah satu-satunya cara membukanya, dan tidak disimpan di mana pun. Simpan di pengelola kata sandi atau catat di kertas. Anda butuh kode itu hanya saat pindah ke komputer baru; tanpa kode, data tetap kembali dan Anda cukup memasukkan ulang API key.

## Perbarui

```bash
./update.sh
```

Skrip membangun versi baru sementara yang lama tetap jalan, menyalin database, lalu berpindah. Kalau versi baru tidak sehat, database dikembalikan dan versi sebelumnya menyala lagi, tanpa langkah dari Anda. Video, pengaturan, dan akun tetap.

## Cadangan

Database disalin otomatis tiap hari ke volume Docker `solo-backups` (14 salinan terakhir). `./update.sh` juga menaruh salinan di folder `backups/db/`. Yang tidak ikut: file media video, karena bisa dibuat ulang. Salin folder `backups/` ke tempat lain secara berkala (flashdisk atau penyimpanan awan); itu yang dibawa ke komputer baru.

## Pindah ke komputer baru

1. Di komputer baru: `git clone ...`, lalu `./install.sh`.
2. Salin folder `backups/` dari komputer lama ke folder `video-engines` yang baru.
3. `./restore.sh backups/db/<berkas>.dump`, masukkan kode pemulihan saat diminta.
4. Masuk dengan akun lama.

## Kalau ada yang gagal

| Yang tampak | Artinya | Yang dilakukan |
|---|---|---|
| `Docker is installed but this user cannot use it` | Pengguna ini belum boleh memakai Docker | `sudo usermod -aG docker $USER`, keluar lalu masuk lagi |
| `Only N GB of disk is free` | Disk kurang dari 10 GB | Kosongkan disk, jalankan lagi |
| `Something did not become healthy` | Satu bagian tidak sehat | Lihat nama bagian di tabel yang tercetak; `docker compose ... logs <nama>`; `./install.sh` lagi aman |
| Port 8443 dipakai | Program lain memakai port itu | Isi `VE_DEV_HTTPS_PORT=9443` di `.env`, jalankan `./install.sh` lagi |
| Tugas video menunggu | Belum ada rute chat AI | [Sambungkan AI](sambungkan-ai.md) |
