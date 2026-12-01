# Arsitektur Komponen

**Pertanyaan yang dijawab:** apa tanggung jawab setiap bagian dan batas ketergantungannya?

## Diagram

![Arsitektur komponen Video Engines](02-component-architecture.png)

## Tanggung jawab

| Bagian | Tanggung jawab | Batas penting |
|---|---|---|
| Dashboard | Antarmuka operator untuk melihat job, task, QC, approval | Tidak menjadi sumber status operasional |
| API | Autentikasi, validasi request, endpoint aplikasi | Layanan dasar ada; endpoint pemilik belum (issue #62, bersama login) |
| Orchestrator | Lifecycle, dependency evaluation, scheduling, retry, recovery | Selesai di M4: state machine, penjadwal, outbox, rekonsiliasi, notifikasi HOLD |
| Workflow Engine | Draft, validasi DAG, publish versi immutable, instance | Service layer Python; belum ada endpoint HTTP |
| Node Manager | Inventaris node, health, capability, telemetry | Target komponen M5; tabel `node` sudah ada |
| Worker Gateway | Claim, heartbeat, progress, result, cancellation | Layanan dasar ada; claim, heartbeat, dan hasil datang di M5 |
| Dispatch Agent | Mengonsumsi pesan dan membangunkan slot worker lokal | Komponen platform per node; direncanakan di M5 |
| Worker adapters | Menjalankan operasi AI, media, QC, publishing | Belum boleh diasumsikan executable |
| Contracts | Bentuk data dan versi komunikasi | Kontrak versi 1 sudah tersedia |
| Persistence | Skema, constraint, migrasi database | Migrasi awal tersedia |
| Artifact Storage | Identitas, metadata, promosi, adaptor storage | Adaptor filesystem dan promosi tersedia (M6); NAS dan backup belum |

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
