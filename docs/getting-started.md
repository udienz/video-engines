# Getting Started

Panduan ini ditujukan untuk pembaca yang belum mengenal Video Engines maupun arsitektur aplikasi produksi video. Mulai dari memahami tujuan sistem, mengenali bagian-bagiannya, lalu mengikuti alur data dari permintaan produksi sampai hasil akhir.

## 1. Apa itu Video Engines?

Video Engines adalah platform yang mengatur pekerjaan teknis produksi video. Ia bukan aplikasi untuk menulis ide atau naskah, dan bukan satu program render tunggal.

Bayangkan sebuah studio produksi:

- Tim editorial menyiapkan konsep, riset, naskah, storyboard, dan paket materi.
- Manajer produksi menerima pekerjaan, memecahnya menjadi tahapan, menentukan urutan, dan memilih perangkat yang tersedia.
- Operator menjalankan pekerjaan khusus seperti membuat suara, mengolah gambar, merender video, atau memeriksa hasil.
- Gudang menyimpan file hasil dan versi yang sudah tervalidasi.
- Pemeriksa kualitas dan pemilik memberi keputusan sebelum hasil diterbitkan.

Video Engines dirancang untuk menjadi sistem operasional yang menghubungkan peran-peran tersebut.

Platform tidak dibatasi untuk video pendek. Setiap pekerjaan dapat menentukan durasi, rasio aspek, resolusi, codec, bahasa, jenis konten, mesin pemrosesan, dan tujuan distribusinya sendiri.

## 2. Apa yang bukan tanggung jawabnya?

