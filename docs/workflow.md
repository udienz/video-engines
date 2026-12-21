# Alur Kerja Produksi Video

Dokumen ini menjelaskan alur target Video Engines dari permintaan produksi sampai publikasi. Ini adalah alur arsitektur yang direncanakan, bukan klaim bahwa semua tahap sudah diimplementasikan.

## Ringkasan

```text
Studio request atau paket Git
    |
    v
Validasi request / intake
    |
    v
Job + Workflow Instance
    |
    v
Validasi DAG dan kontrak
    |
    v
Orchestrator memilih task siap
    |
    v
Pemeriksaan worker dan sumber daya
    |
    v
Dispatch Dramatiq -> Redis
    |
    v
Worker claim melalui Worker Gateway
    |
    v
Eksekusi -> validasi output -> simpan artefak ke NAS
    |
    v
Task berikutnya berjalan ketika dependensi terpenuhi
    |
    v
QC -> persetujuan manusia
    |
    v
Publishing adapter/worker
    |
    v
Status dan artefak hasil
```

## Tahap 1: Permintaan dan materi editorial

Permintaan dapat dibuat langsung di Studio untuk Video dengan `owner = studio`, atau diterima sebagai paket melalui intake untuk Video dengan `owner = git`. Jalur Studio tidak membutuhkan checkout Video Editorial. Satu Video hanya berada pada satu katalog pemilik.

Materi permintaan dapat mencakup identitas Video/Family, brief deliverable, naskah, storyboard, aset, bahasa, audiens, durasi, rasio aspek, resolusi, codec, serta tujuan distribusi. Jalur paket Git juga membawa revisi dan, bila digunakan, keputusan handoff editorial.

Satu konsep dapat menghasilkan beberapa deliverable. Karena itu, satu topik bukan otomatis satu job dan tidak selalu menghasilkan satu format video.

## Tahap 2: Validasi permintaan atau intake

Studio memvalidasi request menurut kontrak Studio. Untuk paket `owner = git`, API intake memvalidasi:
1. Keluarga dan versi kontrak.
2. Identitas paket serta revisi yang tidak berubah.
3. Referensi keputusan handoff dan keterikatannya pada revisi paket yang tepat.
4. Field wajib, referensi, dan aset.
5. Identitas serta integritas aset di Artifact Storage.
6. Idempotensi: paket revisi yang sama tidak boleh membuat pekerjaan ganda.

Keputusan editorial seperti AUTO_ACCEPT, HOLD, atau REJECT hanya relevan pada jalur handoff dan tidak melewati validasi intake maupun approval publikasi Video Engines.

Jika lolos, sistem membuat catatan operasional milik Video Engines. Jika gagal, API harus mengembalikan hasil validasi terstruktur; request atau paket tidak boleh diam-diam diterima.

## Tahap 3: Membuat job dan workflow instance

Job adalah catatan pekerjaan produksi. Workflow adalah definisi urutan task yang diperlukan untuk menghasilkan deliverable.

MVP menggunakan workflow berbentuk DAG statis:
- Definisi kanonis disimpan sebagai JSONB di PostgreSQL.
- Proyeksi node dan edge relasional diturunkan dari definisi kanonis.
- Versi yang dipublikasikan bersifat immutable.
- Validasi ketat memeriksa siklus, ID unik, referensi lengkap, edge yang didukung, parameter, serta kontrak input/output.
- Batas awal MVP: 100 node, 500 edge, kedalaman 20.
- Dependensi adalah all-of/AND: seluruh pendahulu yang diwajibkan harus berhasil.
- Workflow instance mengunci versi definisi yang digunakan saat dibuat.

Setelah semua validasi definisi berhasil, versi dipublikasikan dan diaktifkan secara atomik untuk instance baru. Jika validasi gagal, versi aktif sebelumnya tidak berubah. Instance yang sudah berjalan tidak berpindah versi ketika ada publikasi atau rollback.

## Tahap 4: Menentukan task yang siap

Orchestrator mengevaluasi dependensi. Task baru siap jika semua prasyaratnya berhasil dan artefak input yang dibutuhkan sudah tervalidasi serta tersimpan secara tahan lama.

Task yang gagal, HOLD, dibatalkan, atau hanya menghasilkan output parsial tidak memenuhi dependensi.

Task independen dapat berjalan paralel selama memenuhi batas prioritas, kapabilitas, kesehatan worker, konkurensi, dan sumber daya.

## Tahap 5: Memilih worker

Setiap task menyatakan:
- Kapabilitas wajib.
- Preferensi opsional.
- Kebutuhan CPU/memori/perangkat.
- Kebutuhan storage dan ruang scratch.
- Kelas task dan batas waktu.
- Apakah CPU fallback diizinkan.

Node/worker mengiklankan kapabilitas yang telah divalidasi, versi, kesehatan, kesiapan, kapasitas, dan telemetri terbaru.

