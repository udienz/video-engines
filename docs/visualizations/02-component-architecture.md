# Arsitektur Komponen

**Pertanyaan yang dijawab:** apa tanggung jawab setiap bagian dan batas ketergantungannya?

## Diagram

![Arsitektur komponen Video Engines](02-component-architecture.png)

## Tanggung jawab

| Bagian | Tanggung jawab | Batas penting |
|---|---|---|
| Dashboard | Antarmuka Studio dan operator untuk mengelola Video, job, task, QC, dan approval | Tidak menjadi sumber status operasional; kemampuan tiap area mengikuti dokumentasi modul dan roadmap |
| Studio/API | Katalog Studio, autentikasi, validasi request, dan operasi pemilik | Implementasi per tahap dijelaskan di [Studio](../architecture/studio.md); gunakan roadmap untuk status acceptance |
| Orchestrator | Lifecycle, dependency evaluation, scheduling, retry, recovery | Status terkini mengikuti [Implementation Roadmap](../implementation-roadmap.md) dan [Task Execution](../architecture/task-execution.md) |
| Workflow Engine | Draft, validasi DAG, publish versi immutable, instance | Batas API dan implementasi mengikuti [Workflow Engine](../architecture/workflow-engine.md) |
| Node Manager | Inventaris node, health, capability, telemetry | Status implementasi terkini ada di [Implementation Roadmap](../implementation-roadmap.md) |
| Worker Gateway | Claim, heartbeat, progress, result, cancellation | Status implementasi ada di [Worker Gateway](../architecture/worker-gateway.md) |
| Dispatch Agent | Mengonsumsi pesan dan membangunkan slot worker lokal | Komponen platform per node; lihat [Dispatch Agent](../architecture/dispatch-agent.md) |
| Worker adapters | Menjalankan operasi AI, media, QC, publishing | Kapabilitas aktual ditentukan image, registrasi worker, dan status implementasi; lihat roadmap |
| Contracts | Bentuk data dan versi komunikasi | Versi kontrak mengikuti skema di `packages/contracts/` dan dokumen kontrak terkait |
| Persistence | Skema, constraint, migrasi database | Lihat [Data Model](../architecture/data-model.md) untuk skema yang berlaku |
| Artifact Storage | Identitas, metadata, promosi, adaptor storage | Status provider, kesiapan, dan backup mengikuti [Artifact Storage](../architecture/artifact-storage.md) serta roadmap |

## Prinsip batas

- Arsitektur MVP adalah modular monolith, bukan microservices yang dipisah tanpa kebutuhan.
- Worker adapter adalah proses eksekusi yang dapat diganti. Dispatch Agent merupakan komponen platform per node, bukan worker adapter.
- Worker adapter hanya menggunakan Worker Gateway dan API artefak yang disediakan.
- Redis tidak menyimpan status otoritatif; PostgreSQL yang menyimpan status dan dispatch intent.
- Package bersama tidak boleh menjadi tempat menaruh kode tanpa pemilik domain yang jelas.

## Sumber

- [Komponen repositori](../components.md)
- [Workflow Engine](../architecture/workflow-engine.md)
- [Task Execution](../architecture/task-execution.md)
- [Data Model](../architecture/data-model.md)
- [MVP Dispatch Agent](../decisions/mvp-dispatch-agent.md)
