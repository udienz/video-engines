"""Provider-neutral artifact storage (decision: docs/decisions/mvp-storage-model.md)."""

from ve_artifacts.filesystem import FilesystemStore
from ve_artifacts.s3 import S3Config, S3Store
from ve_artifacts.store import (
    DEFAULT_PROVIDER,
    ArtifactStore,
    IntegrityError,
    Measured,
    StagedMissingError,
    StagedUpload,
    StorageError,
    StorageUnavailableError,
    TooLargeError,
    UnsafeObjectError,
    Upload,
    object_key,
)

__all__ = [
    "DEFAULT_PROVIDER",
    "ArtifactStore",
    "FilesystemStore",
    "IntegrityError",
    "Measured",
    "S3Config",
    "S3Store",
    "StagedMissingError",
    "StagedUpload",
    "StorageError",
    "StorageUnavailableError",
    "TooLargeError",
    "UnsafeObjectError",
    "Upload",
    "object_key",
]
