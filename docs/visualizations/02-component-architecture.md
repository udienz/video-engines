# Arsitektur Komponen

**Pertanyaan yang dijawab:** apa tanggung jawab setiap bagian dan batas ketergantungannya?

## Diagram

```mermaid
flowchart TB
  OWNER["Pemilik / operator"]
  subgraph APP["Lapisan aplikasi"]
    DASH["apps/dashboard<br/>UI operasi, target M7"]
    API["services/api<br/>HTTP boundary · auth · request"]
  end

  subgraph DOMAIN["Control Plane, modular monolith"]
    ORCH["services/orchestrator<br/>workflow · lifecycle · scheduling"]
    WF["Workflow Engine<br/>authoring · validation · publish · instance"]
    NODE["services/node-manager<br/>inventaris · health · capability"]
  end

  subgraph EXEC["Execution Plane"]
    GATE["services/worker-gateway<br/>claim · heartbeat · progress · result"]
    AGENT["Dispatch Agent<br/>broker consumer per node"]
    AI["workers/ai"]
    MED["workers/media"]
    QUAL["workers/quality"]
    PUBLISH["workers/publishing"]
  end

  subgraph SHARED["Shared packages"]
    CONTRACT["packages/contracts<br/>JSON Schema · Pydantic · message contracts"]
    PERSIST["packages/persistence<br/>SQLAlchemy · Alembic · DB schema"]
    ART["packages/artifact-storage<br/>provider-neutral artifact API · target"]
    COMMON["packages/shared<br/>shared utilities"]
  end

  subgraph INFRA["Infrastructure"]
    PG[("PostgreSQL")]
    REDIS[("Redis / Dramatiq")]
    NAS[("NAS")]
    SSD["Node-local SSD"]
    OBS["Monitoring · backup · networking"]
  end

  OWNER --> DASH --> API
  API --> ORCH
  ORCH --> WF
  ORCH --> NODE
  ORCH --> GATE
  API --> CONTRACT
  ORCH --> CONTRACT
  GATE --> CONTRACT
  ORCH --> PERSIST --> PG
  WF --> PERSIST
  NODE --> PERSIST
  ORCH --> REDIS
  REDIS --> AGENT
  AGENT --> AI
  AGENT --> MED
  AGENT --> QUAL
  AGENT --> PUBLISH
  AI --> GATE
  MED --> GATE
  QUAL --> GATE
  PUBLISH --> GATE
  AI --> ART
  MED --> ART
  QUAL --> ART
  PUBLISH --> ART
  ART --> NAS
  AI --> SSD
  MED --> SSD
  QUAL --> SSD
  PUBLISH --> SSD
  OBS -.-> PG
  OBS -.-> REDIS
  OBS -.-> NAS

  classDef implemented fill:#d9f2df,stroke:#238636,color:#163b22
  classDef partial fill:#dbeafe,stroke:#2563eb,color:#17365d
  classDef planned fill:#fff1cc,stroke:#b78103,color:#5a4100,stroke-dasharray: 5 4
  class WF,CONTRACT,PERSIST,PG,ORCH,REDIS,COMMON implemented
  class API,GATE partial
  class DASH,NODE,AGENT,AI,MED,QUAL,PUBLISH,ART,NAS,SSD,OBS planned
```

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
| Artifact Storage | Identitas, metadata, promosi, adaptor storage | Package dan adaptor runtime di M6 |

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
