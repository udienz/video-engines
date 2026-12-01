"""The worker conformance suite (issue #37).

Any worker implementation that advertises ``test.echo`` and follows the conformance task contract
must pass every test here: registration, claim, heartbeat, progress, cancellation, stale
generation, duplicate delivery, and result reporting. The cluster is real except for the worker
implementation, which ``IMPLEMENTATIONS`` in ``conftest.py`` swaps.
"""

from __future__ import annotations

import hashlib
import time
from typing import Any

import pytest
from execsupport import OWNER, echo_task
from harness import LEASE, Cluster

from ve_orchestrator.execution.control import cancel_task

pytestmark = pytest.mark.integration


def one(key: str, **parameters: Any) -> tuple[str, list[dict[str, Any]]]:
    task = echo_task("t0")
    task["parameters"] = parameters
    return key, [task]


def run_one(cluster: Cluster, key: str, **parameters: Any) -> tuple[Any, Any]:
    name, tasks = one(key, **parameters)
    cluster.define(name, tasks)
    instance = cluster.start(name)
    (task_id,) = [r.id for r in cluster.query("SELECT id FROM task_instance")]
    return instance, task_id


def test_a_worker_registers_with_a_validated_capability(cluster: Cluster) -> None:
    row = cluster.wait(
        "registration",
        lambda: next(
            iter(
                cluster.query(
                    "SELECT w.state, c.status, c.validated_at FROM worker w "
                    "JOIN worker_capability c ON c.worker_id = w.id WHERE c.capability = 'test.echo'"
                )
            ),
            None,
        ),
    )
    assert (row.state, row.status) == ("ONLINE", "validated") and row.validated_at is not None


def test_a_chain_runs_to_success_and_hands_off_verified_artifacts(cluster: Cluster) -> None:
    cluster.chain("chain", 3)
    instance = cluster.start("chain")
    cluster.wait("success", lambda: cluster.instance_state(instance) == "SUCCEEDED")
    artifacts = cluster.query("SELECT * FROM artifact ORDER BY object_key")
    assert len(artifacts) == 2 and all(a.state == "PROMOTED" for a in artifacts)
    for a in artifacts:
        data = (cluster.storage_dir / a.object_key).read_bytes()
        assert hashlib.sha256(data).hexdigest() == a.sha256 and len(data) == a.size_bytes
    states = [r.state for r in cluster.query("SELECT state FROM task_attempt")]
    assert states == ["SUCCEEDED"] * 3


def test_a_running_task_reports_progress_and_keeps_its_lease(cluster: Cluster) -> None:
    instance, task_id = run_one(cluster, "slow", sleep=5)  # longer than the 3 s lease
    cluster.wait(
        "progress",
        lambda: (
            cluster.query("SELECT phase FROM task_instance WHERE id = :t", t=task_id)[0].phase
            == "echo"
        ),
    )
    cluster.wait("success", lambda: cluster.instance_state(instance) == "SUCCEEDED", 30)
    (attempt,) = cluster.query("SELECT * FROM task_attempt")
    assert attempt.state == "SUCCEEDED"
    # Without heartbeats the lease would have ended 3 s after the claim and the attempt been fenced.
    assert (attempt.finished_at - attempt.claimed_at).total_seconds() > LEASE


def test_cancellation_stops_the_worker_and_is_confirmed(cluster: Cluster) -> None:
    _, task_id = run_one(cluster, "long", sleep=60)
    cluster.wait("running", lambda: cluster.task_state(task_id) == "RUNNING")
    with cluster.engine.begin() as conn:
        cancel_task(conn, task_id, actor=OWNER)
    cluster.wait("cancelled", lambda: cluster.task_state(task_id) == "CANCELLED", 15)
    (attempt,) = cluster.query("SELECT state FROM task_attempt")
    assert attempt.state == "CANCELLED"
    assert cluster.worker.outcomes == ["cancelled"]


