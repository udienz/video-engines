"""The filesystem store: promotion verifies what it publishes and trusts nothing in staging."""

from __future__ import annotations

import hashlib
import os
import stat
import uuid
from pathlib import Path

import pytest

from ve_artifacts import (
    FilesystemStore,
    IntegrityError,
    Measured,
    StagedMissingError,
    StorageUnavailableError,
    TooLargeError,
    UnsafeObjectError,
    object_key,
)
from ve_artifacts.__main__ import main

DATA = b"frames" * 1000
EXPECTED = Measured(len(DATA), hashlib.sha256(DATA).hexdigest())


@pytest.fixture
def store(tmp_path: Path) -> FilesystemStore:
    store = FilesystemStore(tmp_path / "store")
    store.initialize()
    return store


def new_ids() -> tuple[str, str]:
    return str(uuid.uuid4()), object_key(uuid.uuid4())


def source(tmp_path: Path, data: bytes = DATA) -> Path:
    path = tmp_path / "output.bin"
    path.write_bytes(data)
    return path


def published(store: FilesystemStore) -> list[str]:
    """Everything in the objects area except the marker, including temporary files."""
    return sorted(p.name for p in (store.root / "objects").iterdir() if p.name != ".ve-store")


def test_a_staged_output_is_promoted_verified_and_fetched(
    store: FilesystemStore, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    assert store.stage(attempt, "video", source(tmp_path)) == EXPECTED
    store.promote(attempt, "video", key, EXPECTED)
    store.verify(key, EXPECTED)
    store.fetch(key, tmp_path / "input", EXPECTED)
    assert (tmp_path / "input").read_bytes() == DATA
    assert stat.S_IMODE((store.root / key).stat().st_mode) == 0o444
    assert published(store) == [key.split("/")[1]]


def test_promotion_can_be_repeated_after_staging_is_gone(
    store: FilesystemStore, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    store.promote(attempt, "video", key, EXPECTED)
    store.discard_staging(attempt)
    store.promote(attempt, "video", key, EXPECTED)
    store.verify(key, EXPECTED)


@pytest.mark.parametrize(
    "declared",
    [
        Measured(EXPECTED.size_bytes, "0" * 64),
        Measured(EXPECTED.size_bytes - 1, EXPECTED.sha256),
        Measured(EXPECTED.size_bytes + 1, EXPECTED.sha256),
    ],
    ids=["other-hash", "larger-than-declared", "smaller-than-declared"],
)
def test_bytes_that_do_not_match_are_never_published(
    store: FilesystemStore, tmp_path: Path, declared: Measured
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    with pytest.raises(IntegrityError):
        store.promote(attempt, "video", key, declared)
    assert published(store) == []


def test_writing_to_staging_after_promotion_cannot_change_the_object(
    store: FilesystemStore, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    with (store.root / "staging" / attempt / "video").open("ab") as kept_open:
        store.promote(attempt, "video", key, EXPECTED)
        kept_open.write(b"tampered")
    store.verify(key, EXPECTED)


def test_nothing_staged_is_reported_as_missing(store: FilesystemStore) -> None:
    attempt, key = new_ids()
    with pytest.raises(StagedMissingError):
        store.promote(attempt, "video", key, EXPECTED)


def test_a_staged_link_is_not_followed(store: FilesystemStore, tmp_path: Path) -> None:
    """A worker must not be able to publish a file of the control plane by linking to it."""
    secret = source(tmp_path)  # same bytes, so only the refusal protects it
    attempt, key = new_ids()
    (store.root / "staging" / attempt).mkdir()
    (store.root / "staging" / attempt / "video").symlink_to(secret)
    with pytest.raises(UnsafeObjectError):
        store.promote(attempt, "video", key, EXPECTED)
    assert published(store) == []


def test_a_linked_attempt_directory_is_not_followed(store: FilesystemStore, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "video").write_bytes(DATA)
    attempt, key = new_ids()
    (store.root / "staging" / attempt).symlink_to(outside)
    with pytest.raises(UnsafeObjectError):
        store.promote(attempt, "video", key, EXPECTED)
    assert published(store) == []


def test_a_planted_pipe_is_refused_without_hanging(store: FilesystemStore) -> None:
    attempt, key = new_ids()
    (store.root / "staging" / attempt).mkdir()
    os.mkfifo(store.root / "staging" / attempt / "video")
    with pytest.raises(UnsafeObjectError):
        store.promote(attempt, "video", key, EXPECTED)


def test_discarding_staging_removes_a_link_and_keeps_its_target(
    store: FilesystemStore, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    linked, nested = str(uuid.uuid4()), str(uuid.uuid4())
    (store.root / "staging" / linked).symlink_to(outside)
    (store.root / "staging" / nested).mkdir()
    (store.root / "staging" / nested / "inner").symlink_to(outside)
    assert store.staged_attempts() == sorted([linked, nested])
    store.discard_staging(linked)
    store.discard_staging(nested)
    assert store.staged_attempts() == [] and (outside / "keep").read_text() == "keep"


# A fixed attempt id keeps the test ids equal in every pytest-xdist worker.
ATTEMPT = "6f1c2a52-3a8e-4b8e-9d57-0c1f3b2a4d11"


@pytest.mark.parametrize(
    ("attempt", "slot", "key"),
    [
        ("../../etc", "video", None),
        (ATTEMPT, "../video", None),
        (ATTEMPT, "video", "objects/../staging/x"),
        (ATTEMPT, "video", "/etc/passwd"),
        (ATTEMPT, "video", "staging/x"),
    ],
)
def test_names_that_could_leave_the_store_are_refused(
    store: FilesystemStore, attempt: str, slot: str, key: str | None
) -> None:
    with pytest.raises(UnsafeObjectError):
        store.promote(attempt, slot, key or object_key(uuid.uuid4()), EXPECTED)


def test_an_unmounted_store_refuses_every_write(tmp_path: Path) -> None:
    """Without the markers the directory is just local disk: nothing may be written to it."""
    root = tmp_path / "mount-point"
    (root / "staging").mkdir(parents=True)
    (root / "objects").mkdir()
    store = FilesystemStore(root)
    attempt, key = new_ids()
    with pytest.raises(StorageUnavailableError):
        store.check(writable=("staging", "objects"))
    with pytest.raises(StorageUnavailableError):
        store.stage(attempt, "video", source(tmp_path))
    with pytest.raises(StorageUnavailableError):
        store.promote(attempt, "video", key, EXPECTED)
    with pytest.raises(StorageUnavailableError):
        store.upload(100)
    assert list((root / "staging").iterdir()) == [] and list((root / "objects").iterdir()) == []


def test_an_error_never_carries_a_host_path(tmp_path: Path) -> None:
    store = FilesystemStore(tmp_path / "absent")
    with pytest.raises(StorageUnavailableError) as refused:
        store.check()
    assert str(tmp_path) not in refused.value.message


def test_an_upload_is_published_in_one_step_or_not_at_all(store: FilesystemStore) -> None:
    key = object_key(uuid.uuid4())
    upload = store.upload(len(DATA))
    upload.write(DATA)
    assert not (store.root / key).exists()
    assert upload.seal() == EXPECTED
    upload.commit(key)
    upload.abort()
    assert published(store) == [key.split("/")[1]]


def test_an_upload_over_the_limit_leaves_nothing(store: FilesystemStore) -> None:
    upload = store.upload(10)
    with pytest.raises(TooLargeError):
        upload.write(DATA)
    assert published(store) == []


def test_only_old_temporary_files_are_removed(store: FilesystemStore) -> None:
    old, fresh = store.root / "objects" / ".tmp-old", store.root / "objects" / ".tmp-fresh"
    old.write_bytes(b"x")
    fresh.write_bytes(b"x")
    os.utime(old, (0, 0))
    assert store.remove_stale_temporaries(3600) == 1
    assert published(store) == [".tmp-fresh"]


def test_the_init_command_marks_a_directory_as_the_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = str(tmp_path / "new")
    assert main(["check", "--root", root]) == 1
    assert "storage.unavailable" in capsys.readouterr().err
    assert main(["init", "--root", root]) == 0
    assert main(["check", "--root", root]) == 0


# --- staged uploads from a worker without the store's disk -------------------------------


def test_a_staged_upload_becomes_visible_in_one_step_and_is_then_promoted(
    store: FilesystemStore,
) -> None:
    attempt, key = new_ids()
    upload = store.stage_upload(attempt, "video", len(DATA))
    upload.write(DATA[:100])
    assert store.staged_attempts() == [attempt]  # the directory exists, the slot does not
    with pytest.raises(StagedMissingError):
        store.promote(attempt, "video", key, EXPECTED)
    upload.write(DATA[100:])
    assert upload.seal() == EXPECTED
    upload.commit()
    store.promote(attempt, "video", key, EXPECTED)
    store.verify(key, EXPECTED)


def test_an_aborted_or_oversized_staged_upload_leaves_no_slot_and_no_temporary_file(
    store: FilesystemStore,
) -> None:
    attempt, key = new_ids()
    aborted = store.stage_upload(attempt, "video", len(DATA))
    aborted.write(DATA[:10])
    aborted.abort()
    too_big = store.stage_upload(attempt, "video", 5)
    with pytest.raises(TooLargeError):
        too_big.write(DATA)
    assert list((store.root / "staging" / attempt).iterdir()) == []
    with pytest.raises(StagedMissingError):
        store.promote(attempt, "video", key, EXPECTED)


def test_a_repeated_staged_upload_replaces_the_slot_atomically(store: FilesystemStore) -> None:
    attempt, key = new_ids()
    for data in (b"first", DATA):
        upload = store.stage_upload(attempt, "video", len(DATA))
        upload.write(data)
        upload.seal()
        upload.commit()
    store.promote(attempt, "video", key, EXPECTED)  # the last complete upload wins


def test_two_staged_uploads_of_one_slot_do_not_share_a_temporary_file(
    store: FilesystemStore,
) -> None:
    attempt, key = new_ids()
    first = store.stage_upload(attempt, "video", len(DATA))
    second = store.stage_upload(attempt, "video", len(DATA))
    first.write(DATA[:50])
    second.write(DATA)
    second.seal()
    second.commit()
    first.abort()  # the abandoned one must not damage the committed slot
    store.promote(attempt, "video", key, EXPECTED)


def test_a_staged_upload_refuses_names_that_could_leave_the_store(store: FilesystemStore) -> None:
    with pytest.raises(UnsafeObjectError):
        store.stage_upload("../x", "video", 10)
    with pytest.raises(UnsafeObjectError):
        store.stage_upload(str(uuid.uuid4()), "../video", 10)


def test_an_unmounted_store_refuses_a_staged_upload(tmp_path: Path) -> None:
    with pytest.raises(StorageUnavailableError):
        FilesystemStore(tmp_path / "missing").stage_upload(str(uuid.uuid4()), "video", 10)


def test_a_staged_upload_never_follows_a_planted_link(
    store: FilesystemStore, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    attempt, key = new_ids()
    (store.root / "staging" / attempt).symlink_to(outside, target_is_directory=True)
    with pytest.raises(UnsafeObjectError):
        store.stage_upload(attempt, "video", len(DATA))
    assert list(outside.iterdir()) == []  # nothing was written through the link

    # A link planted in place of the slot is replaced by the rename, not followed.
    other, key = new_ids()
    directory = store.root / "staging" / other
    directory.mkdir()
    target = tmp_path / "victim"
    target.write_bytes(b"keep")
    (directory / "video").symlink_to(target)
    upload = store.stage_upload(other, "video", len(DATA))
    upload.write(DATA)
    upload.seal()
    upload.commit()
    assert target.read_bytes() == b"keep"
    store.promote(other, "video", key, EXPECTED)
