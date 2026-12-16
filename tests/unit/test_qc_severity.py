"""QC severity: only failure and critical stop an artifact (decision D30)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ve_contracts.models import QcReportV1
from ve_worker_media.qc import blocks, evaluate

SUBJECT = {"artifact_id": "11111111-1111-1111-1111-111111111111", "sha256": "a" * 64}


def report(verdict: str, *findings: dict[str, object]) -> dict[str, object]:
    return {
        "schema_version": 1,
        "checker": "media.qc",
        "checker_version": "1",
        "subject": SUBJECT,
        "verdict": verdict,
        "findings": list(findings),
    }


def test_a_failed_warning_is_reported_and_does_not_stop_the_video() -> None:
    document = report(
        "PASS",
        {"rule": "media.decodes", "passed": True, "severity": "critical"},
        {"rule": "media.audio_codec", "passed": False, "severity": "warning", "actual": "opus"},
    )
    assert QcReportV1.model_validate(document).verdict == "PASS"
    assert blocks(document["findings"]) is False


def test_a_failed_failure_or_critical_stops_the_video() -> None:
    for severity in ("failure", "critical"):
        document = report("FAIL", {"rule": "media.width", "passed": False, "severity": severity})
        assert QcReportV1.model_validate(document).verdict == "FAIL"
        assert blocks(document["findings"]) is True
    # A finding written before severities existed keeps its old meaning.
    assert blocks([{"rule": "media.width", "passed": False}]) is True


def test_the_contract_refuses_a_verdict_that_contradicts_the_severities() -> None:
    with pytest.raises(ValidationError):
        QcReportV1.model_validate(
            report("FAIL", {"rule": "media.audio_codec", "passed": False, "severity": "warning"})
        )
    with pytest.raises(ValidationError):
        QcReportV1.model_validate(
            report("PASS", {"rule": "media.decodes", "passed": False, "severity": "critical"})
        )


def test_an_unreadable_file_is_critical_and_blocks() -> None:
    findings = evaluate(None, object())  # the probe never ran: nothing can be judged
    assert findings == [{"rule": "media.readable", "passed": False, "severity": "critical"}]
    assert blocks(findings) is True
