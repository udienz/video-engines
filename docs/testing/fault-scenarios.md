# Fault Scenarios

- Status: Every scenario of [Implementation Guide](../../IMPLEMENTATION_GUIDE.md), Milestone 8, has an automated test (issue [#48](https://github.com/udienz/video-engines/issues/48))
- `tests/unit/test_fault_scenarios.py` fails when a test named here no longer exists

These tests inject each fault against real PostgreSQL and Redis in CI, and the ones that need FFmpeg run locally (`make test-integration`, see [Development](../development.md#tes-integrasi)). Filesystem database-and-artifact restore runs in the dedicated `Filesystem backup and restore` workflow. S3 outage behavior is covered by the fake-server unit tests; it is not a live RustFS outage test.

| Scenario | Expected behavior | Test |
|---|---|---|
| API restart | A repeated request is answered without a second production | `tests/integration/test_intake.py::test_a_restarted_api_answers_a_repeat_without_a_second_production` |
| Orchestrator restart | The new process finishes the work | `tests/integration/test_dispatch_recovery.py::test_a_restarted_orchestrator_finishes_what_the_old_one_started` |
| Redis restart | Lost messages are dispatched again from PostgreSQL | `tests/integration/test_dispatch_recovery.py::test_a_message_lost_with_the_broker_is_dispatched_again` |
| Redis restart | The dispatch agent keeps running through the outage | `tests/integration/test_dispatch_agent.py::test_a_worker_with_nothing_to_do_gets_204_and_a_redis_outage_does_not_stop_the_agent` |
| Worker crash | A silent worker's execution is fenced and cannot change the new one | `tests/integration/conformance/test_worker_conformance.py::test_a_worker_that_lost_its_lease_cannot_change_the_new_execution` |
| Lease expiry | A fenced worker cannot report | `tests/integration/test_worker_gateway.py::test_a_fenced_worker_cannot_report_after_the_lease_ran_out` |
| Duplicate delivery | The task runs once | `tests/integration/conformance/test_worker_conformance.py::test_a_duplicate_wake_up_does_not_run_the_task_twice` |
| Stale result | Refused, nothing changes | `tests/integration/test_worker_gateway.py::test_a_stale_generation_changes_nothing` |
| S3 endpoint outage | Store readiness reports the backend as unavailable | `tests/unit/test_s3_store.py::test_an_unreachable_or_refusing_server_is_unavailable` |
| Disk pressure | A worker without scratch space gets no work | `tests/unit/test_scheduling.py::test_each_hard_gate_rejects_with_its_own_code` |
| Disk pressure | A full disk during a transcode is retried | `tests/integration/test_media_transcode.py::test_a_full_scratch_disk_is_a_transient_failure` |
| Unsupported capability | The task stays ready with a reason | `tests/integration/test_execution_flow.py::test_hard_gates_keep_the_task_ready_with_a_reason` |
| Invalid artifact | Invalidated; the slot can be retried | `tests/integration/test_artifacts.py::test_bytes_that_do_not_match_are_invalidated_and_the_slot_can_be_retried` |
| Timeout | Stopped, then HOLD | `tests/integration/test_execution_flow.py::test_the_deadline_is_not_extended_by_heartbeats_and_ends_in_hold` |
| Cancellation race | A result that wins the race is kept | `tests/integration/test_execution_flow.py::test_a_result_that_beats_the_cancellation_is_kept` |
| Retry exhaustion | HOLD | `tests/integration/test_execution_flow.py::test_transient_failures_retry_with_backoff_then_hold` |
| Projection drift | Dispatch blocked until rebuilt | `tests/integration/test_execution_flow.py::test_a_drifted_projection_blocks_dispatch_until_reconcile_rebuilds_it` |
| Database restore | Restored artifacts match their recorded hashes | `tests/integration/test_backup_restore.py::test_restic_restore_matches_promoted_artifact_hashes` |
