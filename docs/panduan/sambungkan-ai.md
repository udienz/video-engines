# Sambungkan AI

Video Engines memakai layanan AI milik Anda untuk menulis naskah dan membuat gambar. Cukup disambungkan sekali, lewat dashboard.

## Yang perlu disiapkan

Dari penyedia AI Anda, siapkan tiga hal:

- **Alamat (URL)** yang berakhiran `/v1`. Di dokumentasi penyedia biasanya disebut *base URL* untuk API yang "OpenAI-compatible".
- **Kunci API.** Perlakukan seperti kata sandi: jangan dikirim ke orang lain atau ditulis di berkas. Bila penyedianya bisa, buat kunci khusus untuk Video Engines dengan batas belanja sendiri. AI penulis membaca halaman web sambil memakai kunci itu, jadi batas belanja membatasi kerugian bila kunci disalahgunakan.
- **Nama model.** Pilih model teks yang bisa memakai alat (*tool calling*) dan menampung percakapan sekurangnya 96.000 token.

Pemakaian AI ditagih oleh penyedia itu, bukan oleh Video Engines. Pastikan saldonya ada.

## 1. Isi AI teks

Buka **Pengaturan**, tab **AI & Biaya**. Pada kartu **AI teks (chat)**, tekan **Tambah router chat**. "Router" di sini berarti alamat layanan AI Anda.

![Kartu AI teks dengan kolom URL, kunci API, dan model](gambar/sambungkan-ai.webp)

1. Isi **URL router** dan **Kunci API untuk URL ini**.
2. Tekan **Uji koneksi**. Bila muncul "Tersambung", daftar modelnya sudah dimuat.
3. Ketik nama model di kolom **Model**, lalu pilih dari daftar.
4. Tekan **Simpan router chat**. Setelah tersimpan, muncul tautan **Lanjut membuat video**.

Uji koneksi hanya membaca daftar model, jadi tidak berbiaya. Uji ini juga tidak memeriksa saldo.

Anda boleh menambah sampai dua router cadangan. Cadangan dipakai bila router utama menolak sebelum pekerjaan dimulai.

## 2. Isi AI gambar

Di bawahnya ada kartu **AI gambar** dengan kolom yang sama. Isi dengan model pembuat gambar, uji, lalu tekan **Simpan koneksi**. Alamatnya boleh sama dengan AI teks bila penyedianya menyediakan keduanya.

Tanpa AI gambar, adegan memakai foto dan ilustrasi yang tersedia, dan video bisa tertahan bila ada adegan yang tidak mendapat gambar.

## 3. Atur batas pemakaian

Masih di tab yang sama, kartu **Penyedia AI dan batasnya**:

- **Batas token per video** sudah terisi 12 juta. Produksi berhenti dan memberi tahu Anda bila batas itu tercapai.
- **Batas token per hari** kosong, artinya tanpa batas. Isi bila Anda memakai jadwal otomatis.

Sekarang lanjutkan ke [Buat video pertama](video-pertama.md).

## Bila tidak berhasil

| Yang Anda lihat | Yang dilakukan |
|---|---|
| "Periksa URL dan kunci router, lalu uji lagi" | Pastikan URL berakhiran `/v1` dan kuncinya disalin utuh, tanpa spasi |
| Router ada di komputer yang sama, tetapi tidak tersambung | Jangan pakai `localhost` atau `127.0.0.1`. Pakai alamat IP komputer itu di jaringan, misalnya `http://192.168.1.20:8000/v1` |
| Tugas menunggu dengan alasan `opencode.route_unconfigured` | AI teks belum disimpan. Ulangi langkah 1 |
| Tugas tertahan dengan alasan `opencode.budget_exhausted` | Saldo atau kuota di penyedia habis. Isi saldonya, lalu tekan **Coba lagi** pada tugas itu |
