# Getting Started

Panduan ini ditujukan untuk pembaca yang belum mengenal Video Engines maupun arsitektur aplikasi produksi video. Mulai dari memahami tujuan sistem, mengenali bagian-bagiannya, lalu mengikuti alur data dari permintaan produksi sampai hasil akhir.

## 1. Apa itu Video Engines?

Video Engines adalah platform untuk mengelola produksi video dari permintaan sampai hasil. Studio di dalamnya dapat menyimpan definisi editorial sekaligus mengatur pekerjaan teknis; jalur lain dapat memakai katalog Git Video Editorial. Platform ini bukan satu program render tunggal.

Bayangkan sebuah studio produksi:

- Pemilik Video menyiapkan materi melalui Studio, atau melalui katalog Git untuk Video yang dimiliki Video Editorial.
- Manajer produksi menerima pekerjaan, memecahnya menjadi tahapan, menentukan urutan, dan memilih perangkat yang tersedia.
- Operator menjalankan pekerjaan khusus seperti membuat suara, mengolah gambar, merender video, atau memeriksa hasil.
- Gudang menyimpan file hasil dan versi yang sudah tervalidasi.
- Pemeriksa kualitas dan pemilik memberi keputusan sebelum hasil diterbitkan.

Video Engines dirancang untuk menjadi sistem operasional yang menghubungkan peran-peran tersebut.

Platform tidak dibatasi untuk video pendek. Setiap pekerjaan dapat menentukan durasi, rasio aspek, resolusi, codec, bahasa, jenis konten, mesin pemrosesan, dan tujuan distribusinya sendiri.

## 2. Apa yang bukan tanggung jawabnya?

Video Engines menyediakan Studio sebagai katalog editorial sekaligus jalur produksi untuk Video dengan `owner = studio`. Studio tidak memerlukan checkout atau layanan repositori eksternal untuk membuat dan menjalankan produksi.

