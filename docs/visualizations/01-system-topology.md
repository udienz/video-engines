# Topologi Sistem

**Pertanyaan yang dijawab:** komponen apa saja yang membentuk Video Engines dan bagaimana komunikasi di antaranya?

## Diagram

```mermaid
flowchart LR
  subgraph EXT["Sistem eksternal"]
    EDIT["Video Editorial<br/>Deliverable Package"]
    AUTH["authentik OIDC<br/>udienz/auth"]
    CF["Cloudflare Access<br/>jalur remote"]
    DRIVE["Google Drive<br/>backup off-site"]
  end

  subgraph CP["Control Plane"]
    DASH["Dashboard<br/><i>target M7</i>"]
    CADDY["Caddy HTTPS ingress"]
    API["API"]
    ORCH["Orchestrator"]
    WF["Workflow Engine<br/>definisi & instance"]
    NODE["Node Manager<br/><i>target M4–M5</i>"]
    PG[("PostgreSQL<br/>sumber kebenaran")]
    OUTBOX["Dispatch outbox<br/>relay"]
    REDIS[("Redis<br/>broker Dramatiq")]
  end

  subgraph EP["Execution Plane"]
    AGENT["Dispatch Agent<br/>satu per node"]
    GATE["Worker Gateway"]
    subgraph ADAPTERS["Worker adapters"]
      AI["AI workers"]
      MEDIA["Media workers<br/>Remotion / FFmpeg / TTS"]
      QC["Quality workers"]
      PUB["Publishing workers"]
    end
  end

  subgraph STORAGE["Penyimpanan"]
    NAS[("NAS<br/>artefak durable")]
    SSD["SSD lokal<br/>workspace / cache / scratch"]
  end

  EDIT -. "paket + keputusan handoff" .-> API
  AUTH -. "OIDC login" .-> API
  CF -. "gerbang remote" .-> CADDY
  CADDY --> API
  CADDY -. "dashboard saat M7" .-> DASH
  API --> ORCH
  ORCH --> WF
  ORCH <--> PG
  WF <--> PG
  ORCH --> OUTBOX
  OUTBOX --> REDIS
  REDIS --> AGENT
  AGENT -->|"wake-up lokal"| ADAPTERS
  ADAPTERS <-->|"claim / heartbeat / hasil"| GATE
  GATE <--> API
  NODE <--> PG
  ADAPTERS <--> SSD
  ADAPTERS -->|"promosi artefak tervalidasi"| NAS
  NAS -. "backup terjadwal" .-> DRIVE

  classDef done fill:#d9f2df,stroke:#238636,color:#163b22
  classDef partial fill:#dbeafe,stroke:#2563eb,color:#17365d
  classDef planned fill:#fff1cc,stroke:#b78103,color:#5a4100,stroke-dasharray: 5 4
  classDef external fill:#e8edf3,stroke:#64748b,color:#263445
  class WF,PG done
  class API,ORCH,REDIS partial
  class DASH,NODE,AGENT,GATE,AI,MEDIA,QC,PUB,NAS,SSD,CADDY,OUTBOX planned
  class EDIT,AUTH,CF,DRIVE external
```

## Cara membaca

1. Video Editorial adalah pemilik materi editorial. Video Engines menerima paket deliverable melalui API; katalog topik dan naskah tidak disalin ke engine.
2. Control Plane mengelola permintaan, definisi workflow, status, dan keputusan penjadwalan.
3. PostgreSQL menyimpan status operasional. Redis hanya membawa sinyal dispatch, bukan sumber kebenaran task.
4. Dispatch Agent adalah satu-satunya konsumen Dramatiq pada setiap node. Worker adapter tidak menerima kredensial Redis atau PostgreSQL.
5. Worker adapter melakukan claim dan melaporkan hasil melalui Worker Gateway.
6. Artifact Storage Manager (yang akan berada di package bersama) mengabstraksikan promosi artefak ke NAS. SSD lokal hanya untuk kerja sementara.
7. Workflow Engine, PostgreSQL, dan kontrak adalah bagian yang sudah tercatat selesai pada milestone sebelumnya. API, Orchestrator, dan Redis sudah memiliki fondasi/layanan dasar, tetapi alur dispatch dan runtime belum lengkap. Komponen kuning merupakan target arsitektur yang belum selesai.

## Status implementasi yang perlu diingat

Workflow Engine dan fondasi PostgreSQL/kontrak sudah tercatat selesai pada M2–M3. Diagram menampilkan keseluruhan target agar pembaca memahami tujuan akhirnya, tetapi jalur eksekusi dari outbox sampai worker masih merupakan cakupan milestone berikutnya.

## Sumber

- [Arsitektur](../architecture.md)
- [Komponen repositori](../components.md)
- [MVP Dispatch Agent](../decisions/mvp-dispatch-agent.md)
- [MVP Job Queue](../decisions/mvp-job-queue.md)
- [MVP Storage Model](../decisions/mvp-storage-model.md)
- [Implementation Roadmap](../implementation-roadmap.md)
