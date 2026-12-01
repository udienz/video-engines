# Workflow DAG

**Pertanyaan yang dijawab:** bagaimana task disusun, apa yang bisa berjalan paralel, dan kapan task berikutnya boleh dimulai?

## Diagram contoh

```mermaid
flowchart TD
  IN["Input tersedia<br/>dari package / artifact refs"]
  PREP["Persiapan aset"]
  TTS["Generate voice"]
  VIS["Generate / siapkan visual"]
  CAP["Siapkan caption"]
  RENDER["Render video"]
  QC["Quality checks"]
  APPROVAL["Persetujuan manusia"]
  PUBLISH["Publikasi"]

  IN --> PREP
  PREP --> TTS
  PREP --> VIS
  PREP --> CAP
  TTS --> RENDER
  VIS --> RENDER
  CAP --> RENDER
  RENDER --> QC --> APPROVAL --> PUBLISH

  classDef example fill:#e8edf3,stroke:#64748b,color:#263445
  class IN,PREP,TTS,VIS,CAP,RENDER,QC,APPROVAL,PUBLISH example
```

> Contoh ini ilustratif untuk menjelaskan DAG, bukan workflow produksi baku atau daftar task type yang sudah terdaftar. Registry baru memiliki `test.echo` khusus tes; task type produksi datang bersama worker di M5.

## Aturan DAG pada MVP

- Graph bersifat statis dan harus acyclic.
- Dependensi adalah all-of / AND: seluruh predecessor yang diwajibkan harus sukses.
- Task independen boleh berjalan paralel jika lolos scheduling dan resource admission.
- Batas default: 100 task, 500 edge, dan kedalaman 20.
- Setiap input task harus dipenuhi oleh edge yang cocok; nama slot, tipe artefak, dan versi kontrak harus sesuai.
- Output parsial, task gagal, HOLD, atau cancelled tidak memenuhi dependency.
- Workflow instance dipatok pada versi definisi immutable ketika dibuat.

## Bagaimana engine mematerialisasi DAG?

1. Pemilik menyimpan draft dengan revision.
2. Validator memeriksa kontrak, ID, edge, siklus, task type, dan kontrak artefak.
3. Publish yang valid menyimpan versi immutable dan proyeksi node/edge secara atomik.
4. Instance dibuat dari versi aktif yang dipatok.
5. Task tanpa predecessor menjadi `READY`; task lain menjadi `PENDING`.
6. Orchestrator mengevaluasi dependensi: saat semua predecessor sukses, task `PENDING` menjadi `READY`, lalu penjadwal mendispatch-nya (lihat [Lifecycle task](05-task-lifecycle.md)).

## Sumber

- [Workflow Engine](../architecture/workflow-engine.md)
- [Task Execution](../architecture/task-execution.md)
- [Data Model](../architecture/data-model.md)
- [MVP Task Dependency and Workflow](../decisions/mvp-task-dependency-workflow.md)
- [MVP Workflow Lifecycle and Operations](../decisions/mvp-workflow-lifecycle-and-operations.md)
