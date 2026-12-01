# Topologi Deployment

**Pertanyaan yang dijawab:** di mana layanan dijalankan, bagaimana pengguna masuk, dan bagaimana worker mengakses data?

> Ini topologi deployment target MVP berdasarkan decision records. Compose dev hari ini menjalankan PostgreSQL, Redis, API, Worker Gateway, dan Orchestrator. Caddy, Cloudflare, dashboard, Dispatch Agent, worker, dan storage NAS belum ada.

## Diagram

```mermaid
flowchart TB
  subgraph CLIENTS["Perangkat pengguna"]
    LAN["Browser di LAN tepercaya"]
    REMOTE["Browser remote"]
  end

  subgraph EDGE["Jalur akses"]
    CADDY["Caddy di host<br/>HTTPS · internal CA"]
    CF["Cloudflare Access"]
    TUNNEL["Cloudflare Tunnel"]
  end

  subgraph HOST["Host Control Plane · Docker Compose"]
    API["API"]
    GATE["Worker Gateway"]
    DASH["Dashboard · target M7"]
    ORCH["Orchestrator"]
    PG[("PostgreSQL")]
    REDIS[("Redis")]
    OUTBOX["Outbox relay"]
  end

  subgraph NODE["Setiap execution node"]
    AGENT["Dispatch Agent container<br/>konsumen Dramatiq"]
    WORKERS["Worker adapter containers<br/>AI · Media · QC · Publishing"]
    SSD["SSD lokal<br/>workspace / cache / scratch"]
  end

  subgraph STORAGE["Storage dan backup"]
    NAS[("NAS<br/>artefak tahan lama")]
    GDRIVE[("Google Drive<br/>backup off-site")]
  end

  subgraph IDENTITY["Identity"]
    AUTH["authentik OIDC<br/>udienz/auth"]
  end

  LAN -->|"HTTPS langsung"| CADDY
  REMOTE --> CF --> TUNNEL --> CADDY
  CADDY --> API
  CADDY --> GATE
  CADDY -. "saat dashboard tersedia" .-> DASH
  API <--> AUTH
  CF <--> AUTH
  API --> ORCH
  ORCH <--> PG
  ORCH --> OUTBOX --> REDIS
  REDIS --> AGENT
  AGENT --> WORKERS
  WORKERS <-->|"claim / hasil"| GATE
  WORKERS <--> SSD
  WORKERS -->|"artifact promotion"| NAS
  NAS -. "backup terjadwal" .-> GDRIVE

  classDef done fill:#d9f2df,stroke:#238636,color:#163b22
  classDef partial fill:#dbeafe,stroke:#2563eb,color:#17365d
  classDef planned fill:#fff1cc,stroke:#b78103,color:#5a4100,stroke-dasharray: 5 4
  classDef external fill:#e8edf3,stroke:#64748b,color:#263445
  class ORCH,PG,REDIS,OUTBOX done
  class API,GATE partial
  class CADDY,DASH,AGENT,WORKERS,SSD,NAS planned
  class LAN,REMOTE,CF,TUNNEL,GDRIVE,AUTH external
```

## Jalur akses

- **LAN:** browser menuju Caddy secara langsung melalui HTTPS. Caddy menggunakan internal CA; perangkat perlu mempercayai root CA satu kali. Akses LAN tetap memerlukan login aplikasi melalui authentik.
- **Remote:** browser melewati Cloudflare Access, kemudian Cloudflare Tunnel menuju Caddy yang sama. Origin tidak dibuka melalui port WAN publik. Aplikasi tetap melakukan autentikasi sendiri.
- **Worker node:** Dispatch Agent adalah satu-satunya konsumen Dramatiq/Redis pada node. Worker adapter mengakses Worker Gateway dan tidak menerima kredensial Redis/PostgreSQL.

## Lapisan penyimpanan

- NAS menyimpan artefak produksi yang durable.
- SSD lokal menyimpan workspace, cache, staging, dan scratch sementara.
- Google Drive menjadi backup/arsip off-site; bukan filesystem render aktif.
- PostgreSQL menyimpan metadata, identitas, checksum, status, dan referensi artefak, bukan byte media.

## Sumber

- [Lingkungan Developer](../development.md)
- [MVP Identity and Access Model](../decisions/mvp-identity-access-model.md)
- [MVP LAN Ingress](../decisions/mvp-lan-ingress.md)
- [MVP Dispatch Agent](../decisions/mvp-dispatch-agent.md)
- [MVP Worker Runtime](../decisions/mvp-worker-runtime.md)
- [MVP Storage Model](../decisions/mvp-storage-model.md)
