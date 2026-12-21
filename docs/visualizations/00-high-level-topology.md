# Topologi Tingkat Tinggi Video Engines

**Tujuan:** memberi gambaran satu halaman tentang batas sistem, aliran kendali, eksekusi, dan penyimpanan tanpa masuk ke detail internal setiap layanan.

Diagram ini adalah peta arsitektur MVP dengan status implementasi terakhir yang tercatat pada 1 Desember 2026. Status milestone lama di bawah dipertahankan sebagai catatan historis; untuk keadaan terkini, lihat [Implementation Roadmap](../implementation-roadmap.md) dan dokumentasi Studio.

## Diagram utama

![Topologi tingkat tinggi Video Engines](00-high-level-topology.png)

## Cara membaca

- **Sumber dan pengguna**: Video dapat dimiliki Studio (`owner = studio`) atau katalog Git Video Editorial (`owner = git`). Jalur Studio mandiri; jalur Git dapat mengirim paket deliverable lewat intake.
- **Akses dan identitas**: pengguna masuk melalui HTTPS. authentik menangani identitas OIDC; Cloudflare Access/Tunnel menjadi jalur tambahan untuk akses remote.
- **Control Plane**: mengelola definisi workflow, status pekerjaan, penjadwalan, dan sinyal dispatch. PostgreSQL adalah sumber kebenaran; Redis hanya broker pesan.
- **Execution Plane**: Dispatch Agent menerima sinyal antrean pada setiap node. Worker berkomunikasi dengan sistem melalui Worker Gateway, bukan mengakses PostgreSQL atau Redis secara langsung.
- **Penyimpanan**: SSD lokal dipakai untuk workspace sementara. NAS menjadi tujuan artefak durable; Google Drive adalah salinan backup off-site.

## Status implementasi

| Area | Sumber status saat ini |
|---|---|
| Control Plane, Workflow Engine, Orchestrator, dan dispatch | [Implementation Roadmap](../implementation-roadmap.md) dan dokumen arsitektur terkait |
| Worker Gateway, Dispatch Agent, dan SDK worker | [Implementation Roadmap](../implementation-roadmap.md) dan dokumentasi komponen terkait |
| Dashboard, QC, approval, dan publishing handoff | [Implementation Roadmap](../implementation-roadmap.md) dan [publishing adapters](../architecture/publishing-adapters.md) |
| Artifact Storage, provider, dan backup | [Implementation Roadmap](../implementation-roadmap.md) dan dokumentasi storage terkait |
| Validasi end-to-end dan rilis MVP | [Implementation Roadmap](../implementation-roadmap.md) dan bukti acceptance terkait |

Warna dan garis pada diagram berasal dari snapshot desain awal, bukan indikator status terkini. Gunakan dokumentasi modul dan Implementation Roadmap untuk membedakan implementasi, validasi pengembangan, dan penerimaan host/produksi.

**Catatan status:** diagram dan tabel ini berasal dari tahap awal pengembangan dan tidak menggambarkan kemampuan terkini. Gunakan dokumentasi per modul dan [Implementation Roadmap](../implementation-roadmap.md) untuk status implementasi. Diagram tetap berguna untuk melihat relasi logis; jangan memakai warna/status lama sebagai status produk saat ini.

## Lihat lebih detail

- [Topologi sistem](01-system-topology.md): komunikasi antar komponen secara lebih rinci.
- [Arsitektur komponen](02-component-architecture.md): tanggung jawab layanan, worker, dan package.
- [Pipeline produksi](03-production-pipeline.md): tahapan deliverable sampai publikasi.
- [Topologi deployment](06-deployment-topology.md): penempatan runtime dan jalur jaringan.

## Sumber

- [Implementation Roadmap](../implementation-roadmap.md)
- [Arsitektur](../architecture.md)
- [Worker Gateway](../architecture/worker-gateway.md)
- [Dispatch Agent](../architecture/dispatch-agent.md)
- [MVP Worker Transport, Dispatch Queues, and Worker Credentials](../decisions/mvp-worker-transport-and-credentials.md)
- [MVP Storage Model](../decisions/mvp-storage-model.md)
