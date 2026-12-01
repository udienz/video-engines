# Pipeline Produksi

**Pertanyaan yang dijawab:** bagaimana satu deliverable bergerak dari materi editorial menjadi hasil produksi yang siap dipublikasikan?

> Diagram ini adalah alur target end-to-end. Per 1 Desember 2026, workflow engine dan orchestrator (penjadwalan, dispatch ke outbox, rekonsiliasi) sudah ada dan diuji dengan worker tiruan. Intake editorial otomatis, worker sungguhan, storage adapter, QC, approval UI, dan publishing belum tersedia, jadi belum ada pipeline yang menjalankan task media.

## Diagram

```mermaid
flowchart TD
  A["Video Editorial<br/>topik · riset · naskah · storyboard"]
  B["Deliverable Package<br/>package_id + revision"]
  C["Editorial handoff decision<br/>AUTO_ACCEPT / HOLD / REJECT"]
  D{"Intake API<br/>kontrak · revisi · aset · idempotensi"}
  E["Buat job operasional"]
  F["Workflow Engine<br/>pilih versi aktif · validasi DAG"]
  G["Workflow Instance<br/>terpaku pada versi"]
  H["Orchestrator<br/>task siap · dependency · eligibility"]
  I["Pilih worker kompatibel<br/>capability · health · resource"]
  J["Dispatch outbox ke Dramatiq / Redis"]
  K["Dispatch Agent per node"]
  L["Worker claim via Worker Gateway"]
  M["Eksekusi adapter<br/>AI · TTS · media · render"]
  N["Validasi output + checksum"]
  O["Artifact Storage Manager<br/>promosi ke NAS"]
  P["QC<br/>hasil terkait artifact + versi pemeriksa"]
  Q{"Persetujuan produksi<br/>oleh manusia"}
  R["Publishing adapter"]
  S["Status publikasi + artifact final"]

  A --> B --> C --> D
  D -->|"valid"| E
  D -->|"invalid / HOLD / REJECT"| X["Tolak atau tahan intake<br/>alasan terstruktur"]
  E --> F --> G --> H --> I --> J --> K --> L --> M --> N --> O --> P --> Q
  Q -->|"disetujui"| R --> S
  Q -->|"ditolak / perlu koreksi"| Y["HOLD / revisi / pemeriksaan"]
  Y -. "tindakan pemilik" .-> H

  classDef implemented fill:#d9f2df,stroke:#238636,color:#163b22
  classDef planned fill:#fff1cc,stroke:#b78103,color:#5a4100,stroke-dasharray: 5 4
  class A,B,C,D,E,I,K,L,M,N,O,P,Q,R,S,X,Y planned
  class F,G,H,J implemented
```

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
