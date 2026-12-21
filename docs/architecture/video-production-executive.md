# Ringkasan Eksekutif: Alur Produksi Video

> Dokumen ini adalah pintu masuk untuk memahami cara Video Engines mengubah permintaan video menjadi hasil yang siap didistribusikan. Ini menjelaskan tanggung jawab sistem dan prinsip yang perlu dipertahankan saat menulis kode, bukan janji bahwa setiap kemampuan yang dirancang sudah aktif di produksi.

## Inti sistem

Produksi video adalah workflow yang tercatat dan dapat dipulihkan, bukan satu perintah render. Studio/API menerima permintaan beserta materi editorial, Orchestrator mengatur task sesuai dependensi, worker menjalankan pekerjaan melalui Worker Gateway, dan hasil tervalidasi disimpan sebagai artefak tahan lama. QC melaporkan temuan media; persetujuan produksi merupakan keputusan tersendiri. Sesudah gerbang approval terpenuhi, sistem membuat publication handoff record. **Adapter platform belum tersedia**, sehingga handoff ini belum berarti upload telah dilakukan.

```text
Permintaan dan brief
        ↓
Rencana produksi + kebutuhan aset
        ↓
Asset Engine: cari/buat/pilih aset → validasi → simpan referensi
        ↓
Paket render → worker render → video hasil
        ↓
QC → tinjau / persetujuan produksi
        ↓
Publication handoff record (adapter platform belum tersedia)
```

## Batas kepemilikan

- **Materi editorial** seperti topik, kebijakan merek, taxonomy, riset, naskah, storyboard, dan keputusan handoff menjadi input bagi Video Engines. Jalur Git dan integrasi tertentu dapat memakai repo Video Editorial; Studio juga dapat mengelola Video secara mandiri.
- **Video Engines** memiliki proses operasional: request dan status Studio, workflow, scheduling, worker, Artifact Storage, QC produksi, approval, dan integrasi publikasi.
- Handoff editorial bukan izin publikasi. Video Engines tetap menjalankan validasi dan gerbang produksi.

## Modul dalam satu perjalanan

| Modul | Peran dalam alur | Prinsip untuk kode |
|---|---|---|
| Studio / API | Menerima request pemilik, menampilkan state, mengelola dokumen dan keputusan Studio | API memvalidasi kontrak; pekerjaan media panjang tidak berjalan di handler request |
| Orchestrator | Membuat dan memajukan workflow/task, memilih worker, mengatur retry dan rekonsiliasi | PostgreSQL otoritatif; status berpindah melalui transisi yang sah |
| Asset Engine / Visual Asset Studio | Mengelola kebutuhan dan siklus aset visual yang dipakai oleh scene | Modul native dalam modular monolith; tidak menjadi layanan atau database baru tanpa kebutuhan terukur |
| Asset Factory | Mekanisme untuk menghasilkan atau memproses kandidat aset | Tooling dan kemampuan yang dipakai harus tercatat; aset tidak langsung dianggap layak hanya karena berhasil dibuat |
| Asset Resolver | Menghubungkan kebutuhan visual scene dengan aset yang tersedia atau perlu diproses | Memilih hasil berdasarkan kontrak dan intent; kegagalan memperoleh aset harus terlihat dan dapat dipulihkan |
| Worker Gateway | Batas terautentikasi antara control plane dan execution plane | Claim, heartbeat, hasil dan generation divalidasi; worker tidak menyentuh DB/broker langsung |
| Worker | Menjalankan footage, TTS, render, media, QC atau publishing sesuai task | Kapabilitas dideklarasikan; input/output memakai kontrak dan artifact reference |
| Artifact Storage | Menyimpan byte aset dan hasil produksi, serta menyediakan referensi netral provider | Metadata/referensi di DB, byte di storage; scratch lokal bukan referensi lintas node |
| QC dan Approval | QC dapat memicu repair/quarantine; gate approval meninjau hasil per artefak/destinasi | Normal: semua QC PASS; override owner beralasan merujuk ID QC dan tidak menghapus temuan |
| Publishing handoff | Menulis publication record setelah gate terpenuhi | Handoff yang tercatat bukan bukti upload; adapter platform belum dibangun |

**Status Visual Asset Studio:** desain menetapkan Asset Engine sebagai modul native, Asset Factory sebagai mekanisme pemrosesan, dan Asset Resolver sebagai penghubung kebutuhan video. Implementasi Studio yang terdokumentasi mencakup visual requirements, resolver kompatibilitas, demand aset, gate requirement wajib dan frozen binding dengan hash. Status tiap capability dan pekerjaan Factory/provider tetap perlu dibaca pada [rencana induk Visual Asset Studio](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-PLAN.md) dan [execution map](https://github.com/udienz/claude-project/blob/main/project/video-studio/VISUAL-ASSET-STUDIO-EXECUTION.md). Dokumen ini tidak menyamakan rancangan dengan penerimaan produksi.

## Prinsip yang tidak boleh hilang saat coding

1. **Satu sumber kebenaran per jenis data.** PostgreSQL menyimpan state operasional dan Artifact Storage menyimpan byte. Definisi editorial berada pada katalog pemilik Video: Studio untuk `owner = studio`, atau katalog Git Video Editorial untuk `owner = git`.
2. **Batas kendali dan eksekusi.** Control Plane memutuskan dan mencatat; worker mengerjakan. Semua komunikasi worker lewat Worker Gateway dan kontrak.
3. **Identitas tahan lintas mesin.** Pakai ID/referensi artefak berversi, bukan path host atau asumsi bahwa task kembali ke node asal.
4. **Validasi dengan pemulihan.** Penolakan menyebut sebab dan langkah berikutnya. Default, batas operasional dan validator harus berasal dari kontrak/konfigurasi server yang sama.
5. **Jangan membuang hasil valid.** Retry hanya mengulang tahap yang aman; perubahan input yang relevan menginvalidasi keluaran turunan, bukan artefak tak terkait.
6. **Audit end-to-end.** Catat siapa, apa, kapan, alasan, versi input/kontrak, attempt, artefak, QC dan keputusan.
7. **Publikasi terkendali.** Persetujuan manusia diperlukan kecuali jalur private otomatis yang secara khusus dikonfigurasi. Tidak ada publikasi nyata tanpa otorisasi.
8. **QC dan approval terpisah.** Kegagalan dapat memicu repair/quarantine. Approval normal memerlukan QC PASS; override owner mencatat alasan dan ID hasil QC yang ditinjau.

## Baca selanjutnya

- [Peta arsitektur menyeluruh](video-production-overview.md)
- [Alur dan prinsip per tahap](video-production-stages.md)
- [Alur kerja produksi yang ada](../workflow.md)
- [Batas dan peran komponen](../components.md)
- [Arsitektur Video Engines](../architecture.md)
