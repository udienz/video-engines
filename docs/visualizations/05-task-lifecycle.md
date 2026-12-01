# Lifecycle Task

**Pertanyaan yang dijawab:** apa yang terjadi sejak task siap sampai selesai, gagal, ditahan, atau dibatalkan?

## Diagram state

```mermaid
stateDiagram-v2
  [*] --> PENDING
  PENDING --> READY: semua dependency terpenuhi
  READY --> DISPATCHED: dispatch intent dibuat
  DISPATCHED --> CLAIMED: worker claim tervalidasi
  DISPATCHED --> READY: dispatch kedaluwarsa / perlu rekonsiliasi
  CLAIMED --> RUNNING: eksekusi dimulai
  CLAIMED --> READY: claim dilepas / lease pulih
  RUNNING --> SUCCEEDED: output tervalidasi dan durable
  RUNNING --> RETRY_WAIT: kegagalan transient yang aman
  RETRY_WAIT --> READY: backoff selesai dan eligibility diperiksa ulang
  RUNNING --> FAILED: kegagalan fatal / retry habis
  RUNNING --> HOLD: kegagalan perlu keputusan manusia
  HOLD --> READY: pemilik memilih retry setelah koreksi
  READY --> CANCELLED: pembatalan sebelum eksekusi
  DISPATCHED --> CANCELLED: pembatalan sebelum claim
  CLAIMED --> CANCEL_REQUESTED: pembatalan diminta
  RUNNING --> CANCEL_REQUESTED: pembatalan diminta
  CANCEL_REQUESTED --> CANCELLED: penghentian terkonfirmasi / fencing aman
  SUCCEEDED --> [*]
  FAILED --> [*]
  CANCELLED --> [*]
```

Catatan: diagram merangkum lifecycle yang diterima; transisi final harus mengikuti state machine implementasi M4 dan decision records. `BLOCKED` bukan status task: kondisi workflow yang tidak dapat melanjutkan karena task predecessor dibatalkan atau tidak ada task yang bisa maju diturunkan pada level workflow.

## Mekanisme keselamatan

| Mekanisme | Fungsi |
|---|---|
| Attempt | Membedakan setiap percobaan eksekusi |
| Lease | Hak eksekusi sementara yang kedaluwarsa |
| Generation / fencing token | Menolak hasil dari attempt lama setelah lease/reassignment |
| Heartbeat | Memperbarui liveness/lease, bukan persentase progres |
| Progress | Melaporkan fase dan persentase hanya jika dapat dipercaya |
| Timeout | Batas waktu eksekusi sejak worker mulai, bukan sejak task masuk antrean |
| Retry budget | Membatasi retry untuk kegagalan yang diklasifikasikan aman |
| HOLD | Memerlukan tindakan eksplisit manusia |
| Reconciliation | Menemukan kembali pekerjaan eligible jika pesan queue hilang/terlambat |

## Syarat sukses

Task tidak sukses hanya karena proses adapter keluar dengan kode nol. Output harus lengkap, tervalidasi, memiliki integritas yang diperiksa, dan dipromosikan ke storage durable. Hasil dari generation lama ditolak.

## Status implementasi

Workflow instance dan derivasi status workflow telah tersedia pada M3. Dispatch, claim, lease, heartbeat, retry, cancellation, dan recovery runtime adalah cakupan M4–M5, bukan fitur yang boleh diasumsikan sudah berjalan.

## Sumber

- [Workflow Engine](../architecture/workflow-engine.md)
- [Data Model](../architecture/data-model.md)
- [MVP Worker Failure and Recovery](../decisions/mvp-worker-failure-recovery.md)
- [MVP Task Cancellation](../decisions/mvp-task-cancellation.md)
- [MVP Task Timeout Policy](../decisions/mvp-task-timeout-policy.md)
- [MVP Task Progress Reporting](../decisions/mvp-task-progress-reporting.md)
