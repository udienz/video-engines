"""The S3 store: the same promises as the filesystem store, against an in-memory S3 server."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fake_s3 import FakeS3

from ve_artifacts import (
    IntegrityError,
    Measured,
    StagedMissingError,
    StorageUnavailableError,
    TooLargeError,
    UnsafeObjectError,
    object_key,
)
from ve_artifacts import s3 as s3_module
from ve_artifacts.s3 import S3Config, S3Store

DATA = b"frames" * 1000
EXPECTED = Measured(len(DATA), hashlib.sha256(DATA).hexdigest())


@pytest.fixture
def server() -> Iterator[FakeS3]:
    fake = FakeS3()
    fake.start()
    yield fake
    fake.stop()


def make_store(server: FakeS3, tmp_path: Path, **changes: object) -> S3Store:
    config = S3Config(
        endpoint=server.endpoint,
        bucket="ve",
        access_key="AKTEST",
        secret_key="secret",
        timeout_seconds=5,
        spool_dir=tmp_path / "spool",
        **changes,  # type: ignore[arg-type]
    )
    (tmp_path / "spool").mkdir(exist_ok=True)
    return S3Store(config)


@pytest.fixture
def store(server: FakeS3, tmp_path: Path) -> S3Store:
    store = make_store(server, tmp_path)
    store.initialize()
    return store


def new_ids() -> tuple[str, str]:
    return str(uuid.uuid4()), object_key(uuid.uuid4())


def source(tmp_path: Path, data: bytes = DATA) -> Path:
    path = tmp_path / "output.bin"
    path.write_bytes(data)
    return path


def test_a_staged_output_is_promoted_verified_and_fetched(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    assert store.stage(attempt, "video", source(tmp_path)) == EXPECTED
    store.promote(attempt, "video", key, EXPECTED)
    store.verify(key, EXPECTED)
    store.fetch(key, tmp_path / "input", EXPECTED)
    assert (tmp_path / "input").read_bytes() == DATA
    assert server.objects[key] == DATA


def test_every_request_is_signed_and_carries_the_payload_hash(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    attempt, _ = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    puts = [h for method, key, h in server.requests if method == "PUT" and key.endswith("/video")]
    assert puts[-1]["x-amz-content-sha256"] == EXPECTED.sha256
    assert all("AWS4-HMAC-SHA256" in h["authorization"] for _, _, h in server.requests)
    assert all("x-amz-date" in h for _, _, h in server.requests)


def test_a_staged_output_with_the_wrong_hash_is_not_published(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    with pytest.raises(IntegrityError):
        store.promote(attempt, "video", key, Measured(len(DATA), "0" * 64))
    assert key not in server.objects
    assert not any(f.name.startswith(".spool-") for f in (tmp_path / "spool").iterdir())


def test_a_staged_output_larger_than_declared_is_an_integrity_error(
    store: S3Store, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    with pytest.raises(IntegrityError):
        store.promote(attempt, "video", key, Measured(10, EXPECTED.sha256))


def test_promoting_twice_is_safe_and_works_after_staging_is_cleared(
    store: S3Store, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    store.promote(attempt, "video", key, EXPECTED)
    store.discard_staging(attempt)
    store.promote(attempt, "video", key, EXPECTED)
    store.verify(key, EXPECTED)


def test_promoting_something_never_staged_says_so(store: S3Store) -> None:
    attempt, key = new_ids()
    with pytest.raises(StagedMissingError):
        store.promote(attempt, "video", key, EXPECTED)


def test_fetch_and_verify_detect_a_changed_or_missing_object(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    store.promote(attempt, "video", key, EXPECTED)
    server.objects[key] = b"x" * len(DATA)
    with pytest.raises(IntegrityError):
        store.verify(key, EXPECTED)
    with pytest.raises(IntegrityError):
        store.fetch(key, tmp_path / "input", EXPECTED)
    assert not (tmp_path / "input").exists()
    del server.objects[key]
    with pytest.raises(StagedMissingError):
        store.verify(key, EXPECTED)


def test_a_bucket_without_the_markers_is_not_the_store(server: FakeS3, tmp_path: Path) -> None:
    store = make_store(server, tmp_path)
    server.exists = True  # a bucket someone created empty
    with pytest.raises(StorageUnavailableError):
        store.check()
    store.initialize()
    store.check(writable=("staging", "objects"))
    assert sorted(k for k in server.objects if ".ve-write-check" in k) == [
        "objects/.ve-write-check",
        "staging/.ve-write-check",
    ]
    store.check(writable=("staging", "objects"))  # overwrites, adds nothing
    assert len([k for k in server.objects if ".ve-write-check" in k]) == 2


def test_an_unreachable_or_refusing_server_is_unavailable(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    server.fail_with = 500
    with pytest.raises(StorageUnavailableError):
        store.check()
    server.fail_with = 403
    with pytest.raises(StorageUnavailableError):
        store.check()
    server.stop()
    with pytest.raises(StorageUnavailableError):
        store.check()


def test_an_upload_is_published_on_commit_only(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    _, key = new_ids()
    upload = store.upload(len(DATA))
    upload.write(DATA[:100])
    upload.write(DATA[100:])
    assert upload.seal() == EXPECTED
    assert key not in server.objects
    upload.commit(key)
    assert server.objects[key] == DATA
    assert not any(f.name.startswith(".spool-") for f in (tmp_path / "spool").iterdir())


def test_an_aborted_upload_leaves_nothing(store: S3Store, server: FakeS3, tmp_path: Path) -> None:
    before = dict(server.objects)
    upload = store.upload(len(DATA))
    upload.write(DATA)
    upload.abort()
    assert server.objects == before
    assert not any(f.name.startswith(".spool-") for f in (tmp_path / "spool").iterdir())


def test_an_upload_over_the_limit_is_refused_and_cleaned_up(store: S3Store, tmp_path: Path) -> None:
    upload = store.upload(10)
    with pytest.raises(TooLargeError):
        upload.write(DATA)
    assert not any(f.name.startswith(".spool-") for f in (tmp_path / "spool").iterdir())


def test_an_object_over_the_single_put_limit_is_refused(
    store: S3Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(s3_module, "MAX_SINGLE_PUT", 10)
    upload = store.upload(10**9)
    with pytest.raises(TooLargeError):
        upload.write(DATA)


def test_a_staged_upload_is_visible_only_after_commit(store: S3Store, server: FakeS3) -> None:
    attempt, _ = new_ids()
    staged = store.stage_upload(attempt, "video", len(DATA))
    staged.write(DATA)
    assert staged.seal() == EXPECTED
    assert f"staging/{attempt}/video" not in server.objects
    staged.commit()
    assert server.objects[f"staging/{attempt}/video"] == DATA


def test_staged_attempts_and_discard_follow_every_page(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    attempts = [str(uuid.uuid4()) for _ in range(5)]
    for attempt in attempts:
        store.stage(attempt, "video", source(tmp_path))
        store.stage(attempt, "thumb", source(tmp_path))
    assert store.staged_attempts() == sorted(attempts)
    store.discard_staging(attempts[0])
    assert attempts[0] not in store.staged_attempts()
    assert not [k for k in server.objects if attempts[0] in k]
    assert len(store.staged_attempts()) == 4


def test_a_readable_path_is_downloaded_once_and_reused(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    store.promote(attempt, "video", key, EXPECTED)
    path = store.readable_path(key)
    assert path.read_bytes() == DATA
    gets = sum(1 for method, k, _ in server.requests if method == "GET" and k == key)
    assert store.readable_path(key) == path
    assert sum(1 for method, k, _ in server.requests if method == "GET" and k == key) == gets
    with pytest.raises(StagedMissingError):
        store.readable_path(object_key(uuid.uuid4()))


def test_delete_removes_the_object_and_its_cached_copy(
    store: S3Store, server: FakeS3, tmp_path: Path
) -> None:
    attempt, key = new_ids()
    store.stage(attempt, "video", source(tmp_path))
    store.promote(attempt, "video", key, EXPECTED)
    path = store.readable_path(key)
    store.delete(key)
    store.delete(key)  # deleting what is gone is fine
    assert key not in server.objects
    assert not path.exists()


def test_stale_spool_and_cache_files_are_removed(store: S3Store, tmp_path: Path) -> None:
    stale = tmp_path / "spool" / ".spool-old"
    stale.write_bytes(b"x")
    import os

    os.utime(stale, (0, 0))
    fresh = tmp_path / "spool" / ".spool-new"
    fresh.write_bytes(b"x")
    assert store.remove_stale_temporaries(3600) == 1
    assert not stale.exists() and fresh.exists()


def test_keys_that_are_not_ours_are_refused(store: S3Store, tmp_path: Path) -> None:
    with pytest.raises(UnsafeObjectError):
        store.fetch("objects/../x", tmp_path / "x", EXPECTED)
    with pytest.raises(UnsafeObjectError):
        store.fetch("staging/" + str(uuid.uuid4()) + "/video", tmp_path / "x", EXPECTED)
    with pytest.raises(UnsafeObjectError):
        store.stage("not-an-attempt", "video", source(tmp_path))
    with pytest.raises(UnsafeObjectError):
        store.stage(str(uuid.uuid4()), "Bad Slot", source(tmp_path))
    with pytest.raises(UnsafeObjectError):
        store.discard_staging("../x")


def test_an_endpoint_that_is_not_http_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        S3Store(S3Config(endpoint="ftp://x", bucket="b", access_key="a", secret_key="s"))


def test_the_cli_creates_the_bucket_and_markers_and_then_checks_them(
    server: FakeS3, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ve_artifacts.__main__ import main

    monkeypatch.setenv("VE_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("VE_STORAGE_S3_ENDPOINT", server.endpoint)
    monkeypatch.setenv("VE_STORAGE_S3_BUCKET", "ve")
    monkeypatch.setenv("VE_STORAGE_S3_ACCESS_KEY", "AKTEST")
    monkeypatch.setenv("VE_STORAGE_S3_SECRET_KEY", "secret")
    assert main(["check"]) == 1  # no bucket yet: not the store
    assert main(["init"]) == 0
    assert main(["check"]) == 0
    assert {"staging/.ve-store", "objects/.ve-store"} <= set(server.objects)
    monkeypatch.delenv("VE_STORAGE_S3_SECRET_KEY")
    assert main(["check"]) == 1
    assert "VE_STORAGE_S3_SECRET_KEY" in capsys.readouterr().err


def test_the_settings_pick_the_s3_store_and_refuse_a_half_configured_one() -> None:
    from pydantic import ValidationError

    from ve_orchestrator.artifacts import StorageSettings

    assert StorageSettings().backend == "filesystem"
    with pytest.raises(ValidationError):
        StorageSettings(backend="s3", s3_endpoint="http://store:9000")
    settings = StorageSettings(
        backend="s3",
        s3_endpoint="http://store:9000",
        s3_access_key="AK-visible-not",
        s3_secret_key="SK-hidden-value",  # type: ignore[arg-type]
    )
    assert isinstance(settings.store(), S3Store)
    assert "SK-hidden-value" not in repr(settings)  # the secret is masked
