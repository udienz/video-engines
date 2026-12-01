# Topologi Tingkat Tinggi Video Engines

**Tujuan:** memberi gambaran satu halaman tentang batas sistem, aliran kendali, eksekusi, dan penyimpanan tanpa masuk ke detail internal setiap layanan.

Diagram ini adalah peta arsitektur target MVP dengan status implementasi per 1 Desember 2026. Komponen yang sudah tersedia dibedakan dari komponen yang masih menjadi target milestone berikutnya.

## Diagram utama

![Topologi tingkat tinggi Video Engines](00-high-level-topology.png)

## Cara membaca

- **Sumber dan pengguna**: Video Editorial tetap menjadi pemilik materi editorial. Video Engines menerima paket deliverable, bukan mengambil alih katalog topik atau naskah.
- **Akses dan identitas**: pengguna masuk melalui HTTPS. authentik menangani identitas OIDC; Cloudflare Access/Tunnel menjadi jalur tambahan untuk akses remote.
- **Control Plane**: mengelola definisi workflow, status pekerjaan, penjadwalan, dan sinyal dispatch. PostgreSQL adalah sumber kebenaran; Redis hanya broker pesan.
- **Execution Plane**: Dispatch Agent menerima sinyal antrean pada setiap node. Worker berkomunikasi dengan sistem melalui Worker Gateway, bukan mengakses PostgreSQL atau Redis secara langsung.
- **Penyimpanan**: SSD lokal dipakai untuk workspace sementara. NAS menjadi tujuan artefak durable; Google Drive adalah salinan backup off-site.

## Status implementasi

| Area | Status per 1 Desember 2026 |
|---|---|
| Fondasi Control Plane, Workflow Engine, Orchestrator, PostgreSQL, Redis dispatch | Selesai sampai M4 |
| Worker Gateway, Dispatch Agent, SDK worker, ingress HTTPS, autentikasi worker | Selesai sampai M5 |
| Dashboard dan intake editorial end-to-end | Target M7 |
| Storage Manager, promosi artefak durable, adaptor media produksi | Target M6 |
| QC, approval, publishing handoff | Target M7 |
| Validasi end-to-end dan rilis MVP | Target M8 |

Warna hijau menunjukkan fondasi/kemampuan yang sudah diimplementasikan. Biru menunjukkan layanan dasar yang tersedia tetapi belum mencakup seluruh fungsi produk. Kuning menunjukkan komponen target yang belum selesai. Garis putus-putus menandai integrasi target atau jalur yang belum menjadi alur produksi lengkap.

**Catatan penting:** M5 menyediakan runtime worker dan jalur dispatch, tetapi belum berarti pipeline video produksi sudah dapat berjalan end-to-end. Storage Manager dan adaptor media masih berada di M6; dashboard, intake editorial, QC, approval, dan publishing handoff berada di M7.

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
