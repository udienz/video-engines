# Input dan Output

Dokumen ini memetakan data yang masuk dan keluar pada setiap batas sistem. Bentuk JSON final, endpoint, dan nama field harus ditetapkan melalui kontrak berversi di `packages/contracts/`; contoh di sini bersifat konseptual, bukan skema API yang sudah diimplementasikan.

## 1. Gambaran input dan output utama

| Tahap | Input utama | Proses | Output |
|---|---|---|---|
| Editorial handoff | Paket deliverable berversi dan keputusan handoff | Validasi kontrak, revisi, referensi, aset | Hasil intake dan identitas job |
| Workflow | Definisi DAG dan parameter job | Validasi graph/kontrak, publish/activate | Workflow instance yang terpaku pada versi |
| Scheduling | Task siap, kebutuhan kapabilitas, status worker | Pemeriksaan syarat keras dan pemeringkatan | Penempatan worker atau alasan menunggu |
| Dispatch | Task ID dan versi kontrak | Pengiriman sinyal melalui Dramatiq/Redis | Pesan dispatch |
| Worker execution | Assignment tervalidasi dan referensi input | Staging, eksekusi adaptor, heartbeat/progress | Hasil attempt dan output sementara |
| Artifact promotion | Output sementara dan metadata integritas | Validasi, checksum, promosi ke NAS | Artifact ID dan metadata tervalidasi |
| QC | Artifact ID, aturan dan versi pemeriksa | Pemeriksaan kualitas | Laporan QC dan status |
| Approval | Laporan QC dan artefak final | Keputusan pemilik/manusia | Catatan persetujuan atau penolakan |
| Publishing | Deliverable yang disetujui dan tujuan distribusi | Eksekusi adaptor publikasi | Status publikasi dan referensi hasil |

## 2. Input editorial

Unit handoff yang diharapkan adalah Deliverable Package berversi. Topik atau ide saja belum cukup untuk menjadi job produksi.

Paket dapat memuat atau merujuk pada:

- `package_id` dan `package_revision`.
- Versi kontrak paket.
- Identitas konsep/episode.
- Brief deliverable.
- Bahasa dan audiens.
- Durasi, rasio aspek, resolusi, frame rate, dan codec yang diminta.
- Tujuan distribusi.
- Naskah, storyboard, atau referensi editorial.
- Daftar aset beserta artifact ID/referensi immutable.
- Keputusan handoff, versi kebijakan, dan bukti keterikatan keputusan pada revisi yang tepat.

Video Engines harus memvalidasi paket secara mandiri. Jangan mengeksekusi skrip atau perintah yang tertanam di dalam konten paket.

### Input Studio

Untuk Video dengan `owner = studio`, masukannya bukan paket dari luar. Pemilik (atau jadwal) membuat permintaan: jenis masukan (brief atau naskah mentah), preset, profil editorial opsional, bahasa, mode (otomatis, dibantu, manual), gaya visual, skill produksi, durasi, dan arahan editorial. Studio menulis naskah dan scene lewat runner, menyusun paket, lalu paket itu masuk intake yang sama dengan paket editorial. Lihat [Studio user guide](studio-user-guide.md) dan [Studio](architecture/studio.md).

## 3. Input workflow dan task

Workflow membawa definisi DAG dan versi skema. Task membawa kebutuhan eksekusi yang spesifik.

Secara konseptual, task memerlukan:
- Identitas task dan workflow instance.
- Versi definisi workflow yang dipatok.
- Jenis operasi/task class.
- Versi kontrak.
- Parameter eksekusi.
- Referensi input artifact dan kontraknya.
- Kontrak output yang diharapkan.
- Kapabilitas wajib dan preferensi opsional.
- Kebutuhan CPU, memori, perangkat, storage, dan scratch jika relevan.
- Kebijakan timeout dan retry sesuai kelas task.
- Aturan CPU fallback jika diizinkan.

Jangan memasukkan path absolut mesin sebagai identitas input/output lintas-node.

## 4. Input dari node dan worker

Node Manager/Worker Gateway menyediakan informasi operasional seperti:
- Identitas node dan worker.
- Kapabilitas yang sudah divalidasi.
- Versi runtime/adaptor yang relevan.
- Health/readiness.
- Kapasitas dan slot konkurensi.
- Telemetri CPU, memori efektif container, perangkat/akselerator jika dapat diukur, dan kesegaran data.
- Heartbeat, lease, attempt, dan generation.

