# Lifecycle Task

**Pertanyaan yang dijawab:** apa yang terjadi sejak task siap sampai selesai, ditahan, atau dibatalkan?

## Diagram state

Diagram ini sama dengan tabel transisi di kode (`TRANSITIONS` di `services/orchestrator/src/ve_orchestrator/execution/states.py`). Hanya `transition_task` yang boleh menulis `task_instance.state`.

```mermaid
stateDiagram-v2
  [*] --> PENDING
  [*] --> READY: tanpa predecessor
  PENDING --> READY: semua dependency terpenuhi
  READY --> DISPATCHED: dispatch intent dibuat
  READY --> HOLD: tidak bisa didispatch
  DISPATCHED --> CLAIMED: worker claim tervalidasi
  DISPATCHED --> READY: tidak ada yang claim sebelum batas waktu
  CLAIMED --> RUNNING: eksekusi dimulai
  CLAIMED --> RETRY_WAIT: gagal sementara
  CLAIMED --> HOLD: perlu keputusan manusia
  RUNNING --> SUCCEEDED: output tervalidasi dan durable
  RUNNING --> RETRY_WAIT: gagal sementara
  RUNNING --> HOLD: fatal, tidak dikenal, retry habis, atau timeout
  RETRY_WAIT --> READY: backoff selesai
  HOLD --> READY: pemilik memilih retry
  PENDING --> CANCELLED: dibatalkan
  READY --> CANCELLED: dibatalkan
  DISPATCHED --> CANCELLED: dibatalkan sebelum claim
  RETRY_WAIT --> CANCELLED: dibatalkan
  HOLD --> CANCELLED: dibatalkan
  CLAIMED --> CANCEL_REQUESTED: pembatalan diminta
  RUNNING --> CANCEL_REQUESTED: pembatalan diminta
  CANCEL_REQUESTED --> CANCELLED: penghentian terkonfirmasi
  CANCEL_REQUESTED --> HOLD: berhenti karena timeout
  CANCEL_REQUESTED --> SUCCEEDED: worker selesai sebelum melihat pembatalan
  SUCCEEDED --> [*]
  CANCELLED --> [*]
```

`FAILED` ada di skema tetapi belum punya transisi masuk. Keputusan yang diterima mengirim semua hasil yang tidak bisa dipulihkan (fatal, tidak dikenal, retry habis, timeout) ke `HOLD` untuk ditangani pemilik, dan belum ada keputusan yang menyebut kapan task menjadi `FAILED`. `BLOCKED` bukan status task: workflow yang tidak bisa maju karena predecessor dibatalkan atau ditahan diturunkan menjadi `BLOCKED` di level workflow.

## Mekanisme keselamatan

| Mekanisme | Fungsi |
|---|---|
| Attempt | Membedakan setiap percobaan eksekusi |
| Lease | Hak eksekusi sementara yang kedaluwarsa |
| Generation dan fencing token | Menolak hasil dari attempt lama setelah lease berakhir atau task dipindah |
| Heartbeat | Memperbarui lease, bukan persentase progres |
| Progress | Melaporkan fase dan persentase hanya jika dapat dipercaya |
| Timeout | Batas waktu sejak worker mulai, bukan sejak task masuk antrean |
| Retry budget | Membatasi retry untuk kegagalan yang diklasifikasikan aman |
| HOLD | Menunggu tindakan eksplisit pemilik; notifikasi dikirim sekali per episode |
| Rekonsiliasi | Menemukan kembali pekerjaan yang pesan queue-nya hilang atau terlambat |

## Syarat sukses

Task tidak sukses hanya karena proses adapter keluar dengan kode nol. Output harus lengkap, tervalidasi, dan dipromosikan ke storage durable. Hasil dari generation lama ditolak.

## Status implementasi

State machine, attempt dengan lease dan fencing, penjadwal, outbox ke Dramatiq, rekonsiliasi, dan notifikasi HOLD selesai di Milestone 4 dan diuji dengan worker tiruan. Worker Gateway, dispatch agent, dan worker sungguhan datang di Milestone 5, jadi belum ada task yang dieksekusi worker nyata.

## Sumber

- [Task Execution](../architecture/task-execution.md)
- [Workflow Engine](../architecture/workflow-engine.md)
- [Data Model](../architecture/data-model.md)
- [MVP Worker Failure and Recovery](../decisions/mvp-worker-failure-recovery.md)
- [MVP Task Cancellation](../decisions/mvp-task-cancellation.md)
- [MVP Task Timeout Policy](../decisions/mvp-task-timeout-policy.md)
- [MVP Task Progress Reporting](../decisions/mvp-task-progress-reporting.md)