Untuk Video dengan `owner = git`, repositori [Video Editorial](https://github.com/udienz/video-editorial) menjadi katalog sumber. Video Engines dapat menerima paketnya melalui kontrak intake. Satu Video hanya dimiliki salah satu katalog; jangan membuat duplikat lintas jalur.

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

### Control Plane: mengatur pekerjaan

Control Plane menerima permintaan melalui API, menyimpan status di PostgreSQL, memvalidasi workflow, menentukan task mana yang siap, memilih worker yang memenuhi syarat, dan mengawasi hasilnya.

Control Plane tidak seharusnya menjalankan render panjang di dalam handler permintaan API.

### Execution Plane: mengerjakan task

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

Per 1 Desember 2026, **Milestone 0 sampai Milestone 5 sudah selesai** dan Milestone 6 sedang dikerjakan menurut [Implementation Roadmap](implementation-roadmap.md).

Yang sudah tersedia:
- Workspace Python (uv), formatting, lint, type checking, test runner, dan perintah developer.
- Kerangka layanan API, Orchestrator, dan Worker Gateway dengan health/readiness, logging, dan validasi konfigurasi.
- Docker Compose untuk dependensi dan layanan pengembangan.
- PostgreSQL dengan migrasi awal serta constraint durable.
- Kontrak data berversi untuk workflow definition, dispatch message, artifact reference, serta permintaan dan hasil intake.
- Workflow Engine sebagai service layer Python: draft, validasi, publish versi immutable, proyeksi node/edge, rollback, dan pembuatan workflow instance.
- Eksekusi task di Orchestrator: state machine, attempt dengan lease dan fencing, penjadwal, outbox ke Dramatiq, rekonsiliasi, notifikasi HOLD, dan `/metrics`. Semuanya diuji dengan worker tiruan dan worker sungguhan.
- Worker Gateway, dispatch agent, SDK worker, worker echo, dan ingress HTTPS (M5).
- Artifact Storage di sebuah direktori (promosi terverifikasi dan pemulihan), adaptor transcode FFmpeg, dan intake editorial (M6).
- Task yang membaca aset paket, QC teknis (`media.qc`), gerbang approval, publishing handoff, API pemilik, dan dashboard (M7).
- Tes otomatis dan CI, termasuk satu alur dari intake sampai publishing handoff dengan FFmpeg asli (dijalankan di lokal, bukan di CI) dan [peta skenario gangguan](testing/fault-scenarios.md). CI melewati job berat bila yang berubah hanya dokumentasi.

Yang belum selesai:
- NAS belum dipilih atau diuji, dan backup ke tujuan off-site belum diuji di host (sisa M6).
- Adaptor TTS dan Remotion, serta adaptor publikasi.
- Login di jalur LAN dan Cloudflare Access belum diuji di host (sisa M7).
- Validasi di hardware pemilik, benchmark, dan rilis MVP (M8). Lihat [release checklist](runbooks/release-checklist.md).

Tipe task yang ada: `media.transcode`, `media.qc`, dan `test.echo` (khusus tes).

**Jangan menganggap fitur tersedia hanya karena folder atau diagram arsitektur sudah ada.** Status milestone dinaikkan hanya dengan bukti kode, tes, konfigurasi, dan dokumentasi operasional.

## 6. Visualisasi sistem

Jika ingin memahami sistem secara visual, mulai dari [Visualisasi Video Engines](visualizations/README.md). Urutan yang disarankan:
1. Topologi sistem: gambaran besar komponen dan jalur komunikasi.
2. Arsitektur komponen: tanggung jawab setiap bagian.
3. Pipeline produksi: perjalanan satu deliverable.
4. Workflow DAG: dependensi task.
5. Lifecycle task: status dan pemulihan.
6. Topologi deployment: penempatan layanan dan jalur akses.

## 7. Urutan memahami repositori

1. Baca `README.md` untuk tujuan dan aturan utama proyek.
2. Baca `AGENTS.md` sebelum melakukan perubahan kode.
3. Baca `IMPLEMENTATION_GUIDE.md` untuk urutan implementasi dan definisi selesai.
4. Baca [Komponen repositori](components.md) untuk memahami folder dan batas tanggung jawab.
5. Baca [Alur kerja](workflow.md) untuk mengikuti satu job dari intake sampai publikasi.
6. Baca [Input dan output](inputs-and-outputs.md) untuk mengetahui data yang masuk dan hasil setiap tahap.
7. Baca decision record terkait sebelum mengubah perilaku sistem.

## 8. Siklus pengembangan ketika implementasi dimulai

Alur kerja pengembangan yang diwajibkan:

1. **Reconnaissance:** periksa tree, kode yang sudah ada, manifest, tes, CI, dan keputusan yang relevan.
2. **Rencana:** tentukan domain terdampak, dependensi, urutan perubahan, risiko, dan dampak kompatibilitas.
3. **Kontrak:** telusuri API, skema, task, event, dan artefak sebelum mengubah antarmuka.
4. **Implementasi kecil:** kerjakan satu irisan fungsional yang lengkap; hindari membangun semua UI atau pipeline media sekaligus.
5. **Pengujian:** tambahkan atau perbarui tes unit, kontrak, integrasi, pemulihan, dan end-to-end yang relevan.
6. **Operasionalisasi:** perbarui konfigurasi, contoh, dokumentasi API, dan runbook.
7. **Verifikasi:** jalankan pemeriksaan yang relevan dan laporkan hasil sebenarnya, termasuk yang gagal atau belum dilakukan.

Fitur baru dianggap selesai jika kode, tes otomatis, konfigurasi/dokumentasi operasional, serta perilaku kegagalan dan pemulihannya tersedia. Checklist atau dokumen rancangan saja tidak cukup.

## 9. Hal yang belum boleh diasumsikan

- Tidak ada asumsi semua video berdurasi 120 detik atau selalu 9:16.
- Tidak ada asumsi satu mesin render atau satu jenis akselerator.
- Tidak ada asumsi setiap worker dapat melakukan checkpoint/resume.
- Tidak ada asumsi semua adaptor dapat melaporkan persentase progres.
- Tidak ada asumsi Redis adalah sumber status task.
- Tidak ada asumsi editorial AUTO_ACCEPT berarti publikasi otomatis.
- Tidak ada asumsi task yang selesai diproses otomatis boleh diterbitkan tanpa gerbang approval produksi.

## 10. Bacaan berikutnya

- [Komponen repositori](components.md)
- [Arsitektur](architecture.md)
- [Alur kerja produksi](workflow.md)
- [Input dan output](inputs-and-outputs.md)
- [Visualisasi sistem](visualizations/README.md)
- [Keputusan MVP](decisions/README.md)
- [Panduan implementasi](../IMPLEMENTATION_GUIDE.md)
