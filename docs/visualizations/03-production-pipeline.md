# Pipeline Produksi

**Pertanyaan yang dijawab:** bagaimana permintaan Studio atau paket Git bergerak menjadi hasil produksi yang siap dipublikasikan?

> Diagram ini adalah alur konseptual lintas modul. Permintaan dapat berasal dari Studio atau paket Git melalui intake. Status implementasi setiap tahap berubah seiring pengembangan; rujuk dokumen modul dan [Implementation Roadmap](../implementation-roadmap.md), bukan catatan milestone lama.

## Diagram

![Pipeline produksi Video Engines](03-production-pipeline.png)

## Gerbang yang tidak boleh dilewati

1. **Editorial handoff bukan publikasi.** Pada jalur paket Git, AUTO_ACCEPT hanya menyatakan paket editorial boleh diserahkan untuk intake.
2. **Validasi tetap berlaku.** Studio memvalidasi request Studio; intake memvalidasi paket Git, revisi, keputusan, referensi aset, dan idempotensi.
3. **Workflow instance mengunci versi.** Perubahan workflow berikutnya tidak mengubah instance yang sudah dibuat.
4. **Task harus eligible.** Worker dipilih dari capability dan kondisi runtime, bukan dari asumsi satu worker untuk satu jenis task.
5. **Artifact harus durable.** Output sementara belum memenuhi dependensi. Hanya output yang tervalidasi dan dipromosikan ke NAS yang dapat digunakan task berikutnya.
6. **QC bukan approval.** Hasil QC dan persetujuan pemilik adalah gerbang yang berbeda.
7. **Publishing hanya setelah approval.** Kegagalan publikasi tidak menghapus artefak produksi yang sudah tervalidasi.

## Variasi deliverable

Satu konsep dapat menghasilkan beberapa deliverable. Permintaan Studio maupun paket Git dapat menentukan durasi, rasio aspek, resolusi, codec, bahasa, dan platform tujuan sebagai parameter deliverable, bukan asumsi global platform.

## Sumber

- [Task Execution](../architecture/task-execution.md)
- [Alur kerja produksi](../workflow.md)
- [Input dan output](../inputs-and-outputs.md)
- [Editorial integration boundary](../architecture/editorial-integration-boundary.md)
- [MVP Editorial Intake](../decisions/mvp-editorial-intake.md)
