# Visualisasi Video Engines

Kumpulan diagram untuk memahami arsitektur, komponen, alur produksi, workflow, lifecycle task, dan penempatan runtime Video Engines.

## Cara membaca

Diagram menggunakan Mermaid agar sumbernya dapat ditinjau melalui Git dan dirender langsung oleh GitHub. Diagram menjelaskan hubungan logis; diagram deployment menjelaskan penempatan dan jalur jaringan. Keduanya tidak boleh dianggap sebagai bukti bahwa seluruh komponen sudah berjalan.

## Status implementasi

Status di bawah mengikuti [Implementation Roadmap](../implementation-roadmap.md) dan dokumentasi teknis pada branch `main` yang menjadi dasar visualisasi ini.

| Area | Status saat visualisasi dibuat | Keterangan |
|---|---|---|
| Fondasi proyek, layanan dasar, Compose dev, CI | Selesai (M1) | Layanan dasar dapat dijalankan; bukan berarti seluruh logika domain selesai |
| Database dan kontrak durable | Selesai (M2) | Migrasi awal dan kontrak versi 1 tersedia |
| Workflow definition dan instance engine | Selesai (M3) | Berjalan sebagai lapisan layanan Python; belum memiliki endpoint HTTP |
| Orchestrator, dispatch, recovery | Berikutnya (M4) | Penjadwalan dan eksekusi task belum boleh diasumsikan tersedia |
| Worker Gateway dan runtime worker | Belum dimulai (M5) | Termasuk dispatch agent per node dan worker adapter |
| Artifact Storage Manager dan adaptor media | Belum dimulai (M6) | NAS/SSD/backup merupakan keputusan arsitektur, bukan bukti adaptor runtime |
| Dashboard, QC, approval, publishing | Belum dimulai (M7) | Komponen target |
| Validasi end-to-end dan rilis MVP | Belum dimulai (M8) | Pipeline produksi menyeluruh belum tersedia |

**Legenda status visual:**
- Hijau: kemampuan atau fondasi komponen telah diimplementasikan pada milestone yang tercatat selesai.
- Biru: kerangka layanan/infrastruktur sudah ada, tetapi logika domain atau integrasi targetnya belum lengkap.
- Kuning: rancangan atau komponen target yang belum selesai diimplementasikan.
- Garis putus-putus: integrasi atau jalur yang masih direncanakan.
- Abu-abu: sistem eksternal atau infrastruktur pendukung.

Status milestone bukan status setiap fungsi. Periksa roadmap dan dokumen sumber sebelum menyimpulkan suatu kemampuan sudah tersedia.

## Daftar diagram

1. [Topologi sistem](01-system-topology.md) — siapa berkomunikasi dengan siapa.
2. [Arsitektur komponen](02-component-architecture.md) — tanggung jawab tiap service, worker, dan package.
3. [Pipeline produksi](03-production-pipeline.md) — perjalanan deliverable dari editorial sampai publikasi.
4. [Workflow DAG](04-workflow-dag.md) — dependensi task dan eksekusi paralel.
5. [Lifecycle task](05-task-lifecycle.md) — status, retry, HOLD, cancellation, lease, dan fencing.
6. [Topologi deployment](06-deployment-topology.md) — jalur akses, container, node, dan storage.

## Sumber kebenaran

Diagram merupakan ringkasan visual, bukan spesifikasi normatif. Jika ada perbedaan, ikuti:
1. Decision records yang berstatus diterima.
2. `IMPLEMENTATION_GUIDE.md`.
3. Dokumentasi arsitektur dan implementasi yang merujuk kode aktual.
4. Diagram ini.

## Pemeliharaan

- Perbarui diagram dalam commit yang sama dengan perubahan arsitektur terkait.
- Jangan mengubah status menjadi selesai hanya karena diagram atau folder tersedia.
- Cantumkan dokumen/decision record sumber pada setiap diagram.
- Gunakan nama komponen dan batas komunikasi yang sama dengan repository.
- Hindari menambahkan detail implementasi yang belum diputuskan.