Telemetri yang hilang atau kedaluwarsa tidak boleh dianggap sebagai kapasitas kosong untuk task yang memerlukan data tersebut.

## 5. Output worker

Worker melaporkan:
- Identitas task, attempt, dan generation.
- Status/fase eksekusi.
- Heartbeat dan progres (terpisah).
- Klasifikasi kegagalan dan reason code bila gagal.
- Informasi penggunaan CPU atau akselerator aktual jika relevan.
- Referensi output sementara.
- Hasil validasi, checksum, dan metadata artefak setelah promosi.
- Waktu eksekusi dan hasil penghentian bila dibatalkan/timeout.

Worker tidak boleh mengirim klaim sukses hanya karena proses anak berakhir dengan exit code sukses. Output harus diperiksa, dipromosikan, dan terdaftar sebagai artefak durable terlebih dahulu.

## 6. Artifact dan penyimpanan

Tiga lapisan penyimpanan memiliki tujuan berbeda:

| Lokasi | Tujuan | Bukan untuk |
|---|---|---|
| NAS | Artefak produksi tahan lama dan checkpoint pemulihan | Satu-satunya salinan backup |
| SSD lokal node | Workspace, cache, scratch, staging sementara | Sumber kebenaran artefak lintas-node |
| Google Drive | Backup/arsip off-site | Filesystem render aktif |

PostgreSQL menyimpan metadata operasional, identitas artefak, referensi, status validasi, dan checksum; bukan byte media.

Contoh metadata artefak secara konseptual:
- Artifact ID yang netral terhadap provider.
- Object key.
- Jenis media dan format.
- Ukuran dan checksum.
- Status validasi.
- Relasi dengan job/task/attempt.
- Versi kontrak atau metadata yang diperlukan.

## 7. Output akhir deliverable

Selain file video, sistem harus menghasilkan catatan yang dapat diaudit:
- Artifact ID untuk file final.
- Metadata teknis file.
- Status QC dan referensi laporan.
- Identitas/versi keputusan approval.
- Tujuan distribusi.
- Status operasi publikasi dan ID eksternal jika disediakan adaptor.
- Waktu dan korelasi operasi.

Jika publikasi gagal, artefak final yang telah tervalidasi tetap harus dapat ditemukan dan diproses ulang sesuai kebijakan.

## 8. Contoh ilustratif

Misalnya pemilik meminta satu video edukasi berdurasi tertentu dalam format vertikal.

**Input konseptual:**
- Paket editorial dengan ID dan revisi tetap.
- Brief deliverable dan parameter video.
- Referensi naskah, storyboard, audio, dan aset.
- Keputusan handoff yang valid.
- Tujuan distribusi.

**Proses:**
1. API memvalidasi paket dan aset.
2. Orchestrator membuat job serta workflow instance.
3. Task yang dependensinya terpenuhi dijadwalkan.
4. Worker yang memenuhi kapabilitas mengerjakan task.
5. Hasil tervalidasi disimpan ke NAS.
6. Task QC memeriksa hasil.
7. Pemilik memberikan approval produksi.
8. Publishing worker menjalankan adaptor tujuan.

**Output konseptual:**
- File video final dengan Artifact ID.
- Metadata teknis dan checksum.
- Laporan QC.
- Catatan approval.
- Status dan referensi publikasi.

Contoh ini menjelaskan hubungan data, bukan menjanjikan bahwa pipeline tersebut sudah tersedia saat ini.

## 9. Aturan penting tentang data

- Gunakan kontrak berversi dan validasi input di setiap batas kepercayaan.
- Paket editorial, URL, metadata, dan keluaran AI harus diperlakukan sebagai input yang tidak tepercaya.
- Jangan menyimpan secret di Git, queue payload, atau log.
- Jangan mengirim byte media melalui pesan antrean.
- Jangan menggunakan path lokal sebagai identitas artefak lintas-node.
- Tolak hasil dari generation lama.
- Jangan menganggap output parsial, gagal, atau dibatalkan sebagai input dependency yang sukses.
- Jangan mengarang persentase progres, status publikasi, atau validasi yang belum benar-benar terjadi.