Repositori [Video Editorial](https://github.com/udienz/video-editorial) tetap menjadi sumber kebenaran untuk:

- Identitas dan aturan merek.
- Katalog topik dan konsep.
- Riset, klaim, sumber, dan catatan verifikasi.
- Story treatment, naskah, storyboard, dan brief editorial.
- Kebijakan editorial serta keputusan handoff.

Video Engines menerima paket editorial melalui kontrak yang disepakati, memvalidasi paket itu, lalu mengelola pekerjaan produksinya. Jangan menyalin katalog editorial ke repositori ini.

## 3. Istilah dasar

| Istilah | Arti sederhana |
|---|---|
| Deliverable | Satu hasil yang diminta, misalnya satu video dengan format dan tujuan tertentu |
| Job | Catatan pekerjaan produksi yang dibuat sistem |
| Workflow | Urutan dan hubungan antarpekerjaan untuk menghasilkan deliverable |
| Task | Satu unit pekerjaan yang dapat dijadwalkan ke worker |
| Orchestrator | Pengatur status, ketergantungan, jadwal, retry, dan pemulihan |
| Worker | Proses/komponen yang benar-benar menjalankan pekerjaan |
| Node | Mesin atau lingkungan komputasi tempat worker berjalan |
| Contract | Aturan data dan komunikasi yang harus dipatuhi komponen |
| Artifact | File atau hasil digital yang dihasilkan atau digunakan dalam proses |
| Artifact ID | Identitas artefak yang tidak bergantung pada lokasi file di satu mesin |
| QC | Quality control, yaitu pemeriksaan hasil produksi |
| HOLD | Status berhenti sementara yang memerlukan pemeriksaan atau tindakan manusia |
| DAG | Directed Acyclic Graph; peta task berarah tanpa siklus |
| Lease | Hak eksekusi sementara yang memiliki masa berlaku |
| Heartbeat | Sinyal berkala bahwa worker masih hidup |
| Fencing/generation | Nomor generasi untuk menolak hasil terlambat dari eksekusi lama |
| Idempotent | Operasi yang aman diulang tanpa menggandakan efek yang tidak diinginkan |

## 4. Cara berpikir tentang arsitektur

Sistem dibagi menjadi dua bidang besar.

### Control Plane — mengatur pekerjaan

Control Plane menerima permintaan melalui API, menyimpan status di PostgreSQL, memvalidasi workflow, menentukan task mana yang siap, memilih worker yang memenuhi syarat, dan mengawasi hasilnya.

Control Plane tidak seharusnya menjalankan render panjang di dalam handler permintaan API.

### Execution Plane — mengerjakan task

Execution Plane terdiri dari Worker Gateway dan worker. Worker menjalankan tugas sesuai kontrak: misalnya pemrosesan AI, media, rendering, pemeriksaan kualitas, atau publikasi.

Worker tidak boleh mengubah status operasional secara langsung di database. Worker berkomunikasi melalui Worker Gateway/API.

### Infrastruktur pendukung

- PostgreSQL menyimpan status dan metadata operasional.
- Redis menjadi perantara pengiriman task Dramatiq, bukan sumber kebenaran status.
- NAS menyimpan artefak produksi yang tahan lama.
- SSD lokal menjadi workspace, cache, dan scratch sementara.
- Google Drive menjadi tujuan backup/arsip off-site, bukan lokasi render aktif.

Rincian hubungan antarkomponen ada di [Arsitektur](architecture.md).

## 5. Status implementasi saat ini

Pemeriksaan terhadap branch `main` pada 1 Desember 2026 menunjukkan bahwa repositori sudah memiliki dokumen arsitektur dan keputusan MVP yang cukup rinci, tetapi sebagian besar direktori aplikasi, layanan, package, dan worker masih berupa kerangka README.

Karena itu:

- Dokumen desain dapat dibaca dan digunakan untuk memahami target sistem.
- `IMPLEMENTATION_GUIDE.md` menjelaskan urutan implementasi yang harus diikuti.
- Folder `apps/`, `services/`, dan `workers/` menunjukkan batas tanggung jawab yang direncanakan, bukan bukti bahwa aplikasi sudah tersedia.
- Belum ada dasar yang cukup untuk menyatakan bahwa dashboard, API, database migration, worker, atau deployment stack sudah bisa dijalankan.
- Belum ada perintah instalasi atau perintah start yang dapat dijamin berhasil dari isi repositori yang diperiksa.

**Jangan menganggap proyek siap dijalankan hanya karena struktur folder dan keputusan teknisnya sudah ada.** Panduan instalasi operasional perlu dilengkapi setelah manifest dependensi, kode aplikasi, konfigurasi deployment, dan tes runnable tersedia.

## 6. Urutan memahami repositori

1. Baca `README.md` untuk tujuan dan aturan utama proyek.
2. Baca `AGENTS.md` sebelum melakukan perubahan kode.
3. Baca `IMPLEMENTATION_GUIDE.md` untuk urutan implementasi dan definisi selesai.
4. Baca [Komponen repositori](components.md) untuk memahami folder dan batas tanggung jawab.
5. Baca [Alur kerja](workflow.md) untuk mengikuti satu job dari intake sampai publikasi.
6. Baca [Input dan output](inputs-and-outputs.md) untuk mengetahui data yang masuk dan hasil setiap tahap.
7. Baca decision record terkait sebelum mengubah perilaku sistem.

## 7. Siklus pengembangan ketika implementasi dimulai

Alur kerja pengembangan yang diwajibkan:

1. **Reconnaissance:** periksa tree, kode yang sudah ada, manifest, tes, CI, dan keputusan yang relevan.
2. **Rencana:** tentukan domain terdampak, dependensi, urutan perubahan, risiko, dan dampak kompatibilitas.
3. **Kontrak:** telusuri API, skema, task, event, dan artefak sebelum mengubah antarmuka.
4. **Implementasi kecil:** kerjakan satu irisan fungsional yang lengkap; hindari membangun semua UI atau pipeline media sekaligus.
5. **Pengujian:** tambahkan atau perbarui tes unit, kontrak, integrasi, pemulihan, dan end-to-end yang relevan.
6. **Operasionalisasi:** perbarui konfigurasi, contoh, dokumentasi API, dan runbook.
7. **Verifikasi:** jalankan pemeriksaan yang relevan dan laporkan hasil sebenarnya, termasuk yang gagal atau belum dilakukan.

Fitur baru dianggap selesai jika kode, tes otomatis, konfigurasi/dokumentasi operasional, serta perilaku kegagalan dan pemulihannya tersedia. Checklist atau dokumen rancangan saja tidak cukup.

## 8. Hal yang belum boleh diasumsikan

- Tidak ada asumsi semua video berdurasi 120 detik atau selalu 9:16.
- Tidak ada asumsi satu mesin render atau satu jenis akselerator.
- Tidak ada asumsi setiap worker dapat melakukan checkpoint/resume.
- Tidak ada asumsi semua adaptor dapat melaporkan persentase progres.
- Tidak ada asumsi Redis adalah sumber status task.
- Tidak ada asumsi editorial AUTO_ACCEPT berarti publikasi otomatis.
- Tidak ada asumsi task yang selesai diproses otomatis boleh diterbitkan tanpa gerbang approval produksi.

## 9. Bacaan berikutnya

- [Komponen repositori](components.md)
- [Arsitektur](architecture.md)
- [Alur kerja produksi](workflow.md)
- [Input dan output](inputs-and-outputs.md)
- [Keputusan MVP](decisions/README.md)
- [Panduan implementasi](../IMPLEMENTATION_GUIDE.md)
