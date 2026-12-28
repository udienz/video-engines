"""Task types the Orchestrator recognizes.

Strict validation rejects a definition whose task uses an unknown type or a
task class other than the one registered for that type. Execution details
(capabilities, adapters, timeouts) arrive with the workers in later milestones.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TaskType:
    name: str
    task_class: str
    test_only: bool = False


TASK_TYPES: dict[str, TaskType] = {
    # Runs a DAG without media (issue #25). Never accepted in production.
    "test.echo": TaskType("test.echo", "echo", test_only=True),
    # One video in, one H.264/AAC MP4 out (workers/media).
    "media.transcode": TaskType("media.transcode", "ffmpeg"),
    # A clean master and the brand logo in, the protected deliverable out (workers/media).
    "media.protect": TaskType("media.protect", "ffmpeg"),
    # Checks one video and writes a qc-report (workers/media).
    "media.qc": TaskType("media.qc", "qc"),
    # One narration script in, one narration audio artifact out (workers/render, F5 voice).
    "media.tts": TaskType("media.tts", "tts"),
    # One render bundle and its narration audio in, one vertical video out (workers/render).
    "media.render": TaskType("media.render", "render"),
}