Orchestrator lebih dahulu menerapkan syarat keras. Worker yang tidak memenuhi kapabilitas wajib tidak boleh dipilih. Di antara kandidat yang memenuhi syarat, sistem dapat mempertimbangkan ruang sumber daya, beban, lokasi/cache data, dan kecocokan perangkat.

Jika tidak ada worker yang layak, task tetap menunggu dengan alasan penjadwalan yang dapat diamati.

## Tahap 6: Dispatch dan claim

Orchestrator mengirim sinyal task melalui Dramatiq dengan Redis sebagai broker.

Pesan antrean bukan sumber status dan bukan izin eksekusi. Worker tetap harus menghubungi Worker Gateway/API untuk claim dan memvalidasi assignment, attempt, generation, serta prasyarat lokal.

Pesan harus kecil dan berversi. Jangan mengirim byte media, secret, status workflow yang mutable, atau path absolut mesin sebagai isi pesan.

## Tahap 7: Eksekusi dan pelaporan

Worker:
1. Mengambil input melalui referensi artefak yang dideklarasikan.
2. Melakukan staging ke workspace lokal.
3. Menjalankan adaptor sesuai kontrak.
4. Mengirim heartbeat secara terpisah dari progres.
5. Melaporkan fase/status; persentase hanya jika sinyalnya dapat dipercaya.
6. Menulis output ke lokasi sementara khusus attempt.
7. Memvalidasi kelengkapan dan integritas output.
8. Mempromosikan hasil tervalidasi ke NAS melalui Artifact Storage Manager.
9. Melaporkan hasil ke Worker Gateway/API.

Hanya artefak yang lengkap, tervalidasi, dan tahan lama yang memenuhi dependensi task berikutnya.

## Tahap 8: Kegagalan dan pemulihan

Sistem dirancang untuk menghadapi pesan duplikat, worker mati, lease kedaluwarsa, storage tidak tersedia, atau hasil terlambat.

- PostgreSQL menyimpan status otoritatif.
- Lease dan generation/fencing mencegah eksekusi lama menimpa hasil baru.
- Retry otomatis hanya untuk kegagalan sementara yang diklasifikasikan aman, dengan batas percobaan.
- Checkpoint/resume hanya digunakan jika adaptor benar-benar mendukung checkpoint yang tahan lama dan tervalidasi.
- Jika tidak, task dimulai kembali dari input yang tersimpan.
- Kegagalan fatal, tidak diketahui/tidak aman, sistemik berulang, atau kehabisan retry masuk ke HOLD.
- HOLD memerlukan tindakan eksplisit pemilik/operator.
- Pembatalan task berjalan bersifat kooperatif. Status CANCEL_REQUESTED tidak boleh dianggap CANCELLED sebelum penghentian terkonfirmasi atau eksekusi lama telah dipagari dengan aman.

Timeout eksekusi dibedakan dari waktu antrean, backoff retry, heartbeat/lease, dan permintaan pembatalan.

## Tahap 9: Quality Control

Setelah task produksi selesai, workflow dapat menjalankan pemeriksaan kualitas sesuai kontrak deliverable.

Hasil QC harus terhubung ke artefak yang diperiksa, versi pemeriksa, aturan yang digunakan, dan temuan. Kegagalan QC dapat menahan alur dan meminta koreksi atau pemeriksaan manusia sesuai kebijakan.

QC otomatis bukan persetujuan publikasi.

## Tahap 10: Persetujuan manusia

Sebelum publikasi, gerbang approval produksi yang dikonfigurasi harus terpenuhi. Keputusan dan identitas artefak yang disetujui perlu dapat diaudit.

Jika paket Git membawa persetujuan editorial untuk handoff, keputusan itu tetap terpisah dari persetujuan produksi untuk publikasi.

## Tahap 11: Publikasi dan hasil akhir

Setelah approval, publishing worker/adaptor meneruskan deliverable ke tujuan yang ditentukan job.

Sistem perlu menyimpan hasil operasi, status, referensi artefak, dan informasi korelasi yang memungkinkan hasil ditelusuri. Kegagalan publikasi tidak boleh mengubah artefak produksi tervalidasi menjadi seolah-olah hilang atau sukses terbit.

## Alur status sederhana

```text
Diterima
  -> Divalidasi
  -> Workflow dibuat
  -> Menunggu dependensi / Siap
  -> Dispatch
  -> Diklaim worker
  -> Berjalan
  -> Berhasil | Gagal | HOLD | Pembatalan diminta
  -> QC
  -> Menunggu approval
  -> Disetujui
  -> Publikasi
  -> Selesai
```

Status aktual dan transisi yang diizinkan harus mengikuti implementasi serta decision records. Diagram ini merupakan gambaran konseptual.

## Yang belum termasuk MVP

- Workflow DAG dinamis.
- Conditional routing, loop, fan-out dinamis, map/reduce, dan sub-workflow.
- Pause/resume task.
- Preemption task berjalan karena prioritas lebih tinggi.
- Administrasi multi-user, RBAC, undangan, delegasi, dan approval hierarchy.
- Pemindahan workflow instance lama ke definisi versi baru.
