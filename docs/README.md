# Dokumentasi Video Engines

Dokumentasi untuk memahami, mengembangkan, dan mengoperasikan platform Video Engines.

## Memakai Video Engines

[Panduan pengguna](panduan/README.md): membuat video pertama, menerbitkan, dan mengatasi masalah, tanpa istilah teknis.

## Memahami sistemnya

1. [Ringkasan Eksekutif Produksi Video](architecture/video-production-executive.md): tujuan sistem, alur tingkat tinggi, modul utama dan prinsip implementasi.
2. [Peta Arsitektur Produksi Video](architecture/video-production-overview.md): relasi modul end-to-end, termasuk Asset Engine.
3. [Alur Produksi per Tahap](architecture/video-production-stages.md): tanggung jawab, input/output dan prinsip kode di setiap tahap.
4. [PDF panduan produksi](architecture/video-production-guide-id.pdf).
5. [Getting Started](getting-started.md): pengenalan untuk pembaca baru dan status implementasi.
6. [Komponen repositori](components.md): fungsi folder, layanan, worker, dan package.
7. [Alur kerja produksi](workflow.md): tahapan dari editorial intake sampai publikasi.
8. [Input dan output](inputs-and-outputs.md): data yang masuk, hasil proses, dan batas kontrak.
9. [Arsitektur](architecture.md): Control Plane, Execution Plane, antrean, database, storage, dan keamanan.
10. [Visualisasi sistem](visualizations/README.md): peta topology, komponen, pipeline, DAG, lifecycle, dan deployment.

## Mengembangkan dan melacak pekerjaan

- [Studio user guide](studio-user-guide.md): using the dashboard, from creating a Video to the publishing decision.
- [How to send a Video from an outside agent](../examples/editorial-submission/README.md): the steps an AI agent on another machine follows to write a Video and send it through the API, with a prompt to give it.
- [Pasang satu perintah](panduan/pasang.md): install, update, back up and move on one computer with `./install.sh`, runner included.
- [Production Installation Guide](../INSTALL.md): from a fresh Linux host to the production stack and the MVP acceptance checklist.
- [Lingkungan Developer](development.md): menjalankan layanan, tes, dan Compose di komputer sendiri.
- [Implementation Roadmap](implementation-roadmap.md): status tiap milestone beserta buktinya.
- [Studio calendar and roadmap implementation plan](superpowers/plans/2026-12-21-studio-calendar-and-roadmap.md): sequential I03/I04 acceptance and approved follow-on work.
- [GitHub milestones](https://github.com/udienz/video-engines/milestones) dan [issues](https://github.com/udienz/video-engines/issues): roadmap dan daftar tugas yang sedang berjalan.

## Referensi arsitektur yang lebih rinci

- [Memasang di Windows, Mac, dan ARM](install-windows-mac.md): langkah persiapan, belum diuji di komputer sungguhan.
- [Panduan untuk agen AI](agents/README.md): memasang, memeriksa, dan memperbaiki instalasi.
- [Arsitektur](architecture/): desain sistem dan batas domain.
  - [Prinsip arsitektur](architecture/principles.md)
  - [Akuisisi aset visual (F01–F02)](architecture/visual-acquire.md)
  - [Scientific visual library](architecture/science-library.md)
- [Keputusan](decisions/): keputusan MVP, proposal, dan keputusan yang digantikan.
  - [Sculta authoring and rollout](decisions/sculta.md)
  - [Humanoid Low Poly v1 characters](../assets/humanoid/README.md)
  - [Studio any-idea W9 survey and proposal](decisions/2026-12-15-studio-any-idea-w9-survey.md)
  - [One-tap Telegram decisions](decisions/apo-02-telegram-control.md)
- [Alur kerja](workflows/): alur operasional.
- [Runbook](runbooks/): prosedur deployment, pemeliharaan, insiden, backup, dan restore.
- [Pengujian](testing/README.md): peta skenario gangguan dan tes yang membuktikannya.

## Arsip

Dokumen usang dipindahkan ke [archive/](archive/). Isinya bukan panduan saat ini dan tidak boleh dipakai agen AI untuk pekerjaan baru.

## Aturan membaca

Dokumentasi pengantar menjelaskan sistem secara konseptual. Untuk keputusan teknis yang mengikat, baca decision record terkait dan `IMPLEMENTATION_GUIDE.md`. Jangan menganggap desain atau TODO sebagai fitur yang sudah diimplementasikan.
