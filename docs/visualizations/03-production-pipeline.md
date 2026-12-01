# Pipeline Produksi

**Pertanyaan yang dijawab:** bagaimana satu deliverable bergerak dari materi editorial menjadi hasil produksi yang siap dipublikasikan?

> Diagram ini adalah alur target end-to-end. Per 1 Desember 2026, workflow engine dan orchestrator (penjadwalan, dispatch ke outbox, rekonsiliasi) sudah ada dan diuji dengan worker tiruan. Intake editorial otomatis, worker sungguhan, storage adapter, QC, approval UI, dan publishing belum tersedia, jadi belum ada pipeline yang menjalankan task media.

## Diagram

![Pipeline produksi Video Engines](03-production-pipeline.png)

## Gerbang yang tidak boleh dilewati

1. **Editorial handoff bukan publikasi.** AUTO_ACCEPT hanya menyatakan paket editorial boleh diserahkan untuk intake.
2. **Intake tetap memvalidasi.** Paket, revisi, keputusan, referensi aset, dan idempotensi harus diperiksa.
3. **Workflow instance mengunci versi.** Perubahan workflow berikutnya tidak mengubah instance yang sudah dibuat.
4. **Task harus eligible.** Worker dipilih dari capability dan kondisi runtime, bukan dari asumsi satu worker untuk satu jenis task.
5. **Artifact harus durable.** Output sementara belum memenuhi dependensi. Hanya output yang tervalidasi dan dipromosikan ke NAS yang dapat digunakan task berikutnya.
6. **QC bukan approval.** Hasil QC dan persetujuan pemilik adalah gerbang yang berbeda.
7. **Publishing hanya setelah approval.** Kegagalan publikasi tidak menghapus artefak produksi yang sudah tervalidasi.

## Variasi deliverable

Satu konsep editorial dapat menghasilkan beberapa deliverable. Durasi, rasio aspek, resolusi, codec, bahasa, dan platform tujuan adalah parameter deliverable, bukan asumsi global platform.

## Sumber

- [Task Execution](../architecture/task-execution.md)
- [Alur kerja produksi](../workflow.md)
- [Input dan output](../inputs-and-outputs.md)
- [Editorial integration boundary](../architecture/editorial-integration-boundary.md)
- [MVP Editorial Intake](../decisions/mvp-editorial-intake.md)