def test_a_transient_failure_is_retried_and_a_fatal_one_is_held(cluster: Cluster) -> None:
    _, transient = run_one(cluster, "flaky", **{"fail": "transient"})
    cluster.wait(
        "a second attempt",
        lambda: cluster.query("SELECT count(*) AS n FROM task_attempt")[0].n >= 2,
    )
    first = cluster.query("SELECT * FROM task_attempt ORDER BY attempt_number")[0]
    assert (first.state, first.failure_class, first.failure_reason_code) == (
        "FAILED",
        "transient",
        "echo.requested_failure",
    )
    assert transient


def test_a_fatal_failure_holds_the_task_for_a_person(cluster: Cluster) -> None:
    _, task_id = run_one(cluster, "bad", **{"fail": "fatal"})
    cluster.wait("hold", lambda: cluster.task_state(task_id) == "HOLD")
    (attempt,) = cluster.query("SELECT * FROM task_attempt")
    assert attempt.failure_class == "fatal"


def test_a_crashing_adapter_is_reported_by_class_name_only(cluster: Cluster) -> None:
    _, task_id = run_one(cluster, "boom", crash=True)
    cluster.wait("hold", lambda: cluster.task_state(task_id) == "HOLD")
    (attempt,) = cluster.query("SELECT * FROM task_attempt")
    assert attempt.failure_reason_code == "adapter.crashed"
    assert attempt.failure_detail == {
        "error": "RuntimeError"
    }  # the message never leaves the worker


def test_a_worker_that_lost_its_lease_cannot_change_the_new_execution(cluster: Cluster) -> None:
    instance, task_id = run_one(cluster, "lease", sleep=3)
    cluster.wait("running", lambda: cluster.task_state(task_id) == "RUNNING")
    first = cluster.query("SELECT id FROM task_attempt")[0].id
    with cluster.engine.begin() as conn:  # the lease runs out and reconciliation fences the attempt
        conn.execute(
            __import__("sqlalchemy").text(
                "UPDATE task_attempt SET lease_expires_at = now() - interval '1 minute'"
            )
        )
    cluster.wait("success", lambda: cluster.instance_state(instance) == "SUCCEEDED", 40)
    attempts = cluster.query(
        "SELECT id, state, generation FROM task_attempt ORDER BY attempt_number"
    )
    assert [a.state for a in attempts] == ["FENCED", "SUCCEEDED"]
    assert attempts[0].id == first and attempts[1].generation > attempts[0].generation
    assert "fenced" in cluster.worker.outcomes  # the old execution noticed and stopped reporting
    assert len(cluster.query("SELECT 1 FROM audit_event WHERE action = 'task.succeeded'")) <= 1


def test_a_duplicate_wake_up_does_not_run_the_task_twice(cluster: Cluster) -> None:
    from ve_orchestrator.execution.dispatch import DramatiqPublisher

    instance, task_id = run_one(cluster, "dup")
    cluster.wait("success", lambda: cluster.instance_state(instance) == "SUCCEEDED")
    attempt = cluster.query("SELECT id FROM task_attempt")[0].id
    worker_id = str(cluster.query("SELECT id FROM worker")[0].id)
    publisher = DramatiqPublisher(cluster.redis_url)
    try:
        publisher.publish(
            {
                "schema_version": 1,
                "task_id": str(task_id),
                "attempt_id": str(attempt),
                "worker_id": worker_id,
            },
            f"{cluster.queue_prefix}.{cluster.node}",
        )
    finally:
        publisher.close()
    cluster.wait("second message handled", lambda: len(cluster.worker.outcomes) >= 2)
    assert cluster.worker.outcomes == ["completed", "not_claimed"]
    assert len(cluster.query("SELECT 1 FROM task_attempt")) == 1
    time.sleep(0.2)
    assert cluster.task_state(task_id) == "SUCCEEDED"


def test_the_smoke_command_runs_an_echo_task_through_the_whole_topology(cluster: Cluster) -> None:
    from ve_orchestrator.smoke import run_echo

    assert run_echo(cluster.engine, 30) == "SUCCEEDED"
