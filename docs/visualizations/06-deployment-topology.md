# Topologi Deployment

**Pertanyaan yang dijawab:** di mana layanan dijalankan, bagaimana pengguna masuk, dan bagaimana worker mengakses data?

> Ini topologi deployment target MVP berdasarkan decision records. Compose dev hari ini menjalankan PostgreSQL, Redis, API, Worker Gateway, dan Orchestrator. Caddy, Cloudflare, dashboard, Dispatch Agent, worker, dan storage NAS belum ada.

## Diagram

![Topologi deployment Video Engines](06-deployment-topology.png)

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
