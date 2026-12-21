# Topologi Sistem

**Pertanyaan yang dijawab:** komponen apa saja yang membentuk Video Engines dan bagaimana komunikasi di antaranya?

## Diagram

![Topologi sistem Video Engines](01-system-topology.png)

## Cara membaca

1. Studio menyimpan materi untuk Video dengan `owner = studio`. Video dengan `owner = git` memakai katalog Git Video Editorial dan dapat mengirim paket deliverable melalui intake API.
2. Control Plane mengelola permintaan, definisi workflow, status, dan keputusan penjadwalan.
3. PostgreSQL menyimpan status operasional. Redis hanya membawa sinyal dispatch, bukan sumber kebenaran task.
4. Dispatch Agent adalah satu-satunya konsumen Dramatiq pada setiap node. Worker adapter tidak menerima kredensial Redis atau PostgreSQL.
5. Worker adapter melakukan claim dan melaporkan hasil melalui Worker Gateway.
6. Artifact Storage Manager mengabstraksikan promosi artefak ke storage tahan lama; detail provider dan statusnya mengikuti dokumentasi Artifact Storage.
7. Komponen pada diagram menunjukkan batas tanggung jawab, bukan status selesai/belum selesai. Lihat [Implementation Roadmap](../implementation-roadmap.md) untuk snapshot implementasi yang ditinjau terakhir.

## Status implementasi

Diagram ini menggambarkan relasi komponen secara konseptual, bukan daftar status terkini. Untuk status implementasi per modul, lihat [Implementation Roadmap](../implementation-roadmap.md) dan dokumen arsitektur terkait; jangan menafsirkan pewarnaan diagram sebagai status produk saat ini.

## Sumber

- [Arsitektur](../architecture.md)
- [Komponen repositori](../components.md)
- [MVP Dispatch Agent](../decisions/mvp-dispatch-agent.md)
- [MVP Job Queue](../decisions/mvp-job-queue.md)
- [MVP Storage Model](../decisions/mvp-storage-model.md)
- [Task Execution](../architecture/task-execution.md)
- [Implementation Roadmap](../implementation-roadmap.md)
