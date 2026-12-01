# Topologi Sistem

**Pertanyaan yang dijawab:** komponen apa saja yang membentuk Video Engines dan bagaimana komunikasi di antaranya?

## Diagram

![Topologi sistem Video Engines](01-system-topology.png)

## Cara membaca

1. Video Editorial adalah pemilik materi editorial. Video Engines menerima paket deliverable melalui API; katalog topik dan naskah tidak disalin ke engine.
2. Control Plane mengelola permintaan, definisi workflow, status, dan keputusan penjadwalan.
3. PostgreSQL menyimpan status operasional. Redis hanya membawa sinyal dispatch, bukan sumber kebenaran task.
4. Dispatch Agent adalah satu-satunya konsumen Dramatiq pada setiap node. Worker adapter tidak menerima kredensial Redis atau PostgreSQL.
5. Worker adapter melakukan claim dan melaporkan hasil melalui Worker Gateway.
6. Artifact Storage Manager (yang akan berada di package bersama) mengabstraksikan promosi artefak ke NAS. SSD lokal hanya untuk kerja sementara.
7. Workflow Engine, PostgreSQL, Orchestrator (penjadwal, outbox, rekonsiliasi), dan Redis sebagai broker sudah selesai sampai M4. API dan Worker Gateway baru berupa layanan dasar dengan `/healthz` dan `/readyz`. Komponen kuning adalah target yang belum dibangun.

## Status implementasi yang perlu diingat

Fondasi PostgreSQL dan kontrak selesai di M2, Workflow Engine di M3, dan Orchestrator dengan dispatch outbox di M4. Diagram menampilkan seluruh target agar tujuan akhirnya terlihat. Jalur dari Redis ke Dispatch Agent dan worker adalah cakupan M5, jadi hari ini pesan outbox terbit ke Redis tetapi belum ada konsumen sungguhan.

## Sumber

- [Arsitektur](../architecture.md)
- [Komponen repositori](../components.md)
- [MVP Dispatch Agent](../decisions/mvp-dispatch-agent.md)
- [MVP Job Queue](../decisions/mvp-job-queue.md)
- [MVP Storage Model](../decisions/mvp-storage-model.md)
- [Task Execution](../architecture/task-execution.md)
- [Implementation Roadmap](../implementation-roadmap.md)
