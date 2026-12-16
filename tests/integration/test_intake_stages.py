"""The four steps behind an intake status, against a real production.

A submitter must be able to tell a finished render from a passed check, an approval, and a
published video. These tests walk one production through all four and read the status at each
point. Decision: docs/decisions/mvp-intake-status.md.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from test_publication_gate import Production, report, running_check

from ve_api import intake_status

pytestmark = pytest.mark.integration


def link(engine: Engine, production: Production) -> UUID:
    """Record the production as an accepted package of one submitter; return the credential."""
    with engine.begin() as conn:
        # The demo tasks are echo tasks; the status reads the classes of the real workflows.
        conn.execute(
            text("UPDATE task_instance SET task_class = 'render' WHERE node_id = 'render'")
        )
        conn.execute(text("UPDATE task_instance SET task_class = 'qc' WHERE node_id = 'check'"))
        credential = conn.execute(
            text(
                "INSERT INTO submitter_credential (name, token_sha256) "
                "VALUES ('editorial', :h) RETURNING id"
            ),
            {"h": "0" * 64},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO intake_record (package_id, package_revision, content_sha256, package, "
                "decision_record, decision_id, assets, warnings, submitter_credential_id, "
                "workflow_instance_id) VALUES ('PH-DEMO-001', '1.0', :h, CAST(:p AS jsonb), '{}', "
                "'D-1', '[]', '[]', :c, :i)"
            ),
            {
                "h": "a" * 64,
                "p": json.dumps({"brand_id": "youtube"}),
                "c": credential,
                "i": production.instance,
            },
        )
    return UUID(str(credential))


def status(engine: Engine, credential: UUID) -> intake_status.IntakeStatus:
    with engine.connect() as conn:
        return intake_status.read(conn, "PH-DEMO-001", "1.0", credential)


def steps(body: intake_status.IntakeStatus) -> tuple[str, str, str, str]:
    s = body.stages
    return s.render, s.qc, s.approval, s.publication


def test_a_production_is_followed_from_the_render_to_the_published_video(engine: Engine) -> None:
    production = running_check(engine)
    credential = link(engine, production)

    # The render is done, the check is running: the video exists but nobody vouched for it.
    body = status(engine, credential)
    assert (body.status, body.stage) == ("in_progress", "checking")
    assert steps(body) == ("done", "running", "pending", "none")
    assert body.output is not None and body.output.startswith(
        f"artifact:{production.video}@sha256:"
    )

    production.complete(report(production.video))
    body = status(engine, credential)
    assert body.status == "awaiting_approval"
    assert steps(body) == ("done", "passed", "pending", "none")

    production.decide()
    body = status(engine, credential)
    assert body.status == "done"  # approved; the video is not published yet
    assert steps(body) == ("done", "passed", "approved", "none")

    handoff = production.hand_off()
    assert steps(status(engine, credential))[3] == "queued"
    for state, remote, expected in (
        ("UPLOADING", None, "uploading"),
        ("RETRY_WAIT", None, "retrying"),
        ("PUBLISHED", "abc", "published"),
    ):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO publication_attempt (publication_id, state, remote_id) "
                    "VALUES (:p, :s, :r) ON CONFLICT (publication_id) DO UPDATE "
                    "SET state = :s, remote_id = :r"
                ),
                {"p": handoff.publication_id, "s": state, "r": remote},
            )
        assert steps(status(engine, credential))[3] == expected


def test_a_failed_check_sends_the_package_back_and_is_not_a_pass(engine: Engine) -> None:
    production = running_check(engine)
    credential = link(engine, production)
    production.complete(report(production.video, "FAIL"))
    body = status(engine, credential)
    # D15: the producer of the checked video is sent back to work, so the render step is
    # pending again while the check keeps its failed verdict. Nothing can be approved.
    assert steps(body) == ("pending", "failed", "pending", "none")
    assert body.status != "published"


def test_a_rejection_is_not_a_pass(engine: Engine) -> None:
    production = running_check(engine)
    credential = link(engine, production)
    production.complete(report(production.video))
    production.decide("REJECTED")
    body = status(engine, credential)
    assert (body.status, body.reason_code) == ("failed", "approval.rejected")
    assert steps(body) == ("done", "passed", "rejected", "none")


def test_the_status_never_carries_a_path_a_host_or_a_platform_address(engine: Engine) -> None:
    production = running_check(engine)
    credential = link(engine, production)
    production.complete(report(production.video))
    production.decide()
    handoff = production.hand_off()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO publication_attempt (publication_id, state, remote_id, remote_url) "
                "VALUES (:p, 'PUBLISHED', 'abc123', 'https://platform.example/watch?v=abc123')"
            ),
            {"p": handoff.publication_id},
        )
    document: dict[str, Any] = json.loads(status(engine, credential).model_dump_json())
    text_form = json.dumps(document).lower()
    for leak in ("abc123", "platform.example", "/var/", "objects/", "staging", "http"):
        assert leak not in text_form
