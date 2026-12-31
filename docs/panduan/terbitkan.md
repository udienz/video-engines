# Terbitkan video

Video tidak diterbitkan tanpa keputusan Anda. Satu-satunya pengecualian adalah unggahan otomatis sebagai video privat, dan itu hanya terjadi bila Anda menyalakannya sendiri untuk sebuah tujuan.

## Sekali saja: siapkan logo

Setiap video diberi logo sebelum terbit. Buka **Pengaturan**, **Video**, kartu **Proteksi video**, lalu unggah logo berformat PNG transparan atau SVG. Tanpa logo, video tetap dirender tetapi belum bisa disetujui.

## Sekali saja: sambungkan YouTube

Google meminta setiap pemasangan memakai "aplikasi" miliknya sendiri. Menyiapkannya cukup sekali. Kerjakan di komputer tempat Video Engines terpasang, dan buka dashboard di `https://127.0.0.1:8443`. Google menolak alamat berupa angka lain seperti `192.168.1.20`. Bila dashboard Anda punya nama sendiri dengan HTTPS, pakai nama itu.

1. Buka [Google Cloud Console](https://console.cloud.google.com/) dengan akun Google Anda dan buat satu proyek.
2. Di **API Library**, cari **YouTube Data API v3**, lalu tekan **Enable**.
3. Di **Google Auth Platform**, isi nama aplikasi dan email Anda. Di halaman **Audience**, pilih pengguna **External**, lalu tekan **Publish app**. Bila dibiarkan berstatus Testing, sambungannya putus setiap tujuh hari.
4. Di halaman **Clients**, tekan **Create Client** dan pilih **Web application**. Di **Authorized redirect URIs** isi alamat ini persis:

   ```text
   https://127.0.0.1:8443/api/v1/owner/oauth/callback
   ```

   Bila dashboard dibuka di alamat lain, ganti bagian depannya dengan alamat itu.
5. Salin **Client ID** dan **Client secret**. Secret hanya ditampilkan sekali.
6. Di dashboard buka **Pengaturan**, **Penerbitan**, lalu isi kedua nilai itu. Tambahkan tujuan untuk kanal Anda, tekan **Sambungkan**, dan pilih kanalnya di halaman Google. Google memperingatkan bahwa aplikasi belum diverifikasi. Itu aplikasi yang baru saja Anda buat sendiri.
7. Di bagian **Footer deskripsi**, isi alamat kanal Anda.

Setelah menyambungkan YouTube, kartu tujuannya di **Pengaturan**, **Penerbitan** menawarkan dua pilihan: unggah otomatis sebagai privat begitu video lolos pemeriksaan, atau tunggu persetujuan Anda untuk tiap video. Pilihan awalnya menunggu persetujuan, dan bisa diubah kapan saja dengan tombol **Nyalakan unggah otomatis**. Video yang dibuat di Studio tetap menunggu tombol terbitkan dari Anda, apa pun pilihannya.

Video yang diunggah ke YouTube berstatus privat sampai Anda mengubah siapa yang boleh melihatnya di **Pengaturan**, **Penerbitan**.

Untuk kanal lain ada panduan [Instagram](../runbooks/instagram-setup.md) dan [TikTok](../runbooks/tiktok-setup.md), berbahasa Inggris.

## Setiap video

1. Buka videonya dari **Ringkasan** atau **Studio**, lalu pilih tab **Terbitkan**.
2. Tonton sampai selesai. Periksa fakta, ejaan, suara, dan gambarnya. Pemeriksaan otomatis hanya menilai hal teknis seperti ukuran gambar dan suara.
3. Lihat tujuan yang akan menerima video. Judul, deskripsi, dan tag sudah terisi. Bila ingin mengubahnya atau mengatur jadwal tayang, buka **Metadata untuk platform dan jadwal tayang**.
4. Baca baris di atas tombol: di situ tertulis siapa yang bisa menonton videonya di YouTube, misalnya **Privat: hanya Anda** atau **Publik: semua orang bisa menonton**. Bila tidak sesuai, tekan **Ubah siapa yang bisa menonton** dulu.
5. Tekan **Setujui & terbitkan**. Bila tujuannya hanya YouTube, tombolnya sendiri menyebut publik, tidak terdaftar, atau privat. Bila yang tampil adalah pilihan **Tujuan publikasi**, pilih tujuannya dulu, lalu tekan **Setujui & serahkan**.

Keputusan ini final untuk video dan tujuan itu. Bila hasilnya belum pas, tekan **Minta revisi** atau **Tolak**.

## Setelah ditekan

Tab yang sama menampilkan keadaan unggahan. **Terbit** berarti unggahannya selesai, dan ada tautan ke videonya. Di YouTube videonya tetap privat bila pengaturan siapa yang boleh melihat belum diubah. Bila tertulis menunggu percobaan ulang atau tertunda karena kuota, sistem mencoba lagi sendiri. Bila tertulis hasil belum pasti, periksa kanal Anda sebelum melakukan apa pun, supaya video tidak terunggah dua kali.
